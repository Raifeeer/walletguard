"""Dedicated tests for the four WalletGuard fixes: delivery retry, DeepSeek peak
hours, BudgetPolicy price merge, and the tool_loop stop message.
"""

from datetime import datetime, timezone

import pytest

from walletguard import BudgetPolicy, Price, Tracer, WalletGuard, price_for
from walletguard.policy import DUPLICATE_DELIVERY, TOOL_LOOP, stop_text
from walletguard.pricing import DEFAULT_PRICES, is_deepseek_peak


def _guard(**kw):
    return WalletGuard(BudgetPolicy(**kw), mode="enforce", tracer=Tracer(use_sentry=False))


def test_booking_timeout_after_commit_keeps_delivery_deduped():
    """create_booking saves the booking, then times out. The turn fails.

    The webhook retry with the same delivery_id is skipped, so there is still one booking.
    """
    from arena_agent.agent import ExcursionAgent
    from arena_agent.providers import ModelResponse, ToolCall
    from arena_agent.tools import ToolBox

    class BookThenTimeout(ToolBox):
        def run(self, name, arguments):
            result = super().run(name, arguments)
            if name == "create_booking":
                raise TimeoutError("booking API timed out after commit")
            return result

    class AskToBook:
        provider, model = "scripted", "scripted"

        def complete(self, system, messages, tools, max_tokens=1024):
            if any(m.get("role") == "tool" for m in messages):
                raise TimeoutError("follow-up model call failed")
            return ModelResponse("", [ToolCall("t1", "create_booking", {
                "tour_id": "saona", "date": "2026-12-26", "pax": 2, "customer_name": "Ada",
            })], 40, 10, 0, "tool_calls")

    tools = BookThenTimeout()
    tracer = Tracer(use_sentry=False)
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    agent = ExcursionAgent(provider=AskToBook(), tracer=tracer, tools=tools, guard=guard)

    # The agent catches the tool timeout and continues; the follow-up model call then fails.
    with pytest.raises(TimeoutError):
        agent.handle("c", "Book Saona for Ada", "wamid.book-timeout")
    assert len(tools.bookings) == 1
    assert "wamid.book-timeout" in guard.state("c").seen_deliveries

    retry = agent.handle("c", "Book Saona for Ada", "wamid.book-timeout")
    assert retry.skipped and DUPLICATE_DELIVERY in retry.reasons
    assert len(tools.bookings) == 1


def test_blocked_side_effect_tool_does_not_prevent_delivery_retry():
    g = _guard(max_tool_calls_per_turn=0)
    g.begin_turn("c", "wamid.blocked")
    blocked = g.before_tool_call("c", "create_booking", {"tour_id": "saona"})
    assert blocked.should_stop
    assert not g.state("c").turn_side_effect
    g.end_turn("c", ok=False)
    retry = g.begin_turn("c", "wamid.blocked")
    assert not retry.should_stop and not retry.breached


def test_failed_delivery_after_create_booking_is_not_retried():
    """create_booking succeeds, the follow-up model call fails, the webhook retries.

    The delivery_id stays deduplicated, so the retry cannot create a second booking.
    """
    from arena_agent.agent import ExcursionAgent
    from arena_agent.providers import ModelResponse, ToolCall
    from arena_agent.tools import ToolBox

    class BookThenFail:
        provider, model = "scripted", "scripted"

        def __init__(self):
            self.calls = 0

        def complete(self, system, messages, tools, max_tokens=1024):
            self.calls += 1
            if self.calls == 1:
                return ModelResponse("", [ToolCall("t1", "create_booking", {
                    "tour_id": "saona", "date": "2026-12-26", "pax": 2, "customer_name": "Ada",
                })], 40, 10, 0, "tool_calls")
            raise TimeoutError("follow-up model call failed")

    tools = ToolBox()
    tracer = Tracer(use_sentry=False)
    guard = WalletGuard(BudgetPolicy(), mode="enforce", tracer=tracer)
    agent = ExcursionAgent(provider=BookThenFail(), tracer=tracer, tools=tools, guard=guard)

    with pytest.raises(TimeoutError):
        agent.handle("c", "Book Saona for Ada", "wamid.book")
    assert len(tools.bookings) == 1
    assert "wamid.book" in guard.state("c").seen_deliveries

    retry = agent.handle("c", "Book Saona for Ada", "wamid.book")
    assert retry.skipped and DUPLICATE_DELIVERY in retry.reasons
    assert len(tools.bookings) == 1


