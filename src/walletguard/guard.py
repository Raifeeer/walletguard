"""WalletGuard: a cost circuit breaker that sits in the agent loop.

The agent calls four hooks; WalletGuard keeps per-conversation state, runs the
detectors and answers with a GuardDecision:

    decision = guard.begin_turn(cid, delivery_id=msg_id)    # duplicate webhooks
    while True:
        decision = guard.before_model_call(cid, model, estimated_input_tokens,
                                           max_output_tokens=max_tokens)
        if decision.should_stop: break                       # the cut point for spend
        try: ... call the model ...
        except: guard.release_call(cid, decision.call_id); raise
        guard.after_model_call(cid, model, input_tokens, output_tokens, ...,
                               call_id=decision.call_id)
        for each tool call the model asked for:
            d = guard.before_tool_call(cid, name, args)      # skip past the tool limit
            ... run the tool, or return a synthetic tool_result if d.should_stop ...
            guard.after_tool_call(cid, name, args, ok=...)
    guard.end_turn(cid)                                      # walletguard.* on invoke_agent

Detectors fire on events and queue a breach; it is enforced at the next
before_model_call, so a tool never gets cut off half way and every tool_use
the model issued still receives its tool_result.

Stops latch. In enforce mode, once a conversation is stopped (any reason except a
skipped duplicate delivery), every later begin_turn, before_model_call and
before_tool_call answers stop until you call reset(conversation_id). A breaker that
lets the next call through is not a breaker.

Spend is reserved, not just counted. before_model_call adds the worst-case cost of
the call (estimated input + max_output_tokens at list price) to an in-flight total
and checks spent + in flight + this call against max_usd_per_conversation, all under
the lock. after_model_call swaps the reservation for the real cost; release_call
drops it if the call failed. So 50 concurrent calls in one conversation cannot all
pass the check before any of them is billed. The cap is as good as the estimate:
pass the max_tokens you send to the provider.

Every hook is fail-open: if WalletGuard itself raises, the agent is allowed to
continue and the internal error is reported to Sentry.

Thread safety: one WalletGuard can serve many conversations at once (threads or
asyncio tasks). Every hook runs under one lock, and state is kept per
conversation. To keep a long-running process from growing forever, only the
most recent max_conversations conversations are kept (oldest dropped first).

Cost in Sentry: when after_model_call runs inside a gen_ai.chat span (or gets
one through span=), it writes gen_ai.cost.* with the exact cost from the price
table, so Sentry shows the real bill instead of its own estimate.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from . import policy as P
from .decision import GuardDecision
from .policy import BudgetPolicy
from .pricing import price_for
from .tracing import SpanHandle, Tracer, args_fingerprint

Mode = Literal["observe", "enforce"]


def tool_signature(name: str, arguments: dict[str, Any] | None) -> str:
    return name + ":" + json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, default=str)


@dataclass
class ConversationState:
    conversation_id: str
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cost_usd: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    prompt_series: list[int] = field(default_factory=list)
    consecutive_failures: Counter = field(default_factory=Counter)
    truncations: int = 0
    seen_deliveries: set[str] = field(default_factory=set)
    turn_delivery_id: str | None = None
    turn_side_effect: bool = False
    duplicates_skipped: int = 0
    # per turn
    turn_tokens: int = 0
    turn_model_calls: int = 0
    turn_tool_calls: int = 0
    turn_sigs: list[str] = field(default_factory=list)
    turn_stopped: bool = False
    # latch and reservations
    latched: tuple[str, ...] = ()
    in_flight: OrderedDict = field(default_factory=OrderedDict)   # call_id -> reserved USD
    next_call: int = 0
    # breaches
    pending: dict[str, dict[str, Any]] = field(default_factory=dict)
    conversation_stop: str | None = None
    trips: list[dict[str, Any]] = field(default_factory=list)
    alerted: set[tuple[int, str]] = field(default_factory=set)
    stops_enforced: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def start_turn(self) -> None:
        self.turns += 1
        self.turn_tokens = self.turn_model_calls = self.turn_tool_calls = 0
        self.turn_sigs = []
        self.turn_stopped = False
        self.turn_side_effect = False
        self.pending = {k: v for k, v in self.pending.items() if k in P.CARRY_OVER}


def _fail_open(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(self: "WalletGuard", *args: Any, **kwargs: Any) -> Any:
        try:
            with self._lock:
                return method(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - the guard must never take the agent down
            with self._lock:
                self.internal_errors += 1
            try:
                self.tracer.capture_internal(exc)
            except Exception:  # noqa: BLE001
                pass
            if method.__name__.startswith(("before", "begin")):
                return GuardDecision.allow(fail_open=True)
            return None
    return wrapper


class WalletGuard:
    def __init__(self, policy: BudgetPolicy | None = None, *, mode: Mode = "enforce",
                 tracer: Tracer | None = None, write_sentry_cost: bool = True,
                 max_conversations: int = 10_000) -> None:
        if mode not in ("observe", "enforce"):
            raise ValueError("mode must be 'observe' or 'enforce'")
        self.policy = policy or BudgetPolicy()
        self.mode: Mode = mode
        self.tracer = tracer or Tracer()
        self.write_sentry_cost = write_sentry_cost
        self.max_conversations = max_conversations
        self.conversations: OrderedDict[str, ConversationState] = OrderedDict()
        self.internal_errors = 0
        # Re-entrant: hooks call summary()/state() while holding it.
        self._lock = threading.RLock()

    # -- state -----------------------------------------------------------------
    def state(self, conversation_id: str) -> ConversationState:
        with self._lock:
            st = self.conversations.get(conversation_id)
            if st is None:
                st = self.conversations[conversation_id] = ConversationState(conversation_id)
                while self.max_conversations and len(self.conversations) > self.max_conversations:
                    # Drop the oldest conversation that is not stopped, so eviction cannot
                    # quietly un-stop a conversation the breaker tripped.
                    victim = next((k for k, v in self.conversations.items()
                                   if not v.latched and k != conversation_id), None)
                    if victim is None:
                        self.conversations.popitem(last=False)
                    else:
                        del self.conversations[victim]
            else:
                self.conversations.move_to_end(conversation_id)
            return st

    # -- hooks -----------------------------------------------------------------
    @_fail_open
    def begin_turn(self, conversation_id: str, delivery_id: str | None = None) -> GuardDecision:
        st = self.state(conversation_id)
        if delivery_id is not None and self.policy.dedupe_deliveries:
            if delivery_id in st.seen_deliveries:
                st.duplicates_skipped += 1
                decision = self._decide(st, {P.DUPLICATE_DELIVERY: {"delivery_id": delivery_id}},
                                        action="skip", point="begin_turn")
                if decision.should_stop:
                    return decision
                # observe: record, then process it like a new turn anyway.
                # The id is already in seen_deliveries from the first attempt; do not
                # claim it again, or a failed observe replay would un-see a finished turn.
                st.start_turn()
                return decision
            st.seen_deliveries.add(delivery_id)
            st.turn_delivery_id = delivery_id
        else:
            st.turn_delivery_id = None
        st.start_turn()
        if st.latched and self.mode == "enforce":
            return self._decide(st, {r: {"latched": True} for r in st.latched}, point="begin_turn",
                                alert=False)
        return GuardDecision.allow()

    @_fail_open
    def reset(self, conversation_id: str, *, clear_spend: bool = False) -> None:
        """Re-arm a stopped conversation (for example after a person took over).

        Spend and token counters are kept unless clear_spend=True, so a conversation stopped
        for its USD budget trips again on the next call unless you clear them.
        """
        st = self.state(conversation_id)
        st.latched = ()
        st.conversation_stop = None
        st.turn_stopped = False
        st.pending = {}
        if clear_spend:
            st.cost_usd = 0.0
            st.input_tokens = st.output_tokens = st.cached_input_tokens = 0
            st.turn_tokens = st.turn_model_calls = st.turn_tool_calls = 0
            st.prompt_series = []
            st.truncations = 0
            st.consecutive_failures = Counter()
            st.turn_sigs = []

    @_fail_open
    def before_model_call(self, conversation_id: str, model: str,
                          estimated_input_tokens: int = 0, *,
                          max_output_tokens: int | None = None) -> GuardDecision:
        st = self.state(conversation_id)
        pol = self.policy
        breaches = dict(st.pending)
        st.pending = {k: v for k, v in st.pending.items() if k in P.CONVERSATION_LEVEL}
        calls = st.turn_model_calls + len(st.in_flight)
        if calls >= pol.max_model_calls_per_turn:
            breaches[P.MODEL_CALLS_PER_TURN] = {"model_calls": calls,
                                                "limit": pol.max_model_calls_per_turn}
        # Reserve the worst case of this call before it runs (see module docstring).
        out_cap = pol.max_output_tokens_per_call if max_output_tokens is None else max_output_tokens
        price = price_for(model, pol.prices)
        reserve = price.cost(max(int(estimated_input_tokens or 0), 0), max(int(out_cap or 0), 0))
        in_flight = sum(st.in_flight.values())
        projected = st.cost_usd + in_flight + reserve
        if projected > pol.max_usd_per_conversation:
            breaches[P.PROJECTED_OVERSPEND] = {"projected_usd": round(projected, 6),
                                               "spent_usd": round(st.cost_usd, 6),
                                               "in_flight_usd": round(in_flight, 6),
                                               "limit_usd": pol.max_usd_per_conversation}
        if st.latched and self.mode == "enforce":
            for r in st.latched:
                breaches.setdefault(r, {"latched": True})
        decision = self._decide(st, breaches, point="before_model_call")
        if decision.should_stop:
            return decision
        st.next_call += 1
        call_id = f"c{st.next_call}"
        st.in_flight[call_id] = reserve
        return dataclasses.replace(decision, call_id=call_id)

    @_fail_open
    def release_call(self, conversation_id: str, call_id: str | None = None) -> None:
        """Drop the reservation of a model call that failed before it was billed."""
        st = self.state(conversation_id)
        self._pop_reservation(st, call_id)

    @staticmethod
    def _pop_reservation(st: ConversationState, call_id: str | None) -> None:
        if call_id is not None:
            st.in_flight.pop(call_id, None)
        elif st.in_flight:
            st.in_flight.popitem(last=False)

    @_fail_open
    def after_model_call(self, conversation_id: str, model: str, input_tokens: int,
                         output_tokens: int, cached_input_tokens: int = 0,
                         finish_reason: str | None = None, cache_write_tokens: int = 0,
                         span: SpanHandle | None = None, call_id: str | None = None) -> None:
        st = self.state(conversation_id)
        pol = self.policy
        price = price_for(model, pol.prices)
        input_tokens = max(int(input_tokens or 0), 0)
        output_tokens = max(int(output_tokens or 0), 0)
        cached_input_tokens = min(max(int(cached_input_tokens or 0), 0), input_tokens)
        cache_write_tokens = max(int(cache_write_tokens or 0), 0)
        self._pop_reservation(st, call_id)
        self._account(st, price, model, input_tokens, output_tokens, cached_input_tokens,
                      finish_reason, cache_write_tokens)
        # Tracing after accounting: a failing span write must not lose the spend.
        target = span or self.tracer.current()
        if self.write_sentry_cost and target is not None and target.op == "gen_ai.chat":
            try:
                target.record_usage(model, input_tokens, output_tokens, cached_input_tokens,
                                    cache_write_tokens, prices=pol.prices)
            except Exception as exc:  # noqa: BLE001
                self.internal_errors += 1
                self.tracer.capture_internal(exc)

    def _account(self, st: ConversationState, price: Any, model: str, input_tokens: int,
                 output_tokens: int, cached_input_tokens: int, finish_reason: str | None,
                 cache_write_tokens: int) -> None:
        pol = self.policy
        st.model_calls += 1
        st.turn_model_calls += 1
        st.input_tokens += input_tokens
        st.output_tokens += output_tokens
        st.cached_input_tokens += cached_input_tokens
        st.turn_tokens += input_tokens + output_tokens
        st.cost_usd += price.cost(input_tokens, output_tokens, cached_input_tokens, cache_write_tokens)
        st.prompt_series.append(input_tokens)

        if st.cost_usd > pol.max_usd_per_conversation:
            st.pending[P.USD_BUDGET] = {"cost_usd": round(st.cost_usd, 6),
                                        "limit_usd": pol.max_usd_per_conversation}
        if st.total_tokens > pol.max_tokens_per_conversation:
            st.pending[P.CONVERSATION_TOKENS] = {"tokens": st.total_tokens,
                                                 "limit": pol.max_tokens_per_conversation}
        if st.turn_tokens > pol.max_tokens_per_turn:
            st.pending[P.TURN_TOKENS] = {"tokens": st.turn_tokens, "limit": pol.max_tokens_per_turn}

        truncated = (finish_reason in ("max_tokens", "length")
                     or output_tokens >= pol.max_output_tokens_per_call)
        if truncated:
            st.truncations += 1
            if st.truncations >= pol.runaway_truncations or output_tokens >= 2 * pol.max_output_tokens_per_call:
                st.pending[P.RUNAWAY_OUTPUT] = {"truncated_calls": st.truncations,
                                                "last_output_tokens": output_tokens,
                                                "finish_reason": finish_reason}

        series = st.prompt_series
        w = pol.context_growth_window
        if len(series) >= w:
            window = series[-w:]
            growing = all(b > a for a, b in zip(window, window[1:]))
            if (growing and series[-1] >= pol.context_growth_min_tokens
                    and series[-1] >= pol.context_growth_factor * max(series[0], 1)):
                st.pending[P.CONTEXT_GROWTH] = {"first_prompt_tokens": series[0],
                                                "last_prompt_tokens": series[-1],
                                                "growth": round(series[-1] / max(series[0], 1), 2),
                                                "cumulative_input_tokens": st.input_tokens}

    @_fail_open
    def before_tool_call(self, conversation_id: str, name: str,
                         arguments: dict[str, Any] | None) -> GuardDecision:
        st = self.state(conversation_id)
        pol = self.policy
        sig = tool_signature(name, arguments)
        st.tool_calls += 1
        st.turn_tool_calls += 1
        st.turn_sigs.append(sig)

        repeats = st.turn_sigs.count(sig)
        if repeats >= pol.repeat_threshold:
            # Arguments are content: keep them only when the tracer records content.
            args = ({"arguments": arguments or {}} if self.tracer.record_content
                    else {"args_fingerprint": args_fingerprint(arguments)})
            st.pending[P.TOOL_LOOP] = {"tool": name, **args, "repeats": repeats}
        osc = self._oscillation(st.turn_sigs)
        if osc:
            st.pending[P.OSCILLATION] = osc
        over = st.turn_tool_calls > pol.max_tool_calls_per_turn
        if over:
            st.pending[P.TOOL_CALLS_PER_TURN] = {"tool_calls": st.turn_tool_calls,
                                                 "limit": pol.max_tool_calls_per_turn}
        # A running tool is never interrupted. Past the per-turn tool limit, or once the
        # conversation is stopped, enforce mode answers skip: the agent returns a synthetic
        # tool_result instead of running the tool (the model still gets an answer per tool_use).
        if self.mode == "enforce" and (over or st.latched):
            breaches = {r: {"latched": True} for r in st.latched}
            if over:
                breaches[P.TOOL_CALLS_PER_TURN] = st.pending[P.TOOL_CALLS_PER_TURN]
            d = self._decide(st, breaches, point="before_tool_call", action="skip")
            return dataclasses.replace(d, message="Skipped by WalletGuard: tool call limit for this request.")
        # The tool is about to run. A side-effecting tool may commit even if it later
        # times out or returns ok=False, so a failed turn must not retry this delivery.
        if name in self.policy.side_effect_tools:
            st.turn_side_effect = True
        return GuardDecision.allow()

    @_fail_open
    def after_tool_call(self, conversation_id: str, name: str, arguments: dict[str, Any] | None,
                        *, ok: bool, error_type: str | None = None) -> None:
        st = self.state(conversation_id)
        if ok:
            st.consecutive_failures[name] = 0
            return
        st.tool_errors += 1
        st.consecutive_failures[name] += 1
        n = st.consecutive_failures[name]
        if n >= self.policy.retry_threshold:
            st.pending[P.RETRY_STORM] = {"tool": name, "consecutive_failures": n,
                                         "error_type": error_type}

    @_fail_open
    def end_turn(self, conversation_id: str, *, ok: bool = True) -> dict[str, Any] | None:
        """Close the turn and write walletguard.* on the current span.

        A delivery_id is remembered from begin_turn so a second copy of the same webhook
        is skipped. If the turn failed (`ok=False`) before any side-effecting tool was
        attempted, that id is forgotten so the webhook can be retried. Once a tool in
        BudgetPolicy.side_effect_tools is allowed to run, the id stays even if the tool
        times out or errors, because the external side effect may already have committed.
        A succeeded turn keeps the id, including when the breaker stopped it.
        """
        st = self.state(conversation_id)
        if not ok and st.turn_delivery_id is not None and not st.turn_side_effect:
            st.seen_deliveries.discard(st.turn_delivery_id)
        st.turn_delivery_id = None
        st.turn_side_effect = False
        attrs = self.summary(conversation_id)
        current = self.tracer.current()
        if current is not None:
            current.set_attributes(attrs)
        return attrs

    # -- reporting ---------------------------------------------------------------
    def summary(self, conversation_id: str) -> dict[str, Any]:
        with self._lock:
            return self._summary(conversation_id)

    def _summary(self, conversation_id: str) -> dict[str, Any]:
        st = self.state(conversation_id)
        reasons = sorted({t["reason"] for t in st.trips})
        if st.stops_enforced or st.conversation_stop and self.mode == "enforce":
            state = "tripped"
        elif reasons:
            state = "warn"
        else:
            state = "ok"
        sigs = Counter(st.turn_sigs)
        return {
            "walletguard.mode": self.mode,
            "walletguard.state": state,
            "walletguard.trip_reason": ",".join(reasons) if reasons else None,
            "walletguard.cost_usd": round(st.cost_usd, 6),
            "walletguard.tokens_total": st.total_tokens,
            "walletguard.input_tokens": st.input_tokens,
            "walletguard.output_tokens": st.output_tokens,
            "walletguard.model_calls": st.model_calls,
            "walletguard.tool_calls": st.tool_calls,
            "walletguard.tool_errors": st.tool_errors,
            "walletguard.repeated_tool_calls": sum(v - 1 for v in sigs.values() if v > 1),
            "walletguard.turn": st.turns,
            "walletguard.turn_tokens": st.turn_tokens,
            "walletguard.turn_model_calls": st.turn_model_calls,
            "walletguard.context_growth": round(st.prompt_series[-1] / max(st.prompt_series[0], 1), 2)
            if st.prompt_series else 1.0,
            "walletguard.duplicates_skipped": st.duplicates_skipped,
            "walletguard.stops_enforced": st.stops_enforced,
            "walletguard.internal_errors": self.internal_errors,
        }

    # -- internals ---------------------------------------------------------------
    def _oscillation(self, sigs: list[str]) -> dict[str, Any] | None:
        cycles = self.policy.oscillation_cycles
        for period in (2, 3):
            n = period * cycles
            if len(sigs) < n:
                continue
            tail = sigs[-n:]
            unit = tail[:period]
            if len(set(unit)) == period and all(tail[i] == unit[i % period] for i in range(n)):
                return {"period": period, "cycle": [s.split(":", 1)[0] for s in unit], "cycles": cycles}
        return None

    def _decide(self, st: ConversationState, breaches: dict[str, dict[str, Any]], *,
                point: str, action: str = "stop", alert: bool = True) -> GuardDecision:
        enforce = self.mode == "enforce"
        with self.tracer.span("walletguard.check", {
            "sentry.op": "walletguard.check",
            "walletguard.check.point": point,
            "walletguard.mode": self.mode,
            "walletguard.cost_usd": round(st.cost_usd, 6),
            "walletguard.tokens_total": st.total_tokens,
            "walletguard.decision": action if breaches else "allow",
            "walletguard.reasons": ",".join(sorted(breaches)) or None,
        }):
            pass
        if not breaches:
            return GuardDecision.allow()
        reasons = tuple(sorted(breaches))
        for reason in reasons:
            if breaches[reason].get("latched"):
                continue  # already recorded when it tripped
            st.trips.append({"reason": reason, "turn": st.turns, "point": point,
                             "enforced": enforce, "detail": breaches[reason]})
            if enforce and reason in P.CONVERSATION_LEVEL:
                st.conversation_stop = reason
            key = (st.turns, reason)
            if alert and key not in st.alerted:
                st.alerted.add(key)
                with self.tracer.span("walletguard.trip", {
                    "sentry.op": "walletguard.trip",
                    "walletguard.trip_reason": reason,
                    "walletguard.mode": self.mode,
                    "walletguard.enforced": enforce,
                    "walletguard.detail": breaches[reason],
                    "gen_ai.conversation.id": st.conversation_id,
                }):
                    pass
                self.tracer.alert(reason, conversation_id=st.conversation_id, mode=self.mode,
                                  detail=breaches[reason])
        if enforce:
            st.turn_stopped = True
            st.stops_enforced += 1
            if action == "stop":
                st.latched = tuple(sorted(set(st.latched) | set(reasons)))
        message = None
        if enforce:
            message = self.policy.stop_message or P.stop_text(reasons)
        return GuardDecision(action=action, reasons=reasons, detail=breaches, enforced=enforce,
                             message=message)
