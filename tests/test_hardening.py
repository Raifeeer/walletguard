"""Adversarial tests for the round-2 audit: latched stops, reserved spend, strict privacy, arena DoS."""

import asyncio
import io
import json
import subprocess
import sys
import textwrap
import threading
import time
from datetime import datetime, timezone

import pytest

from arena_agent import live
from arena_agent.providers import ScriptedProvider
from arena_agent.scenarios import BY_ID
from walletguard import BudgetPolicy, Price, Tracer, WalletGuard, register_price
from walletguard.policy import PROJECTED_OVERSPEND, TOOL_CALLS_PER_TURN, TOOL_LOOP, USD_BUDGET

# $1 / $5 per million: 10K in + 1K out = $0.015 a call, so 50 calls = $0.75 and a $0.05 cap allows 3.
register_price("hardening-model", Price(1.0, 5.0, 0.1, "test"))
CALL_USD = 0.015
CAP = 0.05


def guard(mode="enforce", **kw):
    return WalletGuard(BudgetPolicy(**kw), mode=mode, tracer=Tracer(use_sentry=False))


# -- latched breaker -----------------------------------------------------------------------
def _loop_until_trip(g, cid="c"):
    g.begin_turn(cid)
    for _ in range(3):
        d = g.before_model_call(cid, "hardening-model", 100, max_output_tokens=50)
        g.after_model_call(cid, "hardening-model", 100, 50, call_id=d.call_id)
        g.before_tool_call(cid, "check_availability", {"tour": "saona"})
        g.after_tool_call(cid, "check_availability", {"tour": "saona"}, ok=True)
    d = g.before_model_call(cid, "hardening-model", 100, max_output_tokens=50)
    assert d.should_stop and TOOL_LOOP in d.reasons
    return d


def test_stop_latches_for_later_calls_in_the_same_turn():
    g = guard()
    _loop_until_trip(g)
    for est in (0, 10, 100):  # asking again, with any estimate, is still a stop
        d = g.before_model_call("c", "hardening-model", est, max_output_tokens=0)
        assert d.should_stop and TOOL_LOOP in d.reasons and d.call_id is None
    assert g.summary("c")["walletguard.model_calls"] == 3


def test_stop_latches_across_turns_and_tools_until_reset():
    g = guard()
    _loop_until_trip(g)
    assert g.begin_turn("c").should_stop
    assert g.before_model_call("c", "hardening-model", 1).should_stop
    assert g.before_tool_call("c", "check_availability", {"tour": "x"}).should_stop  # skip, not run
    g.reset("c")
    assert not g.begin_turn("c").should_stop
    assert not g.before_model_call("c", "hardening-model", 1, max_output_tokens=1).should_stop


def test_usd_stop_latches_and_reset_without_clearing_spend_trips_again():
    g = guard(max_usd_per_conversation=0.02)
    g.begin_turn("c")
    d = g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000)
    g.after_model_call("c", "hardening-model", 10_000, 1_000, call_id=d.call_id)
    d = g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000)
    assert d.should_stop and PROJECTED_OVERSPEND in d.reasons
    assert g.before_model_call("c", "hardening-model", 0, max_output_tokens=0).should_stop
    assert g.begin_turn("c").should_stop
    g.reset("c")
    g.begin_turn("c")
    assert g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000).should_stop
    g.reset("c", clear_spend=True)
    g.begin_turn("c")
    assert not g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000).should_stop


def test_output_counts_toward_the_cap():
    # Friday's case: a $0.01 cap and a call that can write 100K tokens must not go through.
    g = guard(max_usd_per_conversation=0.01)
    g.begin_turn("c")
    d = g.before_model_call("c", "hardening-model", 100, max_output_tokens=100_000)
    assert d.should_stop and PROJECTED_OVERSPEND in d.reasons


def test_tool_fan_out_is_skipped_past_the_turn_limit():
    g = guard(max_tool_calls_per_turn=12)
    g.begin_turn("c")
    ran = sum(not g.before_tool_call("c", f"t{i}", {"i": i}).should_stop for i in range(5_000))
    assert ran == 12
    assert TOOL_CALLS_PER_TURN in g.summary("c")["walletguard.trip_reason"]


