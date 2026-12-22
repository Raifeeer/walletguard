"""The library itself writes the exact cost into gen_ai.cost.* (real sentry-sdk path, in-memory transport)."""

import json
import subprocess
import sys
import textwrap

from walletguard import BudgetPolicy, Tracer, WalletGuard, cost_attributes
from walletguard.pricing import price_for

SCRIPT = textwrap.dedent('''
    import json
    import sentry_sdk
    from sentry_sdk.transport import Transport

    got = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers.get("type") == "span":
                    got.extend(item.payload.json["items"])

    sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Capture, traces_sample_rate=1.0)
    from walletguard import BudgetPolicy, Tracer, WalletGuard
    tracer = Tracer()
    guard = WalletGuard(BudgetPolicy(max_usd_per_conversation=1.0), mode="enforce", tracer=tracer)
    off = WalletGuard(BudgetPolicy(), mode="observe", tracer=tracer, write_sentry_cost=False)
    with tracer.invoke_agent(agent_name="t", conversation_id="cost-1", user_text="hi"):
        # the 165K-token Haiku 5.5 call from the benchmark (span 88283026e4fb946b)
        with tracer.chat(provider="anthropic", model="claude-haiku-5-5", agent_name="t", extra={"test.n": 1}):
            guard.after_model_call("cost-1", "claude-haiku-5-5", 165538, 161)
        with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t", extra={"test.n": 2}):
            guard.after_model_call("cost-1", "deepseek-chat", 3893, 273, cached_input_tokens=3072)
        with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t", extra={"test.n": 3}):
            off.after_model_call("cost-1", "deepseek-chat", 1000, 10)
        guard.end_turn("cost-1")
    sentry_sdk.flush(5)
    print(json.dumps(got, default=str))
''')


def _attrs(span):
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in span.get("attributes", {}).items()}


def test_library_emits_exact_gen_ai_cost_to_sentry():
    proc = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    spans = json.loads(proc.stdout.strip().splitlines()[-1])
    chats = {_attrs(s)["test.n"]: _attrs(s) for s in spans if _attrs(s).get("sentry.op") == "gen_ai.chat"}
    haiku = chats[1]
    # long-context tier: $0.50/M in, $2.50/M out over 100K prompt tokens
    assert haiku["gen_ai.cost.input_tokens"] == round(165538 * 0.50 / 1e6, 9)
    assert haiku["gen_ai.cost.output_tokens"] == round(161 * 2.50 / 1e6, 9)
    assert abs(haiku["gen_ai.cost.total_tokens"] - 0.0831715) < 1e-9  # shown as $0.083172
    assert haiku["gen_ai.usage.input_tokens"] == 165538 and haiku["gen_ai.usage.output_tokens"] == 161
    ds = chats[2]
    expected = price_for("deepseek-chat").cost(3893, 273, cached_input_tokens=3072)
    assert abs(ds["gen_ai.cost.total_tokens"] - expected) < 1e-12
    assert ds["gen_ai.usage.input_tokens.cached"] == 3072
    assert "gen_ai.cost.total_tokens" not in chats[3]  # write_sentry_cost=False
    root = next(_attrs(s) for s in spans if _attrs(s).get("sentry.op") == "gen_ai.invoke_agent")
    assert "gen_ai.input.messages" not in root  # content is opt-in
    assert root["walletguard.model_calls"] == 2


def test_cost_attributes_split_adds_up():
    a = cost_attributes("claude-haiku-5-5", 50_000, 400, cached_input_tokens=10_000)
    assert abs(a["gen_ai.cost.input_tokens"] + a["gen_ai.cost.output_tokens"] - a["gen_ai.cost.total_tokens"]) < 1e-9


def test_cost_written_only_on_chat_spans_and_content_is_opt_in():
    t = Tracer(use_sentry=False)
    g = WalletGuard(BudgetPolicy(), tracer=t)
    with t.invoke_agent(agent_name="a", conversation_id="c", user_text="secret") as root:
        g.after_model_call("c", "deepseek-chat", 100, 10)  # not inside a chat span
        with t.chat(provider="deepseek", model="deepseek-chat", agent_name="a",
                    messages=[{"role": "user", "content": "secret"}]) as chat:
            g.after_model_call("c", "deepseek-chat", 100, 10)
    assert "gen_ai.cost.total_tokens" not in root.local.attributes
    assert chat.local.attributes["gen_ai.cost.total_tokens"] > 0
    assert "gen_ai.input.messages" not in root.local.attributes
    assert "gen_ai.input.messages" not in chat.local.attributes
    t2 = Tracer(use_sentry=False, record_content=True)
    with t2.invoke_agent(agent_name="a", conversation_id="c", user_text="ok") as root2:
        pass
    assert "gen_ai.input.messages" in root2.local.attributes
