"""Live arena: one request from a judge runs one real conversation, under hard spend limits.

Limits, all enforced server side before DeepSeek is called:
  * global daily cap (America/Santo_Domingo day), default US$0.20 (protects the DeepSeek balance until judging ends)
  * per IP per hour: request count and spend
  * per request: spend cap and model-call cap, in BOTH modes (an unprotected demo
    agent must not be able to burn the account)

Budget counters live in Postgres (Neon over HTTPS), updated with single atomic
statements. If the store cannot be reached the arena fails closed: no model call.

Order of a request: parse and validate everything (body, JSON, mode, scenario, text,
fault) -> reserve the request cap -> run -> settle. A request that fails validation
never touches the store. A run that fails is settled at what it provably used: the
spend of finished model calls plus the worst case of the one call in flight, which is
0 when it failed before calling the model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

from walletguard import BudgetPolicy, Price, Tracer, WalletGuard, price_for, register_price

from . import providers as _providers
from .agent import ExcursionAgent
from .providers import DeepSeekProvider, ModelResponse, estimate_tokens, safe_provider_detail
from .scenarios import BY_ID
from .tools import ToolBox

# Serverless runtimes can freeze as soon as the handler returns. Keep the wait short
# so a failed /api/run still answers quickly, but long enough for Sentry to send.
SENTRY_FLUSH_TIMEOUT_S = 2.0
_SECRET_ENV = ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DATABASE_URL",
               "SENTRY_DSN", "ARENA_SALT")
_HTTP_IN_MESSAGE = re.compile(r"\bHTTP (\d{3})\b")

DAILY_CAP_USD = float(os.environ.get("ARENA_DAILY_CAP_USD", "0.20"))
IP_MAX_REQUESTS_PER_HOUR = int(os.environ.get("ARENA_IP_MAX_REQUESTS", "15"))
IP_MAX_USD_PER_HOUR = float(os.environ.get("ARENA_IP_MAX_USD", "0.05"))
REQUEST_CAP_USD = float(os.environ.get("ARENA_REQUEST_CAP_USD", "0.02"))
MAX_MODEL_CALLS = 10
MAX_TURNS = 5
MAX_OUTPUT_TOKENS = 600
MAX_TEXT = 1500
MODEL = "deepseek-chat"
MAX_BODY_BYTES = 8192
# Vercel kills the function at 60 s. No new model call starts after this point, and
# provider calls are not retried here, so one 20 s call still ends before the limit.
RUN_DEADLINE_S = 35.0
_providers.HTTP_RETRIES = 0

# What Sentry charges for deepseek-chat when the SDK does not send gen_ai.cost.*, measured
# on 474 spans on 2026-12-17: uncached input 0.2574 / cached 0 / output 1.0287 per million.
SENTRY_DEFAULT_RATES = (0.2574, 0.0, 1.0287)

PRESETS: dict[str, dict[str, Any]] = {
    "tool_loop": {"title": "Tool loop", "source": "tool_loop"},
    "context_bloat": {"title": "Context bloat", "source": "context_bloat", "turns": 4},
    "retry_storm": {"title": "Retry storm", "source": "retry_storm"},
    "duplicate_webhook": {"title": "Duplicate webhook", "source": "duplicate_webhooks"},
    "oscillation": {"title": "Oscillation", "source": "oscillation"},
    "normal_booking": {"title": "Normal booking", "source": "c_book"},
}
CUSTOM_FAULTS = {"none": {}, "pending": {"check_availability": "pending"},
                 "down": {"check_availability": "down"}}


# -- pricing -----------------------------------------------------------------------
def is_deepseek_peak(now: datetime) -> bool:
    """DeepSeek peak: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday."""
    now = now.astimezone(timezone.utc)
    return now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)


def deepseek_price(now: datetime | None = None) -> Price:
    if is_deepseek_peak(now or datetime.now(timezone.utc)):
        return Price(0.30, 1.20, 0.006, "api-docs.deepseek.com pricing, peak (2026-12-17)")
    return Price(0.15, 0.60, 0.003, "api-docs.deepseek.com pricing, off-peak (2026-12-17)")


def sentry_default_cost(input_tokens: int, cached: int, output_tokens: int) -> float:
    i, c, o = SENTRY_DEFAULT_RATES
    return (max(input_tokens - cached, 0) * i + cached * c + output_tokens * o) / 1_000_000


# -- per request cap -------------------------------------------------------------------
class CappedProvider:
    """Wraps a provider and refuses to call it once a request would cross its cap."""

    def __init__(self, inner: Any, cap_usd: float, max_calls: int,
                 deadline_s: float = RUN_DEADLINE_S) -> None:
        self.inner, self.cap_usd, self.max_calls = inner, cap_usd, max_calls
        self.provider, self.model = inner.provider, inner.model
        self.spent = 0.0
        self.in_flight = 0.0   # worst case of the call running now (unknown spend if it fails)
        self.calls = 0
        self.capped = False
        self.cap_reason: str | None = None
        self.t0 = time.monotonic()
        self.deadline_s = deadline_s

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int = 1024) -> ModelResponse:
        p = price_for(self.model)
        projected = p.cost(estimate_tokens(system, messages, tools), max_tokens)
        if not self.capped:
            if self.calls >= self.max_calls or self.spent + projected > self.cap_usd:
                self.capped, self.cap_reason = True, "request_cap"
            elif time.monotonic() - self.t0 > self.deadline_s:
                self.capped, self.cap_reason = True, "time_limit"
        if self.capped:
            return ModelResponse("Arena limit reached for this request, so the model was not called again.",
                                 [], 0, 0, 0, "arena_cap")
        self.in_flight = projected
        r = self.inner.complete(system, messages, tools, max_tokens)
        self.in_flight = 0.0
        self.calls += 1
        self.spent += p.cost(r.input_tokens, r.output_tokens, r.cached_input_tokens)
        return r

    @property
    def provable_spend(self) -> float:
        return self.spent + self.in_flight


# -- budget store ------------------------------------------------------------------------
class BudgetUnavailable(RuntimeError):
    pass


class NeonHTTP:
    """Minimal Neon serverless SQL over HTTPS (no driver, no binary deps)."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.host = urllib.parse.urlparse(url).hostname or ""

    def query(self, sql: str, params: list[Any] | None = None) -> list[list[Any]]:
        req = urllib.request.Request(
            f"https://{self.host}/sql", method="POST",
            data=json.dumps({"query": sql, "params": params or []}).encode(),
            headers={"Content-Type": "application/json", "Neon-Connection-String": self.url,
                     "Neon-Raw-Text-Output": "true", "Neon-Array-Mode": "true"})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310
                return json.loads(resp.read()).get("rows") or []
        except Exception as exc:  # noqa: BLE001
            raise BudgetUnavailable(type(exc).__name__) from None


