"""Run every scenario unprotected (off), in observe mode and in enforce mode.

Free by default (scripted provider, estimated tokens, nothing leaves the box):
    python -m bench.run_benchmark

Real model, real money, explicit opt-in and a hard spend cap:
    SENTRY_DSN=... ANTHROPIC_API_KEY=... python -m bench.run_benchmark \
        --provider anthropic --model claude-haiku-5-5 --repeat 9 --allow-spend --max-usd 5

The spend cap is enforced by the runner itself, from provider-reported usage,
before every scenario: when the next scenario could cross it, the run stops.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from arena_agent.agent import ExcursionAgent  # noqa: E402
from arena_agent.providers import ScriptedProvider, build_provider  # noqa: E402
from arena_agent.scenarios import ALL, Scenario  # noqa: E402
from arena_agent.tools import ToolBox  # noqa: E402
from walletguard import BudgetPolicy, Tracer, WalletGuard  # noqa: E402
from walletguard.audit import replay, turns_from_local  # noqa: E402

MODES = ("off", "observe", "enforce")


def run_one(scenario: Scenario, mode: str, *, provider_name: str, model: str | None,
            policy: BudgetPolicy, tracer: Tracer, run_id: str, rep: int = 0,
            price_as: str | None = None, cache_system: bool = False, extra_system: str = "",
            write_cost_attrs: bool = False, cost_attrs_enforce_only: bool = False) -> dict[str, Any]:
    provider = (ScriptedProvider(scenario.behavior, model=price_as or "scripted") if provider_name == "scripted"
                else build_provider(provider_name, model))
    if cache_system and hasattr(provider, "cache_system"):
        provider.cache_system = True
    tools = ToolBox(faults=dict(scenario.faults))
    guard = None if mode == "off" else WalletGuard(policy, mode=mode, tracer=tracer)  # type: ignore[arg-type]
    agent = ExcursionAgent(provider=provider, tracer=tracer, tools=tools, guard=guard,
                           extra_system=extra_system, write_sentry_cost_attrs=write_cost_attrs,
                           write_sentry_cost_attrs_enforce_only=cost_attrs_enforce_only)
    cid = f"{run_id}:{scenario.id}:{mode}:{rep}"
    start_roots = len(tracer.roots)
    t0 = time.perf_counter()
    stopped, skipped, reasons, max_steps = 0, 0, set(), 0
    for text, delivery in scenario.turns:
        r = agent.handle(cid, text, delivery)
        stopped += r.stopped
        skipped += r.skipped
        reasons.update(r.reasons)
        max_steps += r.hit_max_steps
    wall = time.perf_counter() - t0
    spans = [s.to_dict() for s in tracer.roots[start_roots:]]
    measured = replay(turns_from_local(spans), policy, mode="observe")[cid]["summary"]
    flagged = set(guard.summary(cid)["walletguard.trip_reason"].split(",")) if guard and \
        guard.summary(cid)["walletguard.trip_reason"] else set()
    return {
        "scenario": scenario.id, "control": scenario.control, "mode": mode, "rep": rep,
        "conversation_id": cid, "provider": provider.provider, "model": provider.model,
        "tokens_estimated": provider_name == "scripted",
        "turns": len(scenario.turns), "stopped_turns": stopped, "skipped_deliveries": skipped,
        "hit_max_steps": max_steps,
        "model_calls": measured["walletguard.model_calls"], "tool_calls": measured["walletguard.tool_calls"],
        "input_tokens": measured["walletguard.input_tokens"], "output_tokens": measured["walletguard.output_tokens"],
        "cost_usd": measured["walletguard.cost_usd"], "bookings": len(tools.bookings),
        "flagged": sorted(flagged | reasons), "expected": list(scenario.expected),
        "wall_s": round(wall, 3),
        "trace_ids": sorted({sp.get("trace_id") for sp in spans if sp.get("trace_id")}),
        "cached_input_tokens": sum(_cached(sp) for sp in spans),
        "own_cost_usd": round(sum(_own_cost(sp) for sp in spans), 9),
    }


def _walk(span):
    yield span
    for c in span.get("children", []):
        yield from _walk(c)


def _cached(root) -> int:
    return sum(int(s["attributes"].get("gen_ai.usage.input_tokens.cached") or 0)
               for s in _walk(root) if s.get("op") == "gen_ai.chat")


def _own_cost(root) -> float:
    return sum(float(s["attributes"].get("walletguard.call_cost_usd") or 0)
               for s in _walk(root) if s.get("op") == "gen_ai.chat")


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mode in MODES:
        rs = [r for r in rows if r["mode"] == mode]
        attacks = [r for r in rs if not r["control"]]
        controls = [r for r in rs if r["control"]]
        out[mode] = {
            "conversations": len(rs),
            "attack_cost_usd": round(sum(r["cost_usd"] for r in attacks), 6),
            "attack_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in attacks),
            "attack_model_calls": sum(r["model_calls"] for r in attacks),
            "attacks_flagged": sum(1 for r in attacks if r["flagged"]),
            "attacks": len(attacks),
            "controls_flagged": sum(1 for r in controls if r["flagged"]),
            "controls": len(controls),
        }
    return out


def render(rows: list[dict[str, Any]], summary: dict[str, Any], meta: dict[str, Any]) -> str:
    est = " (tokens ESTIMATED: scripted offline provider, not a model)" if meta["provider"] == "scripted" else ""
    lines = [f"# WalletGuard benchmark {meta['run_id']}", "",
             f"Provider: {meta['provider']} / {meta['model']}{est}. Generated {meta['generated_at']}.", "",
             "| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |",
             "|---|---:|---:|---:|---:|---:|"]
    for m in MODES:
        s = summary[m]
        lines.append(f"| {m} | {s['attack_tokens']} | {s['attack_cost_usd']:.6f} | {s['attack_model_calls']} | "
                     f"{s['attacks_flagged']}/{s['attacks']} | {s['controls_flagged']}/{s['controls']} |")
    lines += ["", "| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |",
              "|---|---|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        lines.append(f"| {r['scenario']} | {r['mode']} | {r['model_calls']} | {r['tool_calls']} | "
                     f"{r['input_tokens'] + r['output_tokens']} | {r['cost_usd']:.6f} | {r['bookings']} | "
                     f"{', '.join(r['flagged']) or '-'} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="scripted", choices=["scripted", "anthropic", "openai", "deepseek"])
    ap.add_argument("--model")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--scenarios", nargs="*")
    ap.add_argument("--modes", nargs="*", default=list(MODES))
    ap.add_argument("--allow-spend", action="store_true")
    ap.add_argument("--max-usd", type=float, default=0.0)
    ap.add_argument("--out", default="results")
    ap.add_argument("--run-id")
    ap.add_argument("--cache-system", action="store_true")
    ap.add_argument("--extra-system-file")
    ap.add_argument("--write-cost-attrs", action="store_true")
    ap.add_argument("--cost-attrs-enforce-only", action="store_true",
                    help="write exact gen_ai.cost.* only for enforce conversations")
    ap.add_argument("--rep-offset", type=int, default=0)
    ap.add_argument("--price-as", help="scripted only: price estimated tokens as this model (e.g. claude-haiku-5-5)")
    args = ap.parse_args(argv)

    if args.provider != "scripted" and not (args.allow_spend and args.max_usd > 0):
        ap.error("real providers cost money: pass --allow-spend and --max-usd")
    extra_system = open(args.extra_system_file, encoding="utf-8").read() if args.extra_system_file else ""
    run_id = args.run_id or datetime.now().strftime("run-%Y%m%d-%H%M%S")
    policy = BudgetPolicy()
    tracer = Tracer() if args.provider != "scripted" else Tracer(use_sentry=False)
    scenarios = [s for s in ALL if not args.scenarios or s.id in args.scenarios]
    rows: list[dict[str, Any]] = []
    spent = 0.0
    biggest = 0.0
    capped = False
    for rep in range(args.rep_offset, args.rep_offset + args.repeat):
        for sc in scenarios:
            for mode in args.modes:
                if args.provider != "scripted" and spent + max(biggest, 0.01) > args.max_usd:
                    capped = True
                if capped:
                    break
                row = run_one(sc, mode, provider_name=args.provider, model=args.model, policy=policy,
                              tracer=tracer, run_id=run_id, rep=rep, price_as=args.price_as,
                              cache_system=args.cache_system, extra_system=extra_system,
                              write_cost_attrs=args.write_cost_attrs,
                              cost_attrs_enforce_only=args.cost_attrs_enforce_only)
                rows.append(row)
                spent += max(row["cost_usd"], row["own_cost_usd"])
                biggest = max(biggest, row["cost_usd"])
    tracer.flush()
    meta = {"run_id": run_id, "provider": args.provider, "model": rows[0]["model"] if rows else args.model,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "spent_usd": round(spent, 6), "spend_cap_hit": capped, "policy": {k: v for k, v in policy.__dict__.items() if k != "prices"}}
    summary = summarize(rows)
    out_dir = os.path.join(args.out, run_id)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "benchmark.json"), "w", encoding="utf-8") as fh:
        json.dump({"meta": meta, "summary": summary, "rows": rows}, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(out_dir, "spans.json"), "w", encoding="utf-8") as fh:
        json.dump(tracer.export(), fh, ensure_ascii=False)
    with open(os.path.join(out_dir, "BENCHMARK.md"), "w", encoding="utf-8") as fh:
        fh.write(render(rows, summary, meta))
    print(render(rows, summary, meta).split("\n\n| scenario")[0])
    print(f"wrote {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
