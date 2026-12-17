"""WalletGuard: a cost circuit breaker that sits in the agent loop.

The agent calls four hooks; WalletGuard keeps per-conversation state, runs the
detectors and answers with a GuardDecision:

    decision = guard.begin_turn(cid, delivery_id=msg_id)    # duplicate webhooks
    while True:
        decision = guard.before_model_call(cid, model, estimated_input_tokens)
        if decision.should_stop: break                       # the only cut point
        ... call the model ...
        guard.after_model_call(cid, model, input_tokens, output_tokens, ...)
        for each tool call the model asked for:
            guard.before_tool_call(cid, name, args)          # never cuts here
            ... run the tool ...
            guard.after_tool_call(cid, name, args, ok=...)
    guard.end_turn(cid)                                      # walletguard.* on invoke_agent

Detectors fire on events and queue a breach; it is enforced at the next
before_model_call, so a tool never gets cut off half way and every tool_use
the model issued still receives its tool_result.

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
from .tracing import SpanHandle, Tracer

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
    duplicates_skipped: int = 0
    # per turn
    turn_tokens: int = 0
    turn_model_calls: int = 0
    turn_tool_calls: int = 0
    turn_sigs: list[str] = field(default_factory=list)
    turn_stopped: bool = False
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
                    self.conversations.popitem(last=False)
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
                # observe: record, then process it like a new turn anyway
                st.start_turn()
                return decision
            st.seen_deliveries.add(delivery_id)
        st.start_turn()
        if st.conversation_stop and self.mode == "enforce":
            return self._decide(st, {st.conversation_stop: {"carried_over": True}}, point="begin_turn",
                                alert=False)
        return GuardDecision.allow()

    @_fail_open
    def before_model_call(self, conversation_id: str, model: str,
                          estimated_input_tokens: int = 0) -> GuardDecision:
        st = self.state(conversation_id)
        pol = self.policy
        breaches = dict(st.pending)
        st.pending = {k: v for k, v in st.pending.items() if k in P.CONVERSATION_LEVEL}
        if st.turn_model_calls >= pol.max_model_calls_per_turn:
            breaches[P.MODEL_CALLS_PER_TURN] = {"model_calls": st.turn_model_calls,
                                                "limit": pol.max_model_calls_per_turn}
        if estimated_input_tokens:
            price = price_for(model, pol.prices)
            projected = st.cost_usd + price.cost(estimated_input_tokens, 0)
            if projected > pol.max_usd_per_conversation:
                breaches[P.PROJECTED_OVERSPEND] = {"projected_usd": round(projected, 6),
                                                   "limit_usd": pol.max_usd_per_conversation}
        decision = self._decide(st, breaches, point="before_model_call")
        return decision

    @_fail_open
    def after_model_call(self, conversation_id: str, model: str, input_tokens: int,
                         output_tokens: int, cached_input_tokens: int = 0,
                         finish_reason: str | None = None, cache_write_tokens: int = 0,
                         span: SpanHandle | None = None) -> None:
        st = self.state(conversation_id)
        pol = self.policy
        price = price_for(model, pol.prices)
        target = span or self.tracer.current()
        if self.write_sentry_cost and target is not None and target.op == "gen_ai.chat":
            target.record_usage(model, input_tokens, output_tokens, cached_input_tokens,
                                cache_write_tokens, prices=pol.prices)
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
            st.pending[P.TOOL_LOOP] = {"tool": name, "arguments": arguments or {}, "repeats": repeats}
        osc = self._oscillation(st.turn_sigs)
        if osc:
            st.pending[P.OSCILLATION] = osc
        if st.turn_tool_calls > pol.max_tool_calls_per_turn:
            st.pending[P.TOOL_CALLS_PER_TURN] = {"tool_calls": st.turn_tool_calls,
                                                 "limit": pol.max_tool_calls_per_turn}
        # Never cut here: the model already asked for this call.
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
    def end_turn(self, conversation_id: str) -> dict[str, Any] | None:
        st = self.state(conversation_id)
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
        return GuardDecision(action=action, reasons=reasons, detail=breaches, enforced=enforce,
                             message=self.policy.stop_message if enforce else None)