def test_failed_delivery_id_can_be_retried_without_breaking_dedupe():
    g = _guard()
    assert not g.begin_turn("c", "wamid.retry").breached
    d = g.before_model_call("c", "claude-haiku-5-5", 10, max_output_tokens=10)
    g.release_call("c", d.call_id)  # the model call failed before it was billed
    g.end_turn("c", ok=False)

    retry = g.begin_turn("c", "wamid.retry")
    assert not retry.should_stop and not retry.breached
    g.after_model_call("c", "claude-haiku-5-5", 10, 5)
    g.end_turn("c")  # this attempt succeeded

    dup = g.begin_turn("c", "wamid.retry")
    assert dup.should_stop and dup.action == "skip" and DUPLICATE_DELIVERY in dup.reasons

    # A different id is a new turn, and an in-flight id is still a duplicate.
    assert not g.begin_turn("c", "wamid.other").breached
    inflight = g.begin_turn("c", "wamid.other")
    assert inflight.should_stop and DUPLICATE_DELIVERY in inflight.reasons


def test_default_deepseek_pricing_respects_peak_hours():
    monday_peak = datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc)     # 07:00 UTC Monday
    monday_off = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)     # 15:00 UTC Monday
    monday_early = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)    # 02:00 UTC Monday
    saturday_peak_clock = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
    boundary_end = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)   # 10:00 is off-peak

    assert is_deepseek_peak(monday_peak) and is_deepseek_peak(monday_early)
    assert not is_deepseek_peak(monday_off) and not is_deepseek_peak(saturday_peak_clock)
    assert not is_deepseek_peak(boundary_end)

    off = price_for("deepseek-chat", now=monday_off)
    peak = price_for("deepseek-chat", now=monday_peak)
    flash_peak = price_for("deepseek-flash", now=monday_early)
    weekend = price_for("deepseek-chat", now=saturday_peak_clock)

    assert (off.input_per_m, off.output_per_m, off.cached_input_per_m) == (0.15, 0.60, 0.003)
    assert (peak.input_per_m, peak.output_per_m, peak.cached_input_per_m) == (0.30, 1.20, 0.006)
    assert flash_peak.input_per_m == 0.30
    assert weekend.input_per_m == 0.15
    assert abs(peak.cost(1_000_000, 0) - 0.30) < 1e-12
    assert abs(off.cost(1_000_000, 0) - 0.15) < 1e-12

    # An override is billed as given, even during peak hours.
    custom = Price(1.0, 2.0, 0.5, "custom")
    assert price_for("deepseek-chat", {"deepseek-chat": custom}, now=monday_peak) is custom


def test_budget_policy_prices_extend_the_default_table():
    custom = Price(9.0, 8.0, 0.7, "custom-model")
    policy = BudgetPolicy(prices={"custom-model": custom})

    assert price_for("custom-model", policy.prices) is custom
    # Unlisted defaults stay available instead of falling through to the unknown-model rate.
    haiku = price_for("claude-haiku-5-5", policy.prices)
    assert haiku is DEFAULT_PRICES["claude-haiku-5-5"]
    assert haiku.input_per_m == 0.10
    dated = price_for("claude-haiku-4-5-20251001", policy.prices)
    assert dated is DEFAULT_PRICES["claude-haiku-4-5"]

    override = Price(0.01, 0.02, 0.003, "override-haiku")
    merged = BudgetPolicy(prices={"claude-haiku-5-5": override, "custom-model": custom})
    assert price_for("claude-haiku-5-5", merged.prices) is override
    assert price_for("custom-model", merged.prices) is custom
    assert price_for("gpt-5-mini", merged.prices) is DEFAULT_PRICES["gpt-5-mini"]

    # WalletGuard uses the merged table when reserving spend.
    g = WalletGuard(policy, mode="enforce", tracer=Tracer(use_sentry=False))
    g.begin_turn("c")
    d = g.before_model_call("c", "claude-haiku-5-5", estimated_input_tokens=50_000, max_output_tokens=0)
    assert not d.should_stop
    reserved = g.state("c").in_flight[d.call_id]
    assert abs(reserved - 0.005) < 1e-12  # 50k * $0.10/M, the default Haiku rate


def test_tool_loop_message_does_not_claim_the_answer_was_the_same():
    g = _guard()
    g.begin_turn("c")
    answers = ('{"status": "pending"}', '{"status": "busy"}', '{"status": "try later"}')
    for answer in answers:
        g.before_tool_call("c", "check_availability", {"tour_id": "saona", "pax": 4})
        # The detector keys on tool name + arguments; the tool result is free to change.
        g.after_tool_call("c", "check_availability", {"tour_id": "saona", "pax": 4}, ok=True)
        assert answer  # results differed; the loop still fires on the repeated call
    d = g.before_model_call("c", "claude-haiku-5-5")
    assert d.should_stop and TOOL_LOOP in d.reasons
    message = (d.message or "").lower()
    assert "same tool call" in message
    assert "same arguments" in message
    assert "same answer" not in message
    assert "same answer" not in stop_text((TOOL_LOOP,)).lower()
