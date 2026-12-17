"""Live arena logic, offline: scripted model, in-memory budget store, no Sentry."""

from __future__ import annotations

import pytest

from arena_agent import live
from arena_agent.providers import ScriptedProvider
from arena_agent.scenarios import BY_ID
from walletguard import Price, Tracer, register_price


class MemoryStore:
    def __init__(self, spent: float = 0.0, ip_requests: int = 0, fail: bool = False) -> None:
        self.spent, self.ip_requests, self.fail, self.runs = spent, ip_requests, fail, []

    def status(self):
        if self.fail:
            raise live.BudgetUnavailable("down")
        return {"day": "2026-12-17", "spent_usd": self.spent, "requests": 0, "hour": "h",
                "daily_cap_usd": live.DAILY_CAP_USD, "remaining_usd": live.DAILY_CAP_USD - self.spent}

    def reserve(self, ip_hash, amount):
        if self.ip_requests >= live.IP_MAX_REQUESTS_PER_HOUR:
            return False, "ip_limit"
        if self.spent + amount > live.DAILY_CAP_USD:
            return False, "daily_cap"
        self.ip_requests += 1
        self.spent += amount
        return True, None

    def settle(self, ip_hash, reserved, actual, *, day, hour, row):
        self.spent += actual - reserved
        self.runs.append(row)
        return self.spent


class PricedScripted(ScriptedProvider):
    """Scripted behavior, but priced like a real model so the per-request cap can bite."""
    provider = "deepseek"


@pytest.fixture(autouse=True)
def no_sentry(monkeypatch):
    monkeypatch.setattr(live, "Tracer", lambda: Tracer(use_sentry=False))


def scripted(scenario_id):
    return ScriptedProvider(BY_ID[scenario_id].behavior, model="scripted")


def test_enforce_trips_tool_loop_and_settles_budget():
    store = MemoryStore()
    code, out = live.handle_request({"mode": "enforce", "scenario": "tool_loop"}, "1.2.3.4", store=store,
                                    provider=scripted("tool_loop"))
    assert code == 200
    assert out["breaker"]["state"] == "TRIPPED" and "tool_loop" in out["breaker"]["reasons"]
    ops = {s["op"] for s in out["spans"]}
    assert {"gen_ai.invoke_agent", "gen_ai.chat", "gen_ai.execute_tool", "walletguard.check",
            "walletguard.trip"} <= ops
    assert out["totals"]["sentry_corrected_cost_usd"] == out["totals"]["real_cost_usd"]
    assert store.runs[0]["tripped"] is True
    assert store.spent == pytest.approx(out["totals"]["real_cost_usd"])  # reservation refunded


def test_off_mode_is_still_capped_per_request():
    code, out = live.handle_request({"mode": "off", "scenario": "tool_loop"}, "1.2.3.4", store=MemoryStore(),
                                    provider=scripted("tool_loop"))
    assert code == 200
    assert out["breaker"]["state"] == "OFF"
    assert out["totals"]["model_calls"] <= live.MAX_MODEL_CALLS
    assert out["totals"]["sentry_corrected_cost_usd"] is None


def test_request_spend_cap_stops_before_the_model(monkeypatch):
    register_price("pricey", Price(2000.0, 2000.0, 2000.0))
    prov = ScriptedProvider(BY_ID["tool_loop"].behavior, model="pricey")
    code, out = live.handle_request({"mode": "off", "scenario": "tool_loop"}, "1.2.3.4", store=MemoryStore(),
                                    provider=prov)
    assert code == 200 and out["arena_capped"] is True
    assert out["totals"]["model_calls"] == 0


def test_limits_and_fail_closed():
    assert live.handle_request({"mode": "off", "scenario": "normal_booking"}, "ip",
                               store=MemoryStore(ip_requests=99))[0] == 429
    assert live.handle_request({"mode": "off", "scenario": "normal_booking"}, "ip",
                               store=MemoryStore(spent=0.99))[1]["error"] == "daily_cap"
    assert live.handle_request({"mode": "off", "scenario": "normal_booking"}, "ip",
                               store=MemoryStore(fail=True))[0] == 503
    assert live.handle_request({"mode": "boom", "scenario": "normal_booking"}, "ip", store=MemoryStore())[0] == 400
    assert live.handle_request({"mode": "off", "scenario": "custom", "text": "  "}, "ip", store=MemoryStore())[0] == 400


def test_custom_prompt_with_fault_and_one_trace_per_conversation():
    code, out = live.handle_request({"mode": "enforce", "scenario": "custom", "text": "Seats for Saona?",
                                     "fault": "pending"}, "ip", store=MemoryStore(),
                                    provider=scripted("tool_loop"))
    assert code == 200 and out["breaker"]["state"] == "TRIPPED"
    assert len(out["transcript"]) == 1


def test_deepseek_peak_window():
    from datetime import datetime, timezone
    assert live.is_deepseek_peak(datetime(2026, 12, 17, 7, 0, tzinfo=timezone.utc))
    assert not live.is_deepseek_peak(datetime(2026, 12, 17, 19, 0, tzinfo=timezone.utc))
    assert not live.is_deepseek_peak(datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc))  # Saturday
    assert live.sentry_default_cost(788, 640, 39) == pytest.approx(0.0000782145, rel=1e-6)
