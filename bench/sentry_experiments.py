"""Small real experiments to check how Sentry prices and shows what WalletGuard measures.

E1 prompt caching (Anthropic cache_control on a long system prompt)
E2 our own gen_ai.cost.* written on chat spans: kept or recomputed?
E3 long-context tier: one prompt over 100K tokens, unprotected vs WalletGuard enforce
E4 a model Sentry has no price for (synthetic span, no model call, labelled as such)

Real money only for E1-E3 (a few cents). Needs SENTRY_DSN and ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from arena_agent.agent import AGENT_NAME, ExcursionAgent  # noqa: E402
from arena_agent.providers import AnthropicProvider  # noqa: E402
from arena_agent.scenarios import BY_ID  # noqa: E402
from arena_agent.tools import ToolBox  # noqa: E402
from walletguard import BudgetPolicy, Tracer, WalletGuard  # noqa: E402
from walletguard.pricing import price_for  # noqa: E402

MODEL = "claude-haiku-5-5"
RUN = "exp-" + time.strftime("%Y%m%d-%H%M%S")
HERE = os.path.dirname(__file__)


def walk(span):
    yield span
    for c in span.get("children", []):
        yield from walk(c)


def chats(tracer, start):
    out = []
    for root in tracer.roots[start:]:
        for s in walk(root.to_dict()):
            if s["op"] == "gen_ai.chat":
                a = s["attributes"]
                out.append({"trace_id": s["trace_id"], "span_id": s["span_id"], "model": a.get("gen_ai.request.model"),
                            "input_tokens": a.get("gen_ai.usage.input_tokens"),
                            "cached": a.get("gen_ai.usage.input_tokens.cached"),
                            "cache_write": a.get("gen_ai.usage.input_tokens.cache_write"),
                            "output_tokens": a.get("gen_ai.usage.output_tokens"),
                            "own_cost_usd": a.get("walletguard.call_cost_usd"),
                            "wrote_cost_attrs": "gen_ai.cost.total_tokens" in a})
    return out


def run_conv(tracer, name, scenario_id, *, cache=False, extra="", write_cost=False, guard=None, turns=None):
    sc = BY_ID[scenario_id]
    agent = ExcursionAgent(provider=AnthropicProvider(MODEL, cache_system=cache), tracer=tracer,
                           tools=ToolBox(faults=dict(sc.faults)), guard=guard, extra_system=extra,
                           write_sentry_cost_attrs=write_cost)
    cid = f"{RUN}:{name}"
    start = len(tracer.roots)
    results = [agent.handle(cid, t, d) for t, d in (turns or sc.turns)]
    return {"name": name, "conversation_id": cid, "stopped": any(r.stopped for r in results),
            "reasons": sorted({x for r in results for x in r.reasons}), "chats": chats(tracer, start)}


def main():
    if "--confirm-spend" not in sys.argv:
        sys.exit("pass --confirm-spend (E1-E3 call a real model, about US$0.10 in total)")
    tracer = Tracer()
    assert tracer.sentry_enabled, "SENTRY_DSN not set"
    handbook = open(os.path.join(HERE, "handbook.txt"), encoding="utf-8").read()
    out = {"run": RUN, "model": MODEL, "experiments": []}

    out["experiments"].append(run_conv(tracer, "e1-cache", "c_multiturn", cache=True, extra=handbook))
    out["experiments"].append(run_conv(tracer, "e1-nocache", "c_multiturn", cache=False, extra=handbook))
    out["experiments"].append(run_conv(tracer, "e2-own-cost-attrs", "c_quote", write_cost=True))

    big = handbook * 13  # roughly 105-110K tokens in one prompt
    question = big + "\n\nGiven all of the above, what is the pickup rule for Saona from Bavaro? One sentence."
    out["experiments"].append(run_conv(tracer, "e3-long-context-off", "c_hours", turns=[(question, None)]))
    g = WalletGuard(BudgetPolicy(max_usd_per_conversation=0.05), mode="enforce", tracer=tracer)
    out["experiments"].append(run_conv(tracer, "e3-long-context-enforce", "c_hours", guard=g, turns=[(question, None)]))

    # E4: synthetic span, NO model call, to see how Sentry prices a model it does not know.
    start = len(tracer.roots)
    cid = f"{RUN}:e4-unknown-model-synthetic"
    for model in ("deepseek-chat", "deepseek-v4-flash"):
        with tracer.invoke_agent(agent_name=AGENT_NAME, conversation_id=cid, user_text="synthetic repro",
                                 extra={"agent.synthetic_repro": True}):
            with tracer.chat(provider="deepseek", model=model, agent_name=AGENT_NAME) as cs:
                cs.set_attributes({"gen_ai.response.model": model, "gen_ai.usage.input_tokens": 100_000,
                                   "gen_ai.usage.output_tokens": 10_000, "gen_ai.usage.total_tokens": 110_000,
                                   "agent.synthetic_repro": True,
                                   "walletguard.call_cost_usd": round(price_for(model).cost(100_000, 10_000), 9)})
    out["experiments"].append({"name": "e4-unknown-model-synthetic", "conversation_id": cid,
                               "chats": chats(tracer, start), "note": "synthetic span, no model was called"})
    tracer.flush(10)
    path = os.path.join(HERE, "..", "results", RUN)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "experiments.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    for e in out["experiments"]:
        print(e["name"], e.get("stopped"), e.get("reasons"), len(e["chats"]),
              round(sum(c["own_cost_usd"] or 0 for c in e["chats"]), 6),
              [(c["input_tokens"], c["cached"], c["cache_write"]) for c in e["chats"]][:4])
    print("wrote", path)


if __name__ == "__main__":
    main()
