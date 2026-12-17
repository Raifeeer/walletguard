"""Concurrent conversations on one Tracer and one WalletGuard never mix spans or trace ids."""

import asyncio
import json
import subprocess
import sys
import textwrap
import threading
import time

from walletguard import BudgetPolicy, Tracer, WalletGuard

N = 4
STEPS = 5


def _walk(span, out):
    for c in span.children:
        out.append(c)
        _walk(c, out)
    return out


def _check_local(tracer, expected):
    roots = tracer.roots
    assert len(roots) == expected
    assert len({r.trace_id for r in roots}) == expected
    for root in roots:
        cid = root.attributes["gen_ai.conversation.id"]
        kids = _walk(root, [])
        # every chat and tool span of this conversation, and nothing from another one
        assert len([k for k in kids if k.attributes.get("sentry.op") == "gen_ai.chat"]) == STEPS
        assert len([k for k in kids if k.attributes.get("sentry.op") == "gen_ai.execute_tool"]) == STEPS
        for k in kids:
            if "test.cid" in k.attributes:
                assert k.attributes["test.cid"] == cid
            assert k.trace_id == root.trace_id


def _turn_sync(tracer, guard, cid, pause):
    with tracer.invoke_agent(agent_name="t", conversation_id=cid, user_text="hi"):
        guard.begin_turn(cid)
        for i in range(STEPS):
            guard.before_model_call(cid, "deepseek-chat")
            with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t",
                             extra={"test.cid": cid}):
                pause()
                guard.after_model_call(cid, "deepseek-chat", 100 + i, 10)
            with tracer.execute_tool(tool_name="lookup", arguments={"i": i}, agent_name="t",
                                     extra={"test.cid": cid}):
                pause()
        guard.end_turn(cid)


def test_asyncio_four_conversations_do_not_mix():
    tracer = Tracer(use_sentry=False)
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)

    async def conv(cid):
        with tracer.invoke_agent(agent_name="t", conversation_id=cid, user_text="hi"):
            guard.begin_turn(cid)
            for i in range(STEPS):
                with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t",
                                 extra={"test.cid": cid}):
                    await asyncio.sleep(0.001)
                    guard.after_model_call(cid, "deepseek-chat", 100 + i, 10)
                with tracer.execute_tool(tool_name="lookup", arguments={"i": i}, agent_name="t",
                                         extra={"test.cid": cid}):
                    await asyncio.sleep(0.001)
            guard.end_turn(cid)

    async def main():
        await asyncio.gather(*(conv(f"async-{n}") for n in range(N)))

    asyncio.run(main())
    _check_local(tracer, N)
    for n in range(N):
        st = guard.state(f"async-{n}")
        assert st.model_calls == STEPS and st.input_tokens == sum(100 + i for i in range(STEPS))


def test_threads_four_conversations_do_not_mix():
    tracer = Tracer(use_sentry=False)
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    barrier = threading.Barrier(N)
    errors = []

    def worker(n):
        try:
            barrier.wait()
            _turn_sync(tracer, guard, f"thread-{n}", lambda: time.sleep(0.001))
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(N)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    _check_local(tracer, N)
    for n in range(N):
        assert guard.state(f"thread-{n}").model_calls == STEPS


def test_guard_state_is_capped_fifo():
    guard = WalletGuard(BudgetPolicy(), tracer=Tracer(use_sentry=False), max_conversations=3)
    for n in range(5):
        guard.begin_turn(f"c{n}")
    assert list(guard.conversations) == ["c2", "c3", "c4"]


SENTRY_SCRIPT = textwrap.dedent('''
    import asyncio, json, threading, time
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
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    STEPS = 5

    def turn(cid, pause):
        with tracer.invoke_agent(agent_name="t", conversation_id=cid, user_text="hi"):
            for i in range(STEPS):
                with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t",
                                 extra={"test.cid": cid}):
                    pause()
                    guard.after_model_call(cid, "deepseek-chat", 100, 10)
                with tracer.execute_tool(tool_name="lookup", arguments={"i": i}, agent_name="t",
                                         extra={"test.cid": cid}):
                    pause()
            guard.end_turn(cid)

    async def aturn(cid):
        with tracer.invoke_agent(agent_name="t", conversation_id=cid, user_text="hi"):
            for i in range(STEPS):
                with tracer.chat(provider="deepseek", model="deepseek-chat", agent_name="t",
                                 extra={"test.cid": cid}):
                    await asyncio.sleep(0.002)
                with tracer.execute_tool(tool_name="lookup", arguments={"i": i}, agent_name="t",
                                         extra={"test.cid": cid}):
                    await asyncio.sleep(0.002)

    async def main():
        await asyncio.gather(*(aturn(f"async-{n}") for n in range(4)))
    asyncio.run(main())

    barrier = threading.Barrier(4)
    def worker(n):
        barrier.wait()
        turn(f"thread-{n}", lambda: time.sleep(0.002))
    ts = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    # a second turn of an existing conversation joins that conversation's trace
    turn("thread-0", lambda: None)
    sentry_sdk.flush(5)
    print(json.dumps(got, default=str))
''')


def _attrs(span):
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in span.get("attributes", {}).items()}


def test_real_sentry_sdk_concurrent_conversations_keep_their_own_trace():
    proc = subprocess.run([sys.executable, "-c", SENTRY_SCRIPT], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    spans = json.loads(proc.stdout.strip().splitlines()[-1])
    by_id = {s["span_id"]: s for s in spans}
    roots = [s for s in spans if _attrs(s).get("sentry.op") == "gen_ai.invoke_agent"]
    assert len(roots) == 9  # 4 async + 4 threads + 1 follow-up turn
    trace_of = {}
    for r in roots:
        cid = _attrs(r)["gen_ai.conversation.id"]
        trace_of.setdefault(cid, set()).add(r["trace_id"])
    assert len(trace_of) == 8
    assert all(len(v) == 1 for v in trace_of.values())  # follow-up turn reused its trace
    assert len({next(iter(v)) for v in trace_of.values()}) == 8  # no two conversations share a trace
    checked = 0
    for s in spans:
        cid = _attrs(s).get("test.cid")
        if cid is None:
            continue
        checked += 1
        assert s["trace_id"] in trace_of[cid]
        parent = by_id[s["parent_span_id"]]
        assert _attrs(parent)["gen_ai.conversation.id"] == cid
    assert checked == 9 * 2 * 5