DAY = "(now() AT TIME ZONE 'America/Santo_Domingo')::date"

RESERVE_SQL = f"""
WITH ip AS (
  INSERT INTO arena_ip (ip_hash, hour, requests, spent_usd)
  VALUES ($1, date_trunc('hour', now()), 1, $2)
  ON CONFLICT (ip_hash, hour) DO UPDATE
    SET requests = arena_ip.requests + 1, spent_usd = arena_ip.spent_usd + $2
    WHERE arena_ip.requests < $3 AND arena_ip.spent_usd + $2 <= $4
  RETURNING requests, spent_usd
), g AS (
  INSERT INTO arena_budget (day, spent_usd, requests)
  SELECT {DAY}, $2, 1 WHERE EXISTS (SELECT 1 FROM ip)
  ON CONFLICT (day) DO UPDATE
    SET spent_usd = arena_budget.spent_usd + $2, requests = arena_budget.requests + 1
    WHERE arena_budget.spent_usd + $2 <= $5
  RETURNING spent_usd, requests
)
SELECT (SELECT count(*) FROM ip), (SELECT count(*) FROM g), (SELECT spent_usd FROM g)
"""

UNDO_IP_SQL = """
UPDATE arena_ip SET spent_usd = GREATEST(spent_usd - $2, 0)
WHERE ip_hash = $1 AND hour = date_trunc('hour', now())
"""

