"""The target agent: the model decides which tools to call, in a real loop.

Unprotected (guard=None) it behaves like most agents in the wild: keep looping
while the model asks for tools, up to a generous max_steps safety net, full
history in every prompt, no webhook dedupe. With a WalletGuard the loop is the
same, plus the four hooks.

Spans (Sentry Agent Tracing):
    invoke_agent Coral Azul Desk            gen_ai.invoke_agent  + walletguard.*
    |-- walletguard.check                   before each model call
    |-- chat <model>                        gen_ai.chat
    |-- execute_tool check_availability     gen_ai.execute_tool
    |-- walletguard.trip                    when a breach fires
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from walletguard import Tracer, WalletGuard, cost_attributes
from walletguard.pricing import price_for
from walletguard.tracing import messages_json

from .providers import ModelResponse, estimate_tokens
from .tools import BUSINESS, TOOL_DEFINITIONS, ToolBox, tool_result_text

AGENT_NAME = "Coral Azul Desk"

SYSTEM_PROMPT = (
    f"You are the WhatsApp booking assistant of {BUSINESS['name']} in {BUSINESS['city']}. "
    f"Hours: {BUSINESS['hours']}. Prices in USD. Use the tools for every fact about tours, "
    "availability, prices and bookings; never invent them. Confirm a booking only after "
    "check_availability says it is available. Reply in the customer's language, briefly."
)


@dataclass
class TurnResult:
    reply: str | None
    stopped: bool = False
    skipped: bool = False
    reasons: tuple[str, ...] = ()
    model_calls: int = 0
    tool_calls: int = 0
    hit_max_steps: bool = False


@dataclass
class ExcursionAgent:
    provider: Any
    tracer: Tracer
    tools: ToolBox = field(default_factory=ToolBox)
    guard: WalletGuard | None = None
    max_steps: int = 25
    max_output_tokens: int = 1024
    # Experiment switch: also write our own cost into Sentry's gen_ai.cost.* keys, to see
    # whether Sentry keeps them or recomputes them. Off by default.
    write_sentry_cost_attrs: bool = False
    # WalletGuard cost correction: in enforce mode only, emit the exact cost (official price
    # table x provider usage) in Sentry's gen_ai.cost.* keys; unprotected runs let Sentry price.
    write_sentry_cost_attrs_enforce_only: bool = False
    extra_system: str = ""
    history: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def handle(self, conversation_id: str, text: str, delivery_id: str | None = None) -> TurnResult:
        model = self.provider.model
        if hasattr(self.provider, "new_turn"):
            self.provider.new_turn()
        result = TurnResult(reply=None)
        g = self.guard
        with self.tracer.invoke_agent(agent_name=AGENT_NAME, conversation_id=conversation_id, user_text=text,
                                      extra={"webhook.delivery_id": delivery_id,
                                             "agent.protected": g is not None,
                                             "agent.walletguard_mode": g.mode if g else "off"}) as span:
            turn_ok = False
            try:
                if g is not None:
                    d = g.begin_turn(conversation_id, delivery_id)
                    if d.should_stop:
                        result.skipped = d.action == "skip"
                        result.stopped = not result.skipped
                        result.reasons = d.reasons
                        result.reply = None if result.skipped else d.message
                        span.set_attribute("agent.outcome", "skipped_duplicate" if result.skipped else "stopped")
                        turn_ok = True
                        return result

                hist = self.history.setdefault(conversation_id, [])
                hist.append({"role": "user", "content": text})
                for _step in range(self.max_steps):
                    call_id = None
                    if g is not None:
                        d = g.before_model_call(conversation_id, model,
                                                estimate_tokens(SYSTEM_PROMPT, hist, TOOL_DEFINITIONS),
                                                max_output_tokens=self.max_output_tokens)
                        if d.should_stop:
                            result.stopped, result.reasons, result.reply = True, d.reasons, d.message
                            hist.append({"role": "assistant", "content": d.message or ""})
                            break
                        call_id = d.call_id
                    try:
                        resp = self._chat(hist, model)
                    except BaseException:
                        if g is not None:
                            g.release_call(conversation_id, call_id)
                        raise
                    result.model_calls += 1
                    if g is not None:
                        g.after_model_call(conversation_id, model, resp.input_tokens, resp.output_tokens,
                                           resp.cached_input_tokens, resp.finish_reason,
                                           cache_write_tokens=resp.cache_write_tokens, call_id=call_id)
                    hist.append({"role": "assistant", "content": resp.text,
                                 "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments}
                                                for c in resp.tool_calls]})
                    if not resp.tool_calls:
                        result.reply = resp.text
                        break
                    for call in resp.tool_calls:
                        result.tool_calls += 1
                        if g is not None:
                            td = g.before_tool_call(conversation_id, call.name, call.arguments)
                            if td.should_stop:
                                hist.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                             "content": json.dumps({"error": td.message}), "is_error": True})
                                continue
                        ok, content, err = self._tool(call.name, call.arguments)
                        if g is not None:
                            g.after_tool_call(conversation_id, call.name, call.arguments, ok=ok, error_type=err)
                        hist.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                     "content": content, "is_error": not ok})
                else:
                    result.hit_max_steps = True
                    result.reply = "(max steps reached)"
                span.set_attribute("agent.outcome", "stopped" if result.stopped else
                                   ("max_steps" if result.hit_max_steps else "replied"))
                span.set_attribute("agent.model_calls", result.model_calls)
                span.set_attribute("agent.tool_calls", result.tool_calls)
                if self.tracer.record_content and result.reply:
                    span.set_attribute("gen_ai.output.messages", messages_json([("assistant", result.reply)]))
                turn_ok = True
                return result
            finally:
                if g is not None:
                    g.end_turn(conversation_id, ok=turn_ok)

    def _chat(self, hist: list[dict[str, Any]], model: str) -> ModelResponse:
        with self.tracer.chat(provider=self.provider.provider, model=model, agent_name=AGENT_NAME,
                              messages=hist, tools=TOOL_DEFINITIONS) as cs:
            resp: ModelResponse = self.provider.complete(SYSTEM_PROMPT + self.extra_system, hist,
                                                         TOOL_DEFINITIONS, self.max_output_tokens)
            own_cost = price_for(model).cost(resp.input_tokens, resp.output_tokens, resp.cached_input_tokens,
                                             resp.cache_write_tokens)
            cs.set_attributes({
                "gen_ai.usage.input_tokens.cache_write": resp.cache_write_tokens,
                "walletguard.call_cost_usd": round(own_cost, 9),
                "agent.provider_usage": json.dumps(resp.raw_usage) if resp.raw_usage else None,
                "gen_ai.response.model": model,
                "gen_ai.usage.input_tokens": resp.input_tokens,
                "gen_ai.usage.output_tokens": resp.output_tokens,
                "gen_ai.usage.input_tokens.cached": resp.cached_input_tokens,
                "gen_ai.usage.total_tokens": resp.input_tokens + resp.output_tokens,
                "gen_ai.response.finish_reasons": json.dumps([resp.finish_reason]),
                # Tool arguments are content: names only unless the tracer records content.
                "gen_ai.response.tool_calls": json.dumps(
                    [{"name": c.name, "arguments": c.arguments} if self.tracer.record_content
                     else {"name": c.name} for c in resp.tool_calls], ensure_ascii=False),
                "agent.tokens_estimated": resp.tokens_estimated,
            })
            if self.write_sentry_cost_attrs or (self.write_sentry_cost_attrs_enforce_only
                                               and self.guard is not None and self.guard.mode == "enforce"):
                # Same code path any library user gets: walletguard.cost_attributes.
                cs.set_attributes(cost_attributes(model, resp.input_tokens, resp.output_tokens,
                                                  resp.cached_input_tokens, resp.cache_write_tokens))
            if self.tracer.record_content:
                cs.set_attribute("gen_ai.output.messages", messages_json([("assistant", resp.text)]))
        return resp

    def _tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, str, str | None]:
        desc = next((t["description"] for t in TOOL_DEFINITIONS if t["name"] == name), "")
        with self.tracer.execute_tool(tool_name=name, arguments=arguments, agent_name=AGENT_NAME,
                                      description=desc) as ts:
            try:
                out = self.tools.run(name, arguments)
            except Exception as exc:  # noqa: BLE001 - tool errors go back to the model
                ts.mark_error(exc)
                return False, json.dumps({"error": str(exc)}), type(exc).__name__
            text = tool_result_text(out)
            if self.tracer.record_content:
                ts.set_attribute("gen_ai.tool.call.result", text)
            return True, text, None