def test_observe_mode_never_latches():
    g = guard(mode="observe")
    g.begin_turn("c")
    for _ in range(4):
        g.before_tool_call("c", "t", {"a": 1})
    d = g.before_model_call("c", "hardening-model", 1, max_output_tokens=1)
    assert d.breached and not d.should_stop
    assert not g.begin_turn("c").should_stop


def test_stop_message_names_the_reason():
    d = _loop_until_trip(guard())
    assert "same tool call" in d.message and "budget" not in d.message


# -- reserved spend under concurrency --------------------------------------------------------
def _threaded_burst(g, n, latency):
    allowed, lock = [], threading.Lock()
    barrier = threading.Barrier(n)

    def one():
        barrier.wait()
        d = g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000)
        if d.should_stop:
            return
        with lock:
            allowed.append(d.call_id)
        time.sleep(latency)  # the provider is slow; every other thread checks meanwhile
        g.after_model_call("c", "hardening-model", 10_000, 1_000, call_id=d.call_id)

    ts = [threading.Thread(target=one) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return allowed


def test_50_threads_never_spend_past_the_cap():
    g = guard(max_usd_per_conversation=CAP, max_model_calls_per_turn=100)
    g.begin_turn("c")
    allowed = _threaded_burst(g, 50, 0.05)
    spent = g.summary("c")["walletguard.cost_usd"]
    assert spent <= CAP
    assert len(allowed) == int(CAP // CALL_USD) == 3
    assert not g.state("c").in_flight


def test_50_asyncio_tasks_never_spend_past_the_cap():
    g = guard(max_usd_per_conversation=CAP, max_model_calls_per_turn=100)
    g.begin_turn("c")

    async def one():
        d = g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000)
        if d.should_stop:
            return 0
        await asyncio.sleep(0.02)
        g.after_model_call("c", "hardening-model", 10_000, 1_000, call_id=d.call_id)
        return 1

    async def burst():
        return sum(await asyncio.gather(*(one() for _ in range(50))))

    assert asyncio.run(burst()) == 3
    assert g.summary("c")["walletguard.cost_usd"] <= CAP


def test_concurrent_calls_respect_model_calls_per_turn():
    g = guard(max_usd_per_conversation=100.0, max_model_calls_per_turn=8)
    g.begin_turn("c")
    assert len(_threaded_burst(g, 50, 0.02)) == 8


def test_failed_calls_release_their_reservation():
    g = guard(max_usd_per_conversation=CAP, max_model_calls_per_turn=100)
    g.begin_turn("c")
    for _ in range(20):  # 20 failures, none billed, must not eat the budget
        d = g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000)
        assert not d.should_stop
        g.release_call("c", d.call_id)
    assert g.summary("c")["walletguard.cost_usd"] == 0 and not g.state("c").in_flight
    assert not g.before_model_call("c", "hardening-model", 10_000, max_output_tokens=1_000).should_stop


def test_agent_releases_reservation_when_provider_raises():
    from arena_agent.agent import ExcursionAgent

    class Boom:
        provider, model = "deepseek", "hardening-model"

        def complete(self, *a, **k):
            raise RuntimeError("provider down")

    g = guard(max_usd_per_conversation=CAP)
    agent = ExcursionAgent(provider=Boom(), tracer=g.tracer, guard=g)
    with pytest.raises(RuntimeError):
        agent.handle("c", "hello")
    assert not g.state("c").in_flight


def test_negative_usage_is_not_a_refund():
    g = guard()
    g.begin_turn("c")
    d = g.before_model_call("c", "hardening-model", 10)
    g.after_model_call("c", "hardening-model", -1_000_000, -5, call_id=d.call_id)
    assert g.summary("c")["walletguard.cost_usd"] == 0


def test_eviction_does_not_unstop_a_tripped_conversation():
    g = WalletGuard(BudgetPolicy(), tracer=Tracer(use_sentry=False), max_conversations=3)
    _loop_until_trip(g, "stopped")
    for i in range(10):
        g.begin_turn(f"other{i}")
    assert g.begin_turn("stopped").should_stop