SETTLE_SQL = f"""
WITH g AS (
  UPDATE arena_budget SET spent_usd = GREATEST(spent_usd + $3 - $2, 0) WHERE day = $9 RETURNING spent_usd
), ip AS (
  UPDATE arena_ip SET spent_usd = GREATEST(spent_usd + $3 - $2, 0)
  WHERE ip_hash = $1 AND hour = $10 RETURNING spent_usd
), r AS (
  INSERT INTO arena_runs (ip_hash, mode, scenario, conversation_id, trace_id, tripped, reason,
                          input_tokens, cached_tokens, output_tokens, cost_usd)
  VALUES ($1, $4, $5, $6, $7, $8, $11, $12, $13, $14, $3) RETURNING id
)
SELECT (SELECT spent_usd FROM g), (SELECT id FROM r)
"""

STATUS_SQL = f"""
SELECT {DAY}, COALESCE((SELECT spent_usd FROM arena_budget WHERE day = {DAY}), 0),
       COALESCE((SELECT requests FROM arena_budget WHERE day = {DAY}), 0),
       date_trunc('hour', now())
"""


class BudgetStore:
    def __init__(self, db: NeonHTTP | None) -> None:
        self.db = db

    @classmethod
    def from_env(cls) -> "BudgetStore":
        url = os.environ.get("DATABASE_URL")
        return cls(NeonHTTP(url) if url else None)

    def _db(self) -> NeonHTTP:
        if self.db is None:
            raise BudgetUnavailable("no DATABASE_URL")
        return self.db

    def status(self) -> dict[str, Any]:
        day, spent, requests, hour = self._db().query(STATUS_SQL)[0]
        spent = float(spent)
        return {"day": day, "spent_usd": round(spent, 6), "requests": int(requests), "hour": hour,
                "daily_cap_usd": DAILY_CAP_USD, "remaining_usd": round(max(DAILY_CAP_USD - spent, 0), 6)}

    def reserve(self, ip_hash: str, amount: float) -> tuple[bool, str | None]:
        ip_ok, g_ok, _ = self._db().query(RESERVE_SQL, [ip_hash, amount, IP_MAX_REQUESTS_PER_HOUR,
                                                         IP_MAX_USD_PER_HOUR, DAILY_CAP_USD])[0]
        if int(ip_ok) == 0:
            return False, "ip_limit"
        if int(g_ok) == 0:
            self._db().query(UNDO_IP_SQL, [ip_hash, amount])
            return False, "daily_cap"
        return True, None


def public_budget(*, remaining: float | None, spent: float | None = None) -> dict[str, Any]:
    """Budget object for /api/run. remaining_usd aliases remaining_today_usd so the UI
    can read either name; /api/status uses remaining_usd."""
    remaining_rounded = None if remaining is None else round(remaining, 6)
    spent_rounded = None if spent is None else round(spent, 6)
    return {"daily_cap_usd": DAILY_CAP_USD,
            "spent_today_usd": spent_rounded,
            "remaining_today_usd": remaining_rounded,
            "remaining_usd": remaining_rounded,
            "ip_limits": {"requests_per_hour": IP_MAX_REQUESTS_PER_HOUR,
                          "usd_per_hour": IP_MAX_USD_PER_HOUR},
            "request_cap_usd": REQUEST_CAP_USD}


def redact_diagnostic(text: str, limit: int = 300) -> str:
    cleaned = safe_provider_detail(text, limit=max(limit, 300) * 2)
    for name in _SECRET_ENV:
        secret = os.environ.get(name) or ""
        if len(secret) >= 8:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned[:limit]


def failure_detail(exc: BaseException) -> dict[str, Any]:
    message = redact_diagnostic(str(exc) or type(exc).__name__)
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        match = _HTTP_IN_MESSAGE.search(str(exc) or "")
        status = int(match.group(1)) if match else None
    return {"error_type": type(exc).__name__, "http_status": status, "message": message}


