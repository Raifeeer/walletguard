"""Audit traces after the fact: find green traces that burn money.

Input is either the local span recorder's JSON (same shape Sentry received) or
span rows downloaded from Sentry's Explore API with a read-only token. Both
are normalised to turns of ordered model/tool events and replayed through a
WalletGuard in observe mode, so the auditor and the live guard share one set
of detectors. For each conversation it reports what tripped, whether the trace
had any error status at all, and how much was spent after the first breach
(what enforce mode would have saved).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from .guard import WalletGuard
from .policy import CONVERSATION_LEVEL, BudgetPolicy
from .pricing import price_for
from .tracing import Tracer


@dataclass
class Turn:
    conversation_id: str
    events: list[dict[str, Any]] = field(default_factory=list)
    delivery_id: str | None = None
    trace_id: str | None = None
    user_text: str | None = None
    has_error: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"conversation_id": self.conversation_id, "delivery_id": self.delivery_id,
                "trace_id": self.trace_id, "user_text": self.user_text,
                "has_error": self.has_error, "events": self.events}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Turn":
        return cls(d["conversation_id"], list(d.get("events", [])), d.get("delivery_id"),
                   d.get("trace_id"), d.get("user_text"), bool(d.get("has_error")))


def _num(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _json(v: Any, default: Any) -> Any:
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default


def _finish(v: Any) -> str | None:
    parsed = _json(v, v)
    if isinstance(parsed, list):
        return parsed[0] if parsed else None
    return parsed


def _user_text(attrs: dict[str, Any]) -> str | None:
    msgs = _json(attrs.get("gen_ai.input.messages"), [])
    for m in msgs if isinstance(msgs, list) else []:
        if m.get("role") == "user":
            parts = m.get("parts") or []
            if parts:
                return parts[0].get("content")
            return m.get("content")
    return None


def _model_event(attrs: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "model",
            "model": attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model") or "unknown",
            "input_tokens": _num(attrs.get("gen_ai.usage.input_tokens")),
            "output_tokens": _num(attrs.get("gen_ai.usage.output_tokens")),
            "cached_input_tokens": _num(attrs.get("gen_ai.usage.input_tokens.cached")),
            "finish_reason": _finish(attrs.get("gen_ai.response.finish_reasons"))}


def _tool_event(attrs: dict[str, Any], status: str) -> dict[str, Any]:
    ok = status in ("ok", None, "")
    return {"kind": "tool", "name": attrs.get("gen_ai.tool.name") or "unknown",
            # Without recorded content only the fingerprint exists; equal calls still match.
            "arguments": _json(attrs.get("gen_ai.tool.call.arguments"), None)
            or ({"_fp": attrs["walletguard.tool.args_fingerprint"]}
                if attrs.get("walletguard.tool.args_fingerprint") else {}),
            "ok": ok, "error_type": None if ok else attrs.get("error.type", status)}


# -- local recorder JSON ---------------------------------------------------------
def turns_from_local(spans: list[dict[str, Any]]) -> list[Turn]:
    turns: list[Turn] = []

    def walk(span: dict[str, Any]) -> None:
        if span.get("op") == "gen_ai.invoke_agent":
            attrs = span.get("attributes", {})
            t = Turn(conversation_id=str(attrs.get("gen_ai.conversation.id", "unknown")),
                     delivery_id=attrs.get("webhook.delivery_id"), user_text=_user_text(attrs),
                     trace_id=span.get("span_id"))
            stack = list(reversed(span.get("children", [])))
            while stack:
                child = stack.pop()
                a = child.get("attributes", {})
                if child.get("status") not in ("ok", None):
                    t.has_error = True
                if child.get("op") == "gen_ai.chat":
                    t.events.append(_model_event(a))
                elif child.get("op") == "gen_ai.execute_tool":
                    t.events.append(_tool_event(a, child.get("status")))
                stack.extend(reversed(child.get("children", [])))
            if span.get("status") not in ("ok", None):
                t.has_error = True
            turns.append(t)
            return
        for c in span.get("children", []):
            walk(c)

    for s in spans:
        walk(s)
    return turns


# -- Sentry Explore API ----------------------------------------------------------
SENTRY_FIELDS = [
    "id", "trace", "parent_span", "span.op", "span.status", "precise.start_ts",
    "tag[gen_ai.conversation.id, string]", "tag[gen_ai.request.model, string]",
    "tag[gen_ai.response.model, string]", "tag[gen_ai.tool.name, string]",
    "tag[gen_ai.tool.call.arguments, string]", "tag[walletguard.tool.args_fingerprint, string]",
    "tag[gen_ai.usage.input_tokens, number]",
    "tag[gen_ai.usage.output_tokens, number]", "tag[gen_ai.usage.input_tokens.cached, number]",
    "tag[gen_ai.response.finish_reasons, string]",
    "tag[webhook.delivery_id, string]", "tag[error.type, string]",
]


def _field(row: dict[str, Any], name: str) -> Any:
    if name in row:
        return row[name]
    for key in (f"tag[{name}, string]", f"tag[{name}, number]", f"tags[{name}]", f"tags[{name},number]"):
        if key in row:
            return row[key]
    return None


def fetch_sentry_rows(org: str, *, token: str | None = None, project: str | None = None,
                      stats_period: str = "24h", query: str = "span.op:gen_ai.*",
                      base_url: str = "https://sentry.io", max_pages: int = 20,
                      opener: Any = None) -> list[dict[str, Any]]:
    """Download gen_ai span rows. Needs a token with org:read / project:read only.

    Uses GET /api/0/organizations/{org}/events/?dataset=spans (Explore, table
    format; max 20 fields, 100 rows per page, cursor pagination via Link).
    """
    token = token or os.environ.get("SENTRY_AUTH_TOKEN")
    if not token:
        raise RuntimeError("SENTRY_AUTH_TOKEN is not set (use a read-only token)")
    params: list[tuple[str, str]] = [("dataset", "spans"), ("per_page", "100"),
                                     ("statsPeriod", stats_period), ("query", query),
                                     ("sort", "precise.start_ts")]
    params += [("field", f) for f in SENTRY_FIELDS]
    if project:
        params.append(("project", project))
    url = f"{base_url}/api/0/organizations/{org}/events/?" + urllib.parse.urlencode(params)
    origin = _origin(url)
    rows: list[dict[str, Any]] = []
    open_ = opener or urllib.request.urlopen
    for _ in range(max_pages):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with open_(req, timeout=60) as resp:  # noqa: S310 - fixed https host
            payload = json.loads(resp.read())
            link = resp.headers.get("Link", "") if hasattr(resp, "headers") else ""
        rows.extend(payload.get("data", []))
        nxt = re.search(r'<([^>]+)>; rel="next"; results="true"', link or "")
        if not nxt:
            break
        url = nxt.group(1)
        # The Bearer token only ever goes back to the host we started on.
        if _origin(url) != origin:
            raise RuntimeError(f"refusing to follow pagination to another host: {_origin(url)}")
    return rows


def _origin(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme.lower(), (parts.netloc or "").lower()


def turns_from_sentry_rows(rows: list[dict[str, Any]]) -> list[Turn]:
    by_id = {r.get("id"): r for r in rows}
    roots = [r for r in rows if r.get("span.op") == "gen_ai.invoke_agent"]
    children: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("span.op") in ("gen_ai.chat", "gen_ai.execute_tool"):
            parent = r.get("parent_span")
            seen: set[Any] = set()
            # Walk up to the invoke_agent span; a malformed export with a parent cycle stops here.
            while (parent in by_id and parent not in seen
                   and by_id[parent].get("span.op") != "gen_ai.invoke_agent"):
                seen.add(parent)
                parent = by_id[parent].get("parent_span")
            children[parent].append(r)
    turns = []
    for root in sorted(roots, key=lambda r: float(r.get("precise.start_ts") or 0)):
        t = Turn(conversation_id=str(_field(root, "gen_ai.conversation.id") or root.get("trace")),
                 delivery_id=_field(root, "webhook.delivery_id"), trace_id=root.get("trace"))
        for r in sorted(children.get(root.get("id"), []), key=lambda r: float(r.get("precise.start_ts") or 0)):
            attrs = {k: _field(r, k) for k in ("gen_ai.request.model", "gen_ai.response.model",
                                               "gen_ai.tool.name", "gen_ai.tool.call.arguments",
                                               "walletguard.tool.args_fingerprint",
                                               "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                                               "gen_ai.usage.input_tokens.cached",
                                               "gen_ai.response.finish_reasons", "error.type")}
            status = r.get("span.status") or "ok"
            if status != "ok":
                t.has_error = True
            if r.get("span.op") == "gen_ai.chat":
                t.events.append(_model_event(attrs))
            else:
                t.events.append(_tool_event(attrs, status))
        turns.append(t)
    return turns


# -- replay + report ---------------------------------------------------------------
def replay(turns: list[Turn], policy: BudgetPolicy | None = None, mode: str = "observe") -> dict[str, Any]:
    """Feed recorded events through a fresh WalletGuard. Returns per-conversation results."""
    policy = policy or BudgetPolicy()
    guard = WalletGuard(policy, mode=mode, tracer=Tracer(use_sentry=False))  # type: ignore[arg-type]
    out: dict[str, Any] = {}
    for t in turns:
        cid = t.conversation_id
        res = out.setdefault(cid, {"turns": 0, "first_stop": None, "has_error": False,
                                   "spent_after_first_breach_usd": 0.0,
                                   "tokens_after_first_breach": 0, "stops": []})
        res["turns"] += 1
        res["has_error"] = res["has_error"] or t.has_error
        decision = guard.begin_turn(cid, t.delivery_id)
        breached_in_turn = decision.breached
        if decision.breached:
            res["stops"].append({"turn": res["turns"], "event": -1, "reasons": list(decision.reasons)})
            if res["first_stop"] is None:
                res["first_stop"] = {"turn": res["turns"], "event": -1, "reasons": list(decision.reasons)}
        conv_breached = res["first_stop"] is not None and any(
            r in CONVERSATION_LEVEL for s in res["stops"] for r in s["reasons"])
        for i, ev in enumerate(t.events):
            if ev["kind"] == "model":
                d = guard.before_model_call(cid, ev["model"], max_output_tokens=0)
                if d.breached:
                    breached_in_turn = True
                    res["stops"].append({"turn": res["turns"], "event": i, "reasons": list(d.reasons)})
                    if res["first_stop"] is None:
                        res["first_stop"] = {"turn": res["turns"], "event": i, "reasons": list(d.reasons)}
                    if any(r in CONVERSATION_LEVEL for r in d.reasons):
                        conv_breached = True
                if breached_in_turn or conv_breached or (decision.breached and decision.action == "skip"):
                    price = price_for(ev["model"], policy.prices)
                    res["spent_after_first_breach_usd"] += price.cost(
                        ev["input_tokens"], ev["output_tokens"], ev.get("cached_input_tokens", 0))
                    res["tokens_after_first_breach"] += ev["input_tokens"] + ev["output_tokens"]
                guard.after_model_call(cid, ev["model"], ev["input_tokens"], ev["output_tokens"],
                                       ev.get("cached_input_tokens", 0), ev.get("finish_reason"),
                                       call_id=d.call_id)
            else:
                guard.before_tool_call(cid, ev["name"], ev.get("arguments"))
                guard.after_tool_call(cid, ev["name"], ev.get("arguments"), ok=ev.get("ok", True),
                                      error_type=ev.get("error_type"))
        # A breach queued by the last events of a turn (say a third identical tool call
        # with no model call after it) still counts: the trace burned, nothing checked it.
        tail = guard.state(cid).pending
        fresh = sorted(r for r in tail if not any(r in s["reasons"] for s in res["stops"]))
        if fresh:
            res["stops"].append({"turn": res["turns"], "event": len(t.events), "reasons": fresh})
            if res["first_stop"] is None:
                res["first_stop"] = {"turn": res["turns"], "event": len(t.events), "reasons": fresh}
        guard.end_turn(cid)
    for cid, res in out.items():
        res["summary"] = guard.summary(cid)
        res["reasons"] = sorted({r for s in res["stops"] for r in s["reasons"]})
    return out


def audit(turns: list[Turn], policy: BudgetPolicy | None = None) -> dict[str, Any]:
    results = replay(turns, policy, mode="observe")
    conversations = []
    reasons = Counter()
    totals = {"conversations": 0, "green_but_burning": 0, "red_and_burning": 0, "clean": 0,
              "cost_usd": 0.0, "would_save_usd": 0.0}
    for cid, r in results.items():
        if r["reasons"]:
            verdict = "red_and_burning" if r["has_error"] else "green_but_burning"
        else:
            verdict = "clean"
        reasons.update(r["reasons"])
        totals["conversations"] += 1
        totals[verdict] += 1
        totals["cost_usd"] += r["summary"]["walletguard.cost_usd"]
        totals["would_save_usd"] += r["spent_after_first_breach_usd"]
        conversations.append({"conversation_id": cid, "verdict": verdict, "reasons": r["reasons"],
                              "has_error": r["has_error"], "turns": r["turns"],
                              "cost_usd": r["summary"]["walletguard.cost_usd"],
                              "tokens": r["summary"]["walletguard.tokens_total"],
                              "model_calls": r["summary"]["walletguard.model_calls"],
                              "tool_calls": r["summary"]["walletguard.tool_calls"],
                              "would_save_usd": round(r["spent_after_first_breach_usd"], 6),
                              "would_save_tokens": r["tokens_after_first_breach"],
                              "first_stop": r["first_stop"]})
    totals["cost_usd"] = round(totals["cost_usd"], 6)
    totals["would_save_usd"] = round(totals["would_save_usd"], 6)
    conversations.sort(key=lambda c: (-c["would_save_usd"], c["conversation_id"]))
    return {"totals": totals, "reasons": dict(reasons), "conversations": conversations}


def render_markdown(report: dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        "# WalletGuard audit", "",
        f"{t['conversations']} conversations · {t['green_but_burning']} green but burning · "
        f"{t['red_and_burning']} red and burning · {t['clean']} clean", "",
        f"Spent: US$ {t['cost_usd']:.6f} · spent after the first breach (enforce would have saved): "
        f"US$ {t['would_save_usd']:.6f}", "",
        "| conversation | verdict | reasons | turns | model calls | tool calls | tokens | cost US$ | would save US$ |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for c in report["conversations"]:
        lines.append(f"| {c['conversation_id']} | {c['verdict']} | {', '.join(c['reasons']) or '-'} | "
                     f"{c['turns']} | {c['model_calls']} | {c['tool_calls']} | {c['tokens']} | "
                     f"{c['cost_usd']:.6f} | {c['would_save_usd']:.6f} |")
    return "\n".join(lines) + "\n"


def load_turns(path: str) -> list[Turn]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and "data" in data:   # raw Explore API page
        return turns_from_sentry_rows(data["data"])
    if isinstance(data, list) and data and "span.op" in data[0]:
        return turns_from_sentry_rows(data)
    return turns_from_local(data)