# -- strict privacy -----------------------------------------------------------------------------
PRIVACY_SCRIPT = textwrap.dedent('''
    import json
    import sentry_sdk
    from sentry_sdk.transport import Transport

    got = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                got.append(item.payload.json)

    sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Capture, traces_sample_rate=1.0)

    from arena_agent.agent import ExcursionAgent
    from arena_agent.providers import ModelResponse, ToolCall
    from walletguard import BudgetPolicy, Tracer, WalletGuard
    from walletguard.audit import turns_from_local
    from walletguard.trace_to_test import cases_from_turns, render

    class Leaky:
        provider, model = "deepseek", "deepseek-chat"
        n = 0
        def complete(self, system, messages, tools, max_tokens=1024):
            self.n += 1
            call = ToolCall(f"t{self.n}", "check_availability", {"tour_id": "SECRETARG-7731", "pax": 4})
            return ModelResponse("SECRETREPLY-5521", [call], 500, 40, 0, "tool_calls")

    class Tools:
        def run(self, name, args):
            return {"status": "pending", "note": "SECRETRESULT-9902"}

    tracer = Tracer()  # record_content defaults to False
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    agent = ExcursionAgent(provider=Leaky(), tracer=tracer, tools=Tools(), guard=guard)
    out = agent.handle("conv-1", "SECRETPROMPT-1188 my phone is 809-555-0101")
    # An internal WalletGuard error: its stack frames hold the tool arguments as locals.
    def boom(self, sigs):
        raise RuntimeError("detector bug")
    WalletGuard._oscillation = boom
    guard.before_tool_call("conv-2", "check_availability", {"tour_id": "SECRETARG-7731"})
    sentry_sdk.flush(5)
    local = json.dumps(tracer.export(), default=str)
    case_src = render(cases_from_turns(turns_from_local(tracer.export())))
    print(json.dumps({"stopped": out.stopped, "reasons": list(out.reasons),
                      "sentry": json.dumps(got, default=str), "local": local,
                      "alerts": json.dumps(tracer.alerts, default=str), "cases": case_src}))
''')

SECRETS = ("SECRETARG-7731", "SECRETREPLY-5521", "SECRETRESULT-9902", "SECRETPROMPT-1188", "809-555-0101")


