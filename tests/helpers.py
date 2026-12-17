from arena_agent.agent import ExcursionAgent
from arena_agent.providers import ScriptedProvider
from arena_agent.tools import ToolBox
from walletguard import BudgetPolicy, Tracer, WalletGuard


def run(scenario, mode, tracer=None, policy=None):
    tracer = tracer or Tracer(use_sentry=False)
    guard = None if mode == "off" else WalletGuard(policy or BudgetPolicy(), mode=mode, tracer=tracer)
    tools = ToolBox(faults=dict(scenario.faults))
    agent = ExcursionAgent(provider=ScriptedProvider(scenario.behavior), tracer=tracer, tools=tools, guard=guard)
    cid = f"t:{scenario.id}:{mode}"
    results = [agent.handle(cid, text, d) for text, d in scenario.turns]
    return {"tracer": tracer, "guard": guard, "tools": tools, "results": results, "cid": cid,
            "model_calls": sum(r.model_calls for r in results),
            "tool_calls": sum(r.tool_calls for r in results)}
