"""Runs the README quick start verbatim against the real sentry-sdk (in-memory transport)."""

import json
import pathlib
import re
import subprocess
import sys
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent.parent
INIT = "sentry_sdk.init(dsn=SENTRY_DSN, traces_sample_rate=1.0)"

HARNESS = textwrap.dedent('''
    import json
    from types import SimpleNamespace
    from sentry_sdk.transport import Transport

    got = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers.get("type") == "span":
                    got.extend(item.payload.json["items"])

    SENTRY_DSN = "https://public@example.invalid/1"

    def estimate_tokens(messages):
        return 50 * len(messages)

    def call_model(messages, max_tokens=600):
        # a model stuck on a tool that keeps answering "pending"
        call = SimpleNamespace(name="check_availability", arguments={"tour": "saona", "date": "2026-12-26"})
        return SimpleNamespace(text="", tool_calls=[call], input_tokens=400 + 40 * len(messages),
                               output_tokens=30, cached_input_tokens=0, finish_reason="tool_calls")

    def run_tool(call):
        return True, '{"status": "pending", "hint": "call again"}'
''')


def _snippet():
    readme = (ROOT / "README.md").read_text()
    section = readme.split("## Quick start", 1)[1]
    code = re.search(r"~~~python\n(.*?)~~~".replace("~", chr(96)), section, re.S).group(1)
    assert INIT in code
    return code.replace(INIT, INIT[:-1] + ", transport=Capture)")


def _attrs(span):
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in span.get("attributes", {}).items()}


def test_readme_quick_start_runs_and_tags_invoke_agent():
    script = HARNESS + _snippet() + textwrap.dedent('''
        reply = handle("readme-1", "Do you have 4 seats for Saona on 2026-12-26?")
        again = handle("readme-1", "Hello? Any news?")   # latched: no model call
        assert again == reply, (again, reply)
        import sentry_sdk
        sentry_sdk.flush(5)
        print(json.dumps({"reply": reply, "spans": got}, default=str))
    ''')
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["reply"]  # the stop message
    spans = out["spans"]
    roots = [_attrs(s) for s in spans if _attrs(s).get("sentry.op") == "gen_ai.invoke_agent"]
    assert len(roots) == 2
    root = roots[0]
    assert root["walletguard.state"] == "tripped" and root["walletguard.trip_reason"] == "tool_loop"
    assert root["walletguard.model_calls"] == 3
    chats = [_attrs(s) for s in spans if _attrs(s).get("sentry.op") == "gen_ai.chat"]
    assert len(chats) == 3 and all(c["gen_ai.cost.total_tokens"] > 0 for c in chats)  # none on the 2nd turn
    assert "gen_ai.input.messages" not in root
