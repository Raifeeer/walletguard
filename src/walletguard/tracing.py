"""Sentry Agent Tracing spans plus a local recorder with the same shape.

* If Sentry is initialised (by this tracer with a DSN, or by the host app with
  `sentry_sdk.init`), every span here is a real Sentry span, created as a child
  of whatever span is current, so WalletGuard spans land inside the app's own
  `gen_ai.invoke_agent` trees in Explore -> Agents.
* Spans are always recorded locally too, so tests, the auditor and
  trace-to-test can read exactly what Sentry received. The local recorder is
  never presented as a Sentry trace.
* The span stack lives in a ContextVar, so concurrent conversations (asyncio
  tasks or threads) sharing one Tracer never mix spans or trace ids. Each
  conversation runs in its own forked Sentry isolation scope.
* Message content is NOT recorded unless you pass record_content=True.

Span conventions follow https://docs.sentry.io/platforms/python/agent-tracing/
(manual instrumentation, read 2026-12-17).
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from .pricing import Price, price_for

try:
    import sentry_sdk
    import sentry_sdk.ai
except ImportError:  # pragma: no cover
    sentry_sdk = None  # type: ignore[assignment]


@dataclass
class LocalSpan:
    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"
    duration_ms: float = 0.0
    span_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    trace_id: str | None = None
    children: list["LocalSpan"] = field(default_factory=list)
    start_ts: float = field(default_factory=time.time)  # wall clock, for waterfalls

    def to_dict(self) -> dict[str, Any]:
        return {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "name": self.name,
            "op": self.attributes.get("sentry.op"),
            "status": self.status,
            "duration_ms": round(self.duration_ms, 3),
            "start_ts": round(self.start_ts, 6),
            "attributes": dict(self.attributes),
            "children": [c.to_dict() for c in self.children],
        }


def _clean(value: Any) -> Any:
    """Span attributes must be primitives; anything else goes in as JSON."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


class SpanHandle:
    def __init__(self, local: LocalSpan, sentry_span: Any | None) -> None:
        self.local = local
        self._sentry = sentry_span

    def set_attribute(self, key: str, value: Any) -> None:
        value = _clean(value)
        self.local.attributes[key] = value
        if self._sentry is not None and value is not None:
            self._sentry.set_attribute(key, value)

    def set_attributes(self, attrs: dict[str, Any]) -> None:
        for k, v in attrs.items():
            self.set_attribute(k, v)

    @property
    def op(self) -> Any:
        return self.local.attributes.get("sentry.op")

    def record_usage(self, model: str, input_tokens: int, output_tokens: int,
                     cached_input_tokens: int = 0, cache_write_tokens: int = 0, *,
                     prices: dict[str, Price] | None = None, write_cost: bool = True) -> float:
        """Write provider-reported usage, plus the exact cost in gen_ai.cost.*, on this span.

        Sentry keeps client-sent gen_ai.cost.* values instead of pricing the call itself,
        so the cost shown in Sentry is the provider's published price times real usage.
        Returns the cost in USD.
        """
        self.set_attributes({
            "gen_ai.usage.input_tokens": input_tokens,
            "gen_ai.usage.output_tokens": output_tokens,
            "gen_ai.usage.input_tokens.cached": cached_input_tokens,
            "gen_ai.usage.total_tokens": input_tokens + output_tokens,
        })
        costs = cost_attributes(model, input_tokens, output_tokens, cached_input_tokens,
                                cache_write_tokens, prices=prices)
        if write_cost:
            self.set_attributes(costs)
        return costs["gen_ai.cost.total_tokens"]

    def mark_error(self, exc: BaseException | str) -> None:
        self.local.status = "error"
        self.set_attribute("error.type", exc if isinstance(exc, str) else type(exc).__name__)
        if self._sentry is not None:
            self._sentry.status = "error"


def cost_attributes(model: str, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0,
                    cache_write_tokens: int = 0, *, prices: dict[str, Price] | None = None) -> dict[str, float]:
    """gen_ai.cost.* values in USD for one model call, from the published price table."""
    p = price_for(model, prices)
    input_cost = p.cost(input_tokens, 0, cached_input_tokens, cache_write_tokens)
    # Output is priced at the rate of the call's own prompt size (long-context tiers).
    total = p.cost(input_tokens, output_tokens, cached_input_tokens, cache_write_tokens)
    return {
        "gen_ai.cost.input_tokens": round(input_cost, 9),
        "gen_ai.cost.output_tokens": round(total - input_cost, 9),
        "gen_ai.cost.total_tokens": round(total, 9),
    }