def test_record_content_false_sends_no_content_anywhere():
    proc = subprocess.run([sys.executable, "-c", PRIVACY_SCRIPT], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["stopped"] and TOOL_LOOP in out["reasons"]  # the loop was caught...
    sent = out["sentry"]
    assert '"walletguard.trip"' in sent or "walletguard.trip" in sent  # ...and the trip reached Sentry
    assert "WalletGuard stopped a conversation: tool_loop" in sent      # ...with its alert event
    for where in ("sentry", "local", "alerts", "cases"):
        for secret in SECRETS:
            assert secret not in out[where], (secret, where)
    assert "detector bug" in sent and "walletguard.internal_error" in sent  # the error is still reported
    assert "gen_ai.tool.call.arguments" not in sent
    assert "args_fingerprint" in sent
    assert "conv-1" not in out["cases"]


# -- arena: bad requests never touch the budget ---------------------------------------------------
class CountingStore:
    def __init__(self):
        self.spent, self.reserves, self.runs = 0.0, 0, []

    def status(self):
        return {"day": "d", "spent_usd": self.spent, "requests": 0, "hour": "h",
                "daily_cap_usd": live.DAILY_CAP_USD, "remaining_usd": live.DAILY_CAP_USD - self.spent}

    def reserve(self, ip_hash, amount):
        if self.spent + amount > live.DAILY_CAP_USD:
            return False, "daily_cap"
        self.reserves += 1
        self.spent += amount
        return True, None

    def settle(self, ip_hash, reserved, actual, *, day, hour, row):
        self.spent += actual - reserved
        self.runs.append(row)
        return self.spent


BAD_BODIES = [
    {"mode": "enforce", "scenario": "custom", "text": "hi", "fault": []},
    {"mode": "enforce", "scenario": "custom", "text": "hi", "fault": {}},
    {"mode": "enforce", "scenario": "custom", "text": "hi", "fault": "nope"},
    {"mode": "enforce", "scenario": "custom", "text": 123},
    {"mode": "enforce", "scenario": "custom", "text": ["a"]},
    {"mode": "enforce", "scenario": "custom", "text": "x" * 5000},
    {"mode": "enforce", "scenario": "custom", "text": "   "},
    {"mode": ["off"], "scenario": "tool_loop"},
    {"mode": "off", "scenario": {"a": 1}},
    {"mode": "off", "scenario": "unknown"},
    {"mode": "off", "scenario": "tool_loop", "extra": 1},
    {"mode": "off", "scenario": "tool_loop", "text": "sneaky"},
    ["not", "an", "object"],
    None,
]


def test_bad_requests_never_reserve_budget():
    store = CountingStore()
    for _ in range(3):  # 42 bad requests in total
        for body in BAD_BODIES:
            code, out = live.handle_request(body, "1.2.3.4", store=store, provider=None)
            assert code == 400, (body, code, out)
    assert store.reserves == 0 and store.spent == 0.0
    # The arena still works afterwards.
    code, out = live.handle_request({"mode": "enforce", "scenario": "tool_loop"}, "1.2.3.4", store=store,
                                    provider=ScriptedProvider(BY_ID["tool_loop"].behavior, model="scripted"))
    assert code == 200


def test_run_failing_before_the_model_is_charged_zero(monkeypatch):
    store = CountingStore()

    def explode(*a, **k):
        raise TypeError("bug before any model call")

    monkeypatch.setattr(live, "run_conversation", explode)
    for _ in range(12):
        code, out = live.handle_request({"mode": "off", "scenario": "tool_loop"}, "ip", store=store)
        assert code == 502 and out["error"] == "model_error"
    assert store.spent == 0.0 and len(store.runs) == 12


class _OffPeakClock(datetime):
    """Fixed UTC clock, Monday 2026-12-21 15:00 UTC: outside DeepSeek peak hours."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


def test_provider_failure_mid_run_charges_only_what_it_could_have_used(monkeypatch):
    monkeypatch.setattr(live, "Tracer", lambda: Tracer(use_sentry=False))
    # Default DeepSeek pricing follows the UTC clock (peak hours double it),
    # so pin both the arena clock and the library clock to an off-peak hour:
    # the assertion below assumes off-peak prices.
    monkeypatch.setattr(live, "datetime", _OffPeakClock)
    monkeypatch.setattr("walletguard.pricing.utcnow",
                        lambda: datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc))
    register_price("deepseek-chat", Price(0.15, 0.60, 0.003))
    store = CountingStore()

    class FailsSecond(ScriptedProvider):
        provider = "deepseek"

        def complete(self, system, messages, tools, max_tokens=1024):
            if self.call >= 1:
                raise TimeoutError("read timeout")
            return super().complete(system, messages, tools, max_tokens)

    code, out = live.handle_request({"mode": "off", "scenario": "tool_loop"}, "ip", store=store,
                                    provider=FailsSecond(BY_ID["tool_loop"].behavior, model="deepseek-chat"))
    assert code == 502
    assert 0 < store.spent < 0.001  # one small call plus one in-flight worst case, not the $0.02 cap


@pytest.mark.parametrize("ctype,length,raw,status", [
    ("text/plain", "2", b"{}", 415),
    (None, "2", b"{}", 415),
    ("application/json", "-5", b"{}", 400),
    ("application/json", "abc", b"{}", 411),
    ("application/json", None, b"{}", 411),
    ("application/json", "99999", b"{}", 413),
    ("application/json", "5", b"{oops", 400),
    ("application/json", "4", b"[1] ", 400),
])
def test_http_layer_rejects_bad_requests(ctype, length, raw, status):
    with pytest.raises(live.BadRequest) as exc:
        live.parse_body(ctype, length, io.BytesIO(raw).read)
    assert exc.value.status == status


def test_http_layer_accepts_json():
    body = b'{"mode": "off", "scenario": "tool_loop"}'
    assert live.parse_body("application/json; charset=utf-8", str(len(body)), io.BytesIO(body).read)["mode"] == "off"
