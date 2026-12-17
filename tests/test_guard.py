import pytest

import walletguard.guard as guard_mod
from walletguard import BudgetPolicy, Tracer, WalletGuard
from walletguard.policy import (CONTEXT_GROWTH, DUPLICATE_DELIVERY, MODEL_CALLS_PER_TURN, OSCILLATION,
                                PROJECTED_OVERSPEND, RETRY_STORM, RUNAWAY_OUTPUT, TOOL_CALLS_PER_TURN,
                                TOOL_LOOP, TURN_TOKENS, USD_BUDGET)
from walletguard.pricing import Price


def make(mode="enforce", **kw):
    return WalletGuard(BudgetPolicy(**kw), mode=mode, tracer=Tracer(use_sentry=False))


def model(g, cid="c", inp=100, out=50, model_id="claude-haiku-5-5", finish="end_turn"):
    d = g.before_model_call(cid, model_id)
    if not d.should_stop:
        g.after_model_call(cid, model_id, inp, out, 0, finish)
    return d


def test_clean_turn_allows_and_tags_ok():
    g = make()
    assert not g.begin_turn("c", "m1").breached
    assert not model(g).breached
    s = g.summary("c")
    assert s["walletguard.state"] == "ok" and s["walletguard.trip_reason"] is None
    assert s["walletguard.model_calls"] == 1 and s["walletguard.tokens_total"] == 150


def test_tool_loop_is_cut_at_the_next_model_call_not_mid_tool():
    g = make()
    g.begin_turn("c")
    for i in range(3):
        model(g)
        d = g.before_tool_call("c", "check_availability", {"tour_id": "saona", "pax": 4})
        assert not d.should_stop  # never cut while the model is waiting on a tool
        g.after_tool_call("c", "check_availability", {"tour_id": "saona", "pax": 4}, ok=True)
    d = g.before_model_call("c", "claude-haiku-5-5")
    assert d.should_stop and TOOL_LOOP in d.reasons and d.message


def test_argument_order_does_not_hide_a_loop():
    g = make()
    g.begin_turn("c")
    for args in ({"a": 1, "b": 2}, {"b": 2, "a": 1}, {"a": 1, "b": 2}):
        g.before_tool_call("c", "t", args)
    assert TOOL_LOOP in g.before_model_call("c", "m").reasons


def test_different_arguments_are_not_a_loop():
    g = make()
    g.begin_turn("c")
    for d in ("2026-12-26", "2026-12-27", "2026-12-28"):
        g.before_tool_call("c", "check_availability", {"date": d})
    assert not g.before_model_call("c", "m").breached


def test_oscillation_a_b_a_b():
    g = make()
    g.begin_turn("c")
    for name in ("details", "availability", "details", "availability"):
        g.before_tool_call("c", name, {})
    d = g.before_model_call("c", "m")
    assert OSCILLATION in d.reasons and d.detail[OSCILLATION]["cycle"] == ["details", "availability"]


def test_retry_storm_counts_consecutive_failures_only():
    g = make()
    g.begin_turn("c")
    for ok in (False, False, True, False, False):
        g.after_tool_call("c", "cal", {}, ok=ok, error_type="ToolUnavailable")
    assert not g.before_model_call("c", "m").breached
    g.after_tool_call("c", "cal", {}, ok=False)
    assert RETRY_STORM in g.before_model_call("c", "m").reasons


def test_usd_budget_is_sticky_for_the_conversation():
    g = make(max_usd_per_conversation=0.0001, prices={"m": Price(1.0, 1.0)})
    g.begin_turn("c")
    g.after_model_call("c", "m", 200, 0)
    assert USD_BUDGET in g.before_model_call("c", "m").reasons
    assert g.begin_turn("c").should_stop  # next turn is still stopped


def test_projected_overspend_stops_before_paying_for_a_huge_prompt():
    g = make(max_usd_per_conversation=0.01, prices={"m": Price(1.0, 1.0)})
    g.begin_turn("c")
    d = g.before_model_call("c", "m", estimated_input_tokens=50_000)
    assert d.should_stop and PROJECTED_OVERSPEND in d.reasons