class Tracer:
    def __init__(self, dsn: str | None = None, *, environment: str | None = None,
                 record_content: bool = False, use_sentry: bool = True,
                 max_local_roots: int = 1000, max_tracked_conversations: int = 10_000) -> None:
        self.roots: list[LocalSpan] = []
        self.alerts: list[dict[str, Any]] = []
        self.internal_errors: list[str] = []
        self._lock = threading.Lock()
        # One span stack per asyncio task / thread. Tuples, so a copied context never
        # shares a mutable list with its parent.
        self._stack_var: contextvars.ContextVar[tuple[SpanHandle, ...]] = contextvars.ContextVar(
            f"walletguard_stack_{id(self)}", default=())
        # conversation id -> Sentry propagation context, so every turn of a conversation
        # joins that conversation's trace. Oldest entries are dropped past the cap.
        self._traces: OrderedDict[str, Any] = OrderedDict()
        self.max_local_roots = max_local_roots
        self.max_tracked_conversations = max_tracked_conversations
        self.use_sentry = use_sentry
        dsn = dsn if dsn is not None else os.environ.get("SENTRY_DSN") or None
        if use_sentry and dsn and sentry_sdk is not None and not sentry_sdk.is_initialized():
            sentry_sdk.init(
                dsn=dsn,
                traces_sample_rate=1.0,
                # Off by default: prompts and replies stay out of Sentry unless you opt in.
                data_collection={"gen_ai": {"inputs": record_content, "outputs": record_content}},
                environment=environment or os.environ.get("SENTRY_ENVIRONMENT", "sandbox"),
            )
        self.record_content = record_content

    @property
    def sentry_enabled(self) -> bool:
        return self.use_sentry and sentry_sdk is not None and sentry_sdk.is_initialized()

    # -- spans ---------------------------------------------------------------
    @contextmanager
    def span(self, name: str, attributes: dict[str, Any]) -> Iterator[SpanHandle]:
        attrs = {k: _clean(v) for k, v in attributes.items() if v is not None}
        local = LocalSpan(name=name, attributes=attrs)
        stack = self._stack_var.get()
        with self._lock:
            if stack:
                stack[-1].local.children.append(local)
                local.trace_id = stack[-1].local.trace_id
            else:
                self.roots.append(local)
                if self.max_local_roots and len(self.roots) > self.max_local_roots:
                    del self.roots[: len(self.roots) - self.max_local_roots]
        started = time.perf_counter()
        try:
            if self.sentry_enabled:
                with sentry_sdk.start_span(name=name, attributes=attrs) as s:
                    # Keep Sentry's own ids so local records link to the real trace.
                    local.span_id = getattr(s, "span_id", None) or local.span_id
                    local.trace_id = getattr(s, "trace_id", None)
                    handle = SpanHandle(local, s)
                    token = self._stack_var.set(stack + (handle,))
                    try:
                        yield handle
                    finally:
                        self._stack_var.reset(token)
            else:
                if not stack:
                    local.trace_id = uuid.uuid4().hex  # local-only trace id
                handle = SpanHandle(local, None)
                token = self._stack_var.set(stack + (handle,))
                try:
                    yield handle
                finally:
                    self._stack_var.reset(token)
        finally:
            local.duration_ms = (time.perf_counter() - started) * 1000

    def current(self) -> SpanHandle | None:
        stack = self._stack_var.get()
        return stack[-1] if stack else None

    def set_conversation(self, conversation_id: str) -> None:
        if self.sentry_enabled:
            sentry_sdk.ai.set_conversation_id(conversation_id)

    @contextmanager
    def invoke_agent(self, *, agent_name: str, conversation_id: str, user_text: str,
                     extra: dict[str, Any] | None = None, new_trace: bool = True) -> Iterator[SpanHandle]:
        # sentry-sdk 3.x keeps one propagation context per scope: without a web framework
        # integration, every root span in a script or worker lands in the SAME trace.
        # Each conversation gets its own trace (all its turns share it) in a forked
        # isolation scope, unless the caller is already inside a span.
        if (new_trace and self.sentry_enabled and not self._stack_var.get()
                and sentry_sdk.get_current_span() is None):
            with sentry_sdk.isolation_scope():
                self._use_conversation_trace(conversation_id)
                with self._invoke_agent(agent_name, conversation_id, user_text, extra) as h:
                    yield h
        else:
            with self._invoke_agent(agent_name, conversation_id, user_text, extra) as h:
                yield h

    def _use_conversation_trace(self, conversation_id: str) -> None:
        current, isolation = sentry_sdk.get_current_scope(), sentry_sdk.get_isolation_scope()
        with self._lock:
            saved = self._traces.get(conversation_id)
            if saved is not None:
                self._traces.move_to_end(conversation_id)
        if saved is not None and hasattr(current, "_propagation_context"):
            current._propagation_context = isolation._propagation_context = saved
            return
        sentry_sdk.new_trace()
        pc = getattr(current, "_propagation_context", None)
        if pc is None:
            return
        isolation._propagation_context = pc  # both scopes on the same trace
        with self._lock:
            self._traces[conversation_id] = pc
            while len(self._traces) > self.max_tracked_conversations:
                self._traces.popitem(last=False)

    @contextmanager
    def _invoke_agent(self, agent_name: str, conversation_id: str, user_text: str,
                      extra: dict[str, Any] | None) -> Iterator[SpanHandle]:
        self.set_conversation(conversation_id)
        attrs = {
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": agent_name,
            "gen_ai.conversation.id": conversation_id,
            **(extra or {}),
        }
        if self.record_content:
            attrs["gen_ai.input.messages"] = messages_json([("user", user_text)])
        with self.span(f"invoke_agent {agent_name}", attrs) as h:
            yield h

    @contextmanager
    def chat(self, *, provider: str, model: str, agent_name: str,
             messages: list[dict[str, Any]] | None = None,
             tools: list[dict[str, Any]] | None = None,
             extra: dict[str, Any] | None = None) -> Iterator[SpanHandle]:
        attrs: dict[str, Any] = {
            "sentry.op": "gen_ai.chat",
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": provider,
            "gen_ai.request.model": model,
            "gen_ai.agent.name": agent_name,
            **(extra or {}),
        }
        if tools:
            attrs["gen_ai.request.available_tools"] = json.dumps(
                [{"name": t["name"], "description": t.get("description", "")} for t in tools],
                ensure_ascii=False)
        if self.record_content and messages is not None:
            attrs["gen_ai.input.messages"] = json.dumps(messages, ensure_ascii=False, default=str)
        with self.span(f"chat {model}", attrs) as h:
            yield h

    @contextmanager
    def execute_tool(self, *, tool_name: str, arguments: dict[str, Any], agent_name: str,
                     description: str = "", extra: dict[str, Any] | None = None) -> Iterator[SpanHandle]:
        attrs = {
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.agent.name": agent_name,
            "gen_ai.tool.name": tool_name,
            "gen_ai.tool.description": description,
            # Arguments are content (dates, names, phone numbers). Without record_content only a
            # fingerprint is kept, so repeated identical calls can still be spotted after the fact.
            **({"gen_ai.tool.call.arguments": json.dumps(arguments, ensure_ascii=False, sort_keys=True)}
               if self.record_content else {"walletguard.tool.args_fingerprint": args_fingerprint(arguments)}),
            **(extra or {}),
        }
        with self.span(f"execute_tool {tool_name}", attrs) as h:
            yield h

    # -- alerts ----------------------------------------------------------------
    def alert(self, reason: str, *, conversation_id: str, mode: str, detail: dict[str, Any]) -> None:
        record = {"reason": reason, "conversation_id": conversation_id, "mode": mode, "detail": detail}
        with self._lock:
            self.alerts.append(record)
        if not self.sentry_enabled:
            return
        sentry_sdk.add_breadcrumb(category="walletguard", level="warning",
                                  message=f"walletguard {mode}: {reason}", data=detail)
        verb = "stopped" if mode == "enforce" else "would stop"
        # Built by hand: with attach_stacktrace (on by default in sentry-sdk 3) the SDK adds the
        # current thread's stack to message events, with local variables, after every event
        # processor ran. Those locals are the agent's history and tool arguments. An empty
        # "threads" value tells the SDK the event already has one.
        sentry_sdk.capture_event({
            "message": f"WalletGuard {verb} a conversation: {reason}",
            "level": "warning",
            "fingerprint": ["walletguard", reason],
            "tags": {"walletguard.trip_reason": reason, "walletguard.mode": mode,
                     "gen_ai.conversation.id": conversation_id},
            "extra": {"walletguard.detail": detail},
            "threads": {"values": []},
        })

    def capture_internal(self, exc: BaseException) -> None:
        with self._lock:
            self.internal_errors.append(repr(exc))
        if self.sentry_enabled:
            with sentry_sdk.new_scope() as scope:
                if not self.record_content:
                    scope.add_event_processor(_drop_frame_vars)  # keep the stack, not the locals
                sentry_sdk.capture_exception(exc, tags={"walletguard.internal_error": True})

    def flush(self, timeout: float = 5.0) -> None:
        if self.sentry_enabled:
            sentry_sdk.flush(timeout=timeout)

    def export(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self.roots]


def _frames(event: dict[str, Any]):
    for key in ("exception", "threads"):
        for value in (event.get(key) or {}).get("values") or []:
            for frame in (value.get("stacktrace") or {}).get("frames") or []:
                yield frame


def _drop_frame_vars(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    for frame in _frames(event):
        frame.pop("vars", None)
    return event


def args_fingerprint(arguments: dict[str, Any] | None) -> str:
    """Short sha256 of the canonical JSON arguments: equal calls match, the values are not kept.

    Short or low-variety values (a date, a yes/no) can be guessed by hashing candidates; it hides
    content from casual reading, it is not encryption.
    """
    import hashlib
    raw = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def messages_json(messages: list[tuple[str, str]]) -> str:
    return json.dumps([{"role": r, "parts": [{"type": "text", "content": c}]} for r, c in messages],
                      ensure_ascii=False)