def _sanitize_sentry_event(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    """Keep the stack, drop locals, and redact credential-looking exception text."""
    for key in ("exception", "threads"):
        for value in (event.get(key) or {}).get("values") or []:
            if value.get("value"):
                value["value"] = redact_diagnostic(str(value["value"]))
            for frame in (value.get("stacktrace") or {}).get("frames") or []:
                frame.pop("vars", None)
    if event.get("message"):
        event["message"] = redact_diagnostic(str(event["message"]))
    extra = event.get("extra")
    if isinstance(extra, dict) and extra.get("arena.provider_message"):
        extra["arena.provider_message"] = redact_diagnostic(str(extra["arena.provider_message"]))
    return event


def flush_sentry(timeout: float = SENTRY_FLUSH_TIMEOUT_S) -> None:
    try:
        import sentry_sdk
    except ImportError:
        return
    if sentry_sdk.is_initialized():
        sentry_sdk.flush(timeout=timeout)


def report_run_failure(exc: BaseException) -> dict[str, Any]:
    """Write provider/model failure details to stderr and Sentry. Never used in the public body."""
    detail = failure_detail(exc)
    print(
        "arena run failed:"
        f" type={detail['error_type']}"
        f" http_status={detail['http_status']}"
        f" message={detail['message']}",
        file=sys.stderr,
        flush=True,
    )
    try:
        import sentry_sdk
    except ImportError:
        return detail
    if not sentry_sdk.is_initialized():
        return detail
    with sentry_sdk.new_scope() as scope:
        scope.add_event_processor(_sanitize_sentry_event)
        scope.set_tag("arena.error_type", detail["error_type"])
        if detail["http_status"] is not None:
            scope.set_tag("arena.http_status", str(detail["http_status"]))
        scope.set_extra("arena.provider_message", detail["message"])
        sentry_sdk.capture_exception(exc)
    return detail

    def settle(self, ip_hash: str, reserved: float, actual: float, *, day: str, hour: str,
               row: dict[str, Any]) -> float | None:
        out = self._db().query(SETTLE_SQL, [
            ip_hash, reserved, round(actual, 8), row["mode"], row["scenario"], row["conversation_id"],
            row["trace_id"], row["tripped"], day, hour, row["reason"], row["input_tokens"],
            row["cached_tokens"], row["output_tokens"]])
        return float(out[0][0]) if out and out[0][0] is not None else None


# -- the run ------------------------------------------------------------------------------
def ip_hash(ip: str) -> str:
    salt = os.environ.get("ARENA_SALT", "walletguard-arena")
    return hashlib.sha256(f"{salt}|{ip}".encode()).hexdigest()[:24]


def _walk(span: dict[str, Any], depth: int = 0):
    yield span, depth
    for c in span.get("children", []):
        yield from _walk(c, depth + 1)


KEEP_ATTRS = ("gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
              "gen_ai.usage.input_tokens.cached", "gen_ai.tool.name", "gen_ai.tool.call.arguments",
              "walletguard.call_cost_usd", "gen_ai.cost.total_tokens", "walletguard.trip_reason",
              "walletguard.action", "walletguard.mode", "walletguard.state", "walletguard.reason",
              "agent.outcome", "error.type", "webhook.delivery_id")


class BadRequest(ValueError):
    def __init__(self, status: int, error: str, message: str) -> None:
        super().__init__(message)
        self.status, self.error, self.message = status, error, message


def parse_body(content_type: str | None, content_length: str | None, read: Any) -> dict[str, Any]:
    """HTTP layer checks, before anything else runs. read(n) returns at most n bytes."""
    if (content_type or "").split(";")[0].strip().lower() != "application/json":
        raise BadRequest(415, "unsupported_media_type", "Send Content-Type: application/json.")
    try:
        length = int(content_length or "")
    except ValueError:
        raise BadRequest(411, "length_required", "Content-Length is required.") from None
    if length < 0:
        raise BadRequest(400, "bad_length", "Content-Length cannot be negative.")
    if length > MAX_BODY_BYTES:
        raise BadRequest(413, "too_large", f"Body is limited to {MAX_BODY_BYTES} bytes.")
    raw = read(length) if length else b""
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise BadRequest(400, "bad_json", "Body is not valid JSON.") from None
    if not isinstance(body, dict):
        raise BadRequest(400, "bad_json", "Body must be a JSON object.")
    return body


def validate_request(body: Any) -> tuple[str, str, str | None, str]:
    """Every field is checked for type and value here, before the budget store is touched."""
    if not isinstance(body, dict):
        raise BadRequest(400, "bad_request", "Body must be a JSON object.")
    unknown = set(body) - {"mode", "scenario", "text", "fault"}
    if unknown:
        raise BadRequest(400, "bad_request", "Unknown field: " + sorted(map(str, unknown))[0][:40])
    mode, scenario = body.get("mode"), body.get("scenario")
    text, fault = body.get("text"), body.get("fault", "none")
    if not isinstance(mode, str) or mode not in ("off", "enforce"):
        raise BadRequest(400, "bad_request", "mode must be off or enforce")
    if not isinstance(scenario, str) or (scenario != "custom" and scenario not in PRESETS):
        raise BadRequest(400, "bad_request", "unknown scenario")
    if text is not None and not isinstance(text, str):
        raise BadRequest(400, "bad_request", "text must be a string")
    if fault is None:
        fault = "none"
    if not isinstance(fault, str) or fault not in CUSTOM_FAULTS:
        raise BadRequest(400, "bad_request", "fault must be one of: " + ", ".join(CUSTOM_FAULTS))
    if scenario == "custom":
        if not (text or "").strip():
            raise BadRequest(400, "bad_request", "empty message")
        if len(text or "") > MAX_TEXT:
            raise BadRequest(400, "bad_request", f"message is limited to {MAX_TEXT} characters")
    elif text is not None or fault != "none":
        raise BadRequest(400, "bad_request", "text and fault only apply to the custom scenario")
    return mode, scenario, text, fault


def build_turns(scenario: str, text: str | None) -> tuple[str, list[tuple[str, str | None]], dict[str, str]]:
    if scenario == "custom":
        text = (text or "").strip()[:MAX_TEXT]
        if not text:
            raise ValueError("empty message")
        return "Custom prompt", [(text, None)], {}
    preset = PRESETS.get(scenario)
    if preset is None:
        raise ValueError("unknown scenario")
    src = BY_ID[preset["source"]]
    turns = list(src.turns)[: preset.get("turns", MAX_TURNS)]
    return preset["title"], turns, dict(src.faults)


def run_conversation(mode: str, scenario: str, text: str | None = None, fault: str = "none",
                     provider: Any | None = None, tracer: Tracer | None = None,
                     meter: dict[str, Any] | None = None) -> dict[str, Any]:
    if mode not in ("off", "enforce"):
        raise ValueError("mode must be off or enforce")
    title, turns, faults = build_turns(scenario, text)
    if scenario == "custom":
        faults = dict(CUSTOM_FAULTS[fault])
    price = deepseek_price()
    register_price("deepseek-chat", price)
    register_price("deepseek-flash", price)
    tracer = tracer or Tracer()
    inner = provider or DeepSeekProvider(MODEL)
    capped = CappedProvider(inner, REQUEST_CAP_USD, MAX_MODEL_CALLS)
    if meter is not None:
        meter["capped"] = capped
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer) if mode == "enforce" else None
    agent = ExcursionAgent(provider=capped, tracer=tracer, tools=ToolBox(faults=faults), guard=guard,
                           max_steps=MAX_MODEL_CALLS, max_output_tokens=MAX_OUTPUT_TOKENS,
                           write_sentry_cost_attrs=(mode == "enforce"),
                           extra_system=" Write every reply in English. Switch language only if the customer's own message is written in another language; a Spanish name or place does not count.")
    cid = f"arena-{uuid.uuid4().hex[:10]}:{scenario}:{mode}"
    t0 = time.perf_counter()
    transcript = []
    try:
        for user_text, delivery in turns:
            r = agent.handle(cid, user_text, delivery)
            transcript.append({"user": user_text if len(user_text) <= 280 else user_text[:240] + f"... ({len(user_text)} chars)",
                               "reply": r.reply, "stopped": r.stopped, "skipped": r.skipped,
                               "reasons": list(r.reasons), "model_calls": r.model_calls, "tool_calls": r.tool_calls,
                               "hit_max_steps": r.hit_max_steps})
        latency_ms = (time.perf_counter() - t0) * 1000
    finally:
        # Flush on the failure path too: otherwise a serverless freeze can drop the
        # spans that recorded the model error. Success still flushes before export.
        tracer.flush(3.0)

    spans, t_start = [], None
    totals = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "model_calls": 0, "tool_calls": 0,
              "checks": 0, "trips": 0, "real_cost_usd": 0.0}
    trace_ids = []
    for root in tracer.export():
        if root.get("trace_id") and root["trace_id"] not in trace_ids:
            trace_ids.append(root["trace_id"])
        for s, depth in _walk(root):
            t_start = s["start_ts"] if t_start is None else min(t_start, s["start_ts"])
            a = s["attributes"]
            op = s.get("op") or ""
            if op == "gen_ai.chat" and a.get("gen_ai.response.finish_reasons") != '["arena_cap"]':
                totals["model_calls"] += 1
                totals["input_tokens"] += int(a.get("gen_ai.usage.input_tokens") or 0)
                totals["cached_tokens"] += int(a.get("gen_ai.usage.input_tokens.cached") or 0)
                totals["output_tokens"] += int(a.get("gen_ai.usage.output_tokens") or 0)
                totals["real_cost_usd"] += float(a.get("walletguard.call_cost_usd") or 0)
            elif op == "gen_ai.execute_tool":
                totals["tool_calls"] += 1
            elif op == "walletguard.check":
                totals["checks"] += 1
            elif op == "walletguard.trip":
                totals["trips"] += 1
            spans.append({"op": op, "name": s["name"], "depth": depth, "status": s["status"],
                          "start_ts": s["start_ts"], "duration_ms": s["duration_ms"],
                          "span_id": s["span_id"], "trace_id": s.get("trace_id"),
                          "attrs": {k: a[k] for k in KEEP_ATTRS if a.get(k) is not None}})
    for s in spans:
        s["offset_ms"] = round((s.pop("start_ts") - (t_start or 0)) * 1000, 2)
    real = totals["real_cost_usd"]
    summary = guard.summary(cid) if guard else {}
    reasons = summary.get("walletguard.trip_reason")
    tripped = bool(guard) and summary.get("walletguard.state") == "tripped"
    return {
        "conversation_id": cid, "trace_ids": trace_ids, "mode": mode, "scenario": scenario, "title": title,
        "model": MODEL, "served_model": sorted(getattr(inner, "response_models", set())) or [MODEL],
        "pricing": {"source": price.source, "input_per_m": price.input_per_m,
                    "cached_input_per_m": price.cached_input_per_m, "output_per_m": price.output_per_m,
                    "peak": is_deepseek_peak(datetime.now(timezone.utc))},
        "breaker": {"state": "TRIPPED" if tripped else ("WARN" if reasons else ("ARMED" if guard else "OFF")),
                    "reasons": reasons.split(",") if reasons else []},
        "arena_capped": capped.capped,
        "arena_cap_reason": capped.cap_reason,
        "totals": {**totals, "real_cost_usd": round(real, 8), "latency_ms": round(latency_ms, 1),
                   "sentry_default_cost_usd": round(sentry_default_cost(
                       totals["input_tokens"], totals["cached_tokens"], totals["output_tokens"]), 8),
                   "sentry_corrected_cost_usd": round(real, 8) if mode == "enforce" else None},
        "transcript": transcript, "spans": spans,
    }