def test_turn_limits():
    g = make(max_model_calls_per_turn=2, max_tool_calls_per_turn=2, max_tokens_per_turn=1000)
    g.begin_turn("c")
    model(g, inp=400, out=100)
    model(g, inp=400, out=200)
    for i in range(3):
        g.before_tool_call("c", f"t{i}", {})
    d = g.before_model_call("c", "m")
    assert {MODEL_CALLS_PER_TURN, TOOL_CALLS_PER_TURN, TURN_TOKENS} <= set(d.reasons)
    assert g.begin_turn("c").should_stop  # the stop latches across turns
    g.reset("c")
    g.begin_turn("c")  # after reset, turn-level limits start over
    assert not g.before_model_call("c", "m").breached


def test_context_growth_needs_growth_and_size():
    g = make(context_growth_min_tokens=1000, context_growth_factor=3, context_growth_window=3)
    g.begin_turn("c")
    for inp in (300, 600, 800):
        model(g, inp=inp)
    assert not g.before_model_call("c", "m").breached  # small
    g.after_model_call("c", "m", 1200, 10)
    assert CONTEXT_GROWTH in g.before_model_call("c", "m").reasons


def test_runaway_output_after_two_truncated_calls():
    g = make()
    g.begin_turn("c")
    model(g, out=1024, finish="max_tokens")
    assert not g.before_model_call("c", "m").breached
    g.after_model_call("c", "m", 100, 1024, 0, "max_tokens")
    assert RUNAWAY_OUTPUT in g.before_model_call("c", "m").reasons


def test_duplicate_delivery_skipped_in_enforce_and_recorded_in_observe():
    g = make()
    assert not g.begin_turn("c", "wamid.1").breached
    d = g.begin_turn("c", "wamid.1")
    assert d.should_stop and d.action == "skip" and DUPLICATE_DELIVERY in d.reasons
    o = make("observe")
    o.begin_turn("c", "wamid.1")
    d = o.begin_turn("c", "wamid.1")
    assert d.breached and not d.should_stop


def test_observe_never_stops_but_tags_and_alerts():
    g = make("observe")
    g.begin_turn("c")
    for _ in range(4):
        g.before_tool_call("c", "t", {"x": 1})
    d = g.before_model_call("c", "m")
    assert not d.should_stop and TOOL_LOOP in d.reasons
    assert g.summary("c")["walletguard.state"] == "warn"
    assert g.tracer.alerts and g.tracer.alerts[0]["mode"] == "observe"


def test_fail_open_when_the_guard_itself_breaks(monkeypatch):
    g = make()
    g.begin_turn("c")

    def boom(*a, **k):
        raise ZeroDivisionError("pricing table broke")

    monkeypatch.setattr(guard_mod, "price_for", boom)
    assert g.after_model_call("c", "m", 10, 10) is None  # did not raise
    d = g.before_model_call("c", "m", estimated_input_tokens=10)
    assert d.fail_open and not d.should_stop
    assert g.internal_errors == 2 and len(g.tracer.internal_errors) == 2


def test_checks_and_trip_spans_are_recorded_under_the_current_span():
    t = Tracer(use_sentry=False)
    g = WalletGuard(BudgetPolicy(), tracer=t)
    with t.invoke_agent(agent_name="A", conversation_id="c", user_text="hi"):
        g.begin_turn("c")
        for _ in range(3):
            g.before_tool_call("c", "t", {})
        g.before_model_call("c", "m")
        g.end_turn("c")
    root = t.export()[0]
    ops = [c["op"] for c in root["children"]]
    assert "walletguard.check" in ops and "walletguard.trip" in ops
    assert root["attributes"]["walletguard.state"] == "tripped"
    assert root["attributes"]["walletguard.trip_reason"] == "tool_loop"


def test_invalid_mode():
    with pytest.raises(ValueError):
        WalletGuard(mode="block")
