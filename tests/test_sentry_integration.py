"""Real sentry-sdk 3.x code path, captured by an in-process transport. Nothing leaves the machine."""

import json
import subprocess
import sys
import textwrap

SCRIPT = textwrap.dedent('''
    import json, sys
    import sentry_sdk
    from sentry_sdk.transport import Transport

    got = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                got.append({"type": item.headers.get("type"), "payload": item.payload.json})

    sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Capture, traces_sample_rate=1.0)

    from arena_agent.agent import ExcursionAgent
    from arena_agent.providers import ScriptedProvider
    from arena_agent.scenarios import BY_ID
    from arena_agent.tools import ToolBox
    from walletguard import BudgetPolicy, Tracer, WalletGuard

    sc = BY_ID["tool_loop"]
    tracer = Tracer()
    assert tracer.sentry_enabled
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    agent = ExcursionAgent(provider=ScriptedProvider(sc.behavior), tracer=tracer,
                           tools=ToolBox(faults=sc.faults), guard=guard)
    agent.handle("it:tool_loop", sc.turns[0][0])
    agent2 = ExcursionAgent(provider=ScriptedProvider(BY_ID["c_hours"].behavior), tracer=tracer, guard=guard)
    agent2.handle("it:c_hours", "hours?")
    sentry_sdk.flush(5)
    print(json.dumps(got, default=str))
''')


def _attrs(span):
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in span.get("attributes", {}).items()}


def test_walletguard_spans_attributes_and_alert_reach_sentry(tmp_path):
    proc = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    items = json.loads(proc.stdout.strip().splitlines()[-1])
    spans = [s for i in items if i["type"] == "span" for s in i["payload"]["items"]]
    events = [i["payload"] for i in items if i["type"] == "event"]
    by_op = {}
    for s in spans:
        by_op.setdefault(_attrs(s).get("sentry.op"), []).append(s)
    for op in ("gen_ai.invoke_agent", "gen_ai.chat", "gen_ai.execute_tool", "walletguard.check", "walletguard.trip"):
        assert op in by_op, (op, list(by_op))
    roots = by_op["gen_ai.invoke_agent"]
    assert len({r["trace_id"] for r in roots}) == len(roots) == 2  # one trace per agent turn
    loop_root = next(r for r in roots if _attrs(r)["gen_ai.conversation.id"] == "it:tool_loop")
    root = _attrs(loop_root)
    assert root["walletguard.state"] == "tripped" and root["walletguard.trip_reason"] == "tool_loop"
    assert root["walletguard.model_calls"] == 3 and root["gen_ai.conversation.id"] == "it:tool_loop"
    trip = by_op["walletguard.trip"][0]
    assert trip["parent_span_id"] == loop_root["span_id"]
    alert = [e for e in events if e.get("tags", {}).get("walletguard.trip_reason") == "tool_loop"]
    assert alert and alert[0]["level"] == "warning" and alert[0]["fingerprint"] == ["walletguard", "tool_loop"]
    assert any(b["category"] == "walletguard" for b in alert[0]["breadcrumbs"]["values"])