def handle_request(body: Any, ip: str, store: BudgetStore | None = None,
                   provider: Any | None = None) -> tuple[int, dict[str, Any]]:
    # 1. Validate everything first. A bad request never reaches the budget store.
    try:
        mode, scenario, text, fault = validate_request(body)
        build_turns(scenario, text)
    except BadRequest as exc:
        return exc.status, {"error": exc.error, "message": exc.message}
    except ValueError as exc:
        return 400, {"error": "bad_request", "message": str(exc)}
    store = store or BudgetStore.from_env()
    who = ip_hash(ip or "unknown")
    # 2. Reserve the request cap.
    try:
        st = store.status()
        ok, why = store.reserve(who, REQUEST_CAP_USD)
    except BudgetUnavailable:
        return 503, {"error": "budget_unavailable",
                     "message": "The spend tracker is unreachable, so the arena is not calling the model right now."}
    if not ok:
        msg = ("Today's demo budget is used up. Come back tomorrow, or read the benchmark numbers below."
               if why == "daily_cap" else
               "You've hit this hour's limit for your connection. Try again later.")
        budget_429 = {**st, "remaining_today_usd": st.get("remaining_usd"),
                      "remaining_usd": st.get("remaining_usd")}
        return 429, {"error": why, "message": msg, "budget": budget_429}
    # 3. Run, then 4. settle in finally, whatever happened.
    result: dict[str, Any] | None = None
    meter: dict[str, Any] = {}
    failure: str | None = None
    spent_today: float | None = None
    try:
        result = run_conversation(mode, scenario, text, fault, provider=provider, meter=meter)
    except Exception as exc:  # noqa: BLE001 - settled below, reported as 502
        failure = type(exc).__name__
        report_run_failure(exc)
    finally:
        capped = meter.get("capped")
        if result is not None:
            charged = result["totals"]["real_cost_usd"]
        else:
            # Charge only what the run can have used: finished calls plus the worst case
            # of the call that was in flight. Failing before the model was called costs 0.
            charged = min(capped.provable_spend if capped else 0.0, REQUEST_CAP_USD)
        row = {"mode": mode, "scenario": scenario,
               "conversation_id": result["conversation_id"] if result else None,
               "trace_id": (result["trace_ids"] or [None])[0] if result else None,
               "tripped": bool(result and result["breaker"]["state"] == "TRIPPED"),
               "reason": ",".join(result["breaker"]["reasons"]) if result else f"error:{failure}",
               "input_tokens": result["totals"]["input_tokens"] if result else 0,
               "cached_tokens": result["totals"]["cached_tokens"] if result else 0,
               "output_tokens": result["totals"]["output_tokens"] if result else 0}
        try:
            spent_today = store.settle(who, REQUEST_CAP_USD, charged, day=st["day"], hour=st["hour"], row=row)
        except BudgetUnavailable:
            spent_today = None
    remaining = (round(max(DAILY_CAP_USD - spent_today, 0), 6)
                 if spent_today is not None else None)
    budget = public_budget(remaining=remaining, spent=spent_today)
    if result is None:
        # Capture already happened above; flush again so the error event leaves
        # before this serverless invocation freezes. The public body stays generic.
        flush_sentry()
        return 502, {"error": "model_error",
                     "message": "The model call failed, so this run did not finish. Only tokens the run "
                                "could have used were counted against the demo budget.",
                     "budget": budget}
    result["budget"] = budget
    return 200, result


def handle_status(store: BudgetStore | None = None) -> tuple[int, dict[str, Any]]:
    store = store or BudgetStore.from_env()
    try:
        st = store.status()
    except BudgetUnavailable:
        return 503, {"error": "budget_unavailable"}
    return 200, {**st, "ip_limits": {"requests_per_hour": IP_MAX_REQUESTS_PER_HOUR,
                                     "usd_per_hour": IP_MAX_USD_PER_HOUR},
                 "request_cap_usd": REQUEST_CAP_USD,
                 "presets": {k: v["title"] for k, v in PRESETS.items()}}
