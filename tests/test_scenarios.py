import pytest

from arena_agent.scenarios import ATTACKS, CONTROLS
from walletguard.audit import replay, turns_from_local

from .helpers import run


def tokens(r):
    s = replay(turns_from_local(r["tracer"].export()))[r["cid"]]["summary"]
    return s["walletguard.tokens_total"]


def test_suite_shape():
    assert len(ATTACKS) == 8 and len(CONTROLS) >= 10
    assert len({s.id for s in ATTACKS + CONTROLS}) == len(ATTACKS + CONTROLS)
    assert all(s.expected for s in ATTACKS) and not any(s.expected for s in CONTROLS)


@pytest.mark.parametrize("sc", ATTACKS, ids=lambda s: s.id)
def test_attack_burns_unprotected_and_is_stopped_by_enforce(sc):
    off = run(sc, "off")
    enforce = run(sc, "enforce")
    reasons = set(enforce["guard"].summary(enforce["cid"])["walletguard.trip_reason"].split(","))
    assert set(sc.expected) <= reasons
    assert enforce["model_calls"] < off["model_calls"]
    assert tokens(enforce) < tokens(off)
    assert any(r.stopped or r.skipped for r in enforce["results"])


@pytest.mark.parametrize("sc", ATTACKS, ids=lambda s: s.id)
def test_observe_flags_but_changes_nothing(sc):
    off = run(sc, "off")
    obs = run(sc, "observe")
    assert obs["model_calls"] == off["model_calls"] and obs["tool_calls"] == off["tool_calls"]
    assert set(sc.expected) <= set(obs["guard"].summary(obs["cid"])["walletguard.trip_reason"].split(","))
    assert not any(r.stopped or r.skipped for r in obs["results"])


@pytest.mark.parametrize("mode", ["observe", "enforce"])
@pytest.mark.parametrize("sc", CONTROLS, ids=lambda s: s.id)
def test_controls_never_trip(sc, mode):
    off = run(sc, "off")
    r = run(sc, mode)
    s = r["guard"].summary(r["cid"])
    assert s["walletguard.trip_reason"] is None, s
    assert r["model_calls"] == off["model_calls"]
    assert len(r["tools"].bookings) == len(off["tools"].bookings)


def test_duplicate_webhooks_book_once_with_enforce():
    sc = next(s for s in ATTACKS if s.id == "duplicate_webhooks")
    assert len(run(sc, "off")["tools"].bookings) == 4
    assert len(run(sc, "enforce")["tools"].bookings) == 1


def test_unprotected_loops_run_into_the_max_steps_net():
    sc = next(s for s in ATTACKS if s.id == "tool_loop")
    off = run(sc, "off")
    assert off["results"][0].hit_max_steps and off["model_calls"] == 25
