"""Honest overhead of WalletGuard per agent step, with and without real Sentry spans.

One step = before_model_call + after_model_call + before_tool_call + after_tool_call, the
four hooks an agent calls around one model call and one tool call. Timed with
perf_counter_ns around the four calls only (no model, no tool, no network).

Modes:
  local   Tracer(use_sentry=False): detectors + in-process span recorder
  sentry  sentry-sdk initialized (traces_sample_rate=1.0) with an in-memory transport,
          inside an open invoke_agent span: detectors + real Sentry span creation
          (walletguard.check per model call). Sending happens on the SDK's background
          worker and is not in the number; serialization of finished spans is.
  span    one bare sentry_sdk span start/finish, for scale

Usage: python bench/overhead.py [steps]
"""

from __future__ import annotations

import json
import platform
import statistics
import sys
import time

STEPS_PER_TURN = 6


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def run_guard(tracer, n):
    from walletguard import BudgetPolicy, WalletGuard
    guard = WalletGuard(BudgetPolicy(max_usd_per_conversation=1e9, max_tokens_per_conversation=10**12,
                                     max_tokens_per_turn=10**12),
                        mode="enforce", tracer=tracer, write_sentry_cost=False)
    times, cid, step = [], "bench", 0
    with tracer.invoke_agent(agent_name="bench", conversation_id=cid, user_text="x"):
        for i in range(n):
            if i % STEPS_PER_TURN == 0:
                guard.begin_turn(cid)
            args = {"tour_id": f"t{i}", "pax": i % 7}
            t0 = time.perf_counter_ns()
            d = guard.before_model_call(cid, "deepseek-chat", 2_000, max_output_tokens=600)
            guard.after_model_call(cid, "deepseek-chat", 2_000, 120, 1_500, "tool_calls", call_id=d.call_id)
            guard.before_tool_call(cid, "check_availability", args)
            guard.after_tool_call(cid, "check_availability", args, ok=True)
            times.append(time.perf_counter_ns() - t0)
            assert not d.should_stop, d.reasons
            step += 1
            if len(guard.state(cid).prompt_series) > 50:
                guard.reset(cid, clear_spend=True)
    return times


def main(n: int) -> dict:
    import sentry_sdk
    from sentry_sdk.transport import Transport

    from walletguard import Tracer

    out = {"steps": n, "python": platform.python_version(), "sentry_sdk": sentry_sdk.VERSION,
           "machine": platform.machine()}
    # warm-up then measure, local recorder
    run_guard(Tracer(use_sentry=False), 500)
    out["local"] = run_guard(Tracer(use_sentry=False), n)

    class Null(Transport):
        def capture_envelope(self, envelope):
            pass

    sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Null, traces_sample_rate=1.0)
    run_guard(Tracer(), 500)
    out["sentry"] = run_guard(Tracer(), n)
    span_times = []
    with sentry_sdk.start_span(name="root", attributes={"sentry.op": "bench"}):
        for _ in range(n):
            t0 = time.perf_counter_ns()
            with sentry_sdk.start_span(name="walletguard.check", attributes={"sentry.op": "walletguard.check"}) as s:
                s.set_attribute("walletguard.decision", "allow")
            span_times.append(time.perf_counter_ns() - t0)
    out["span"] = span_times
    sentry_sdk.flush(2)
    summary = {k: v for k, v in out.items() if not isinstance(v, list)}
    for k in ("local", "sentry", "span"):
        us = [t / 1000 for t in out[k]]
        summary[k] = {"median_us": round(statistics.median(us), 1), "p95_us": round(pct(us, 0.95), 1),
                      "p99_us": round(pct(us, 0.99), 1)}
    return summary


if __name__ == "__main__":
    print(json.dumps(main(int(sys.argv[1]) if len(sys.argv) > 1 else 5000), indent=1))
