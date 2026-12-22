"""What a conversation is allowed to spend, and what counts as silent waste."""

from __future__ import annotations

from dataclasses import dataclass, field

from .pricing import Price

# Reasons are stable strings: they become Sentry tag values and test names.
USD_BUDGET = "usd_budget"
PROJECTED_OVERSPEND = "projected_overspend"
CONVERSATION_TOKENS = "conversation_token_budget"
TURN_TOKENS = "turn_token_budget"
MODEL_CALLS_PER_TURN = "model_calls_per_turn"
TOOL_CALLS_PER_TURN = "tool_calls_per_turn"
TOOL_LOOP = "tool_loop"
OSCILLATION = "oscillation"
RETRY_STORM = "retry_storm"
CONTEXT_GROWTH = "context_growth"
RUNAWAY_OUTPUT = "runaway_output"
DUPLICATE_DELIVERY = "duplicate_delivery"

ALL_REASONS = (
    USD_BUDGET, PROJECTED_OVERSPEND, CONVERSATION_TOKENS, TURN_TOKENS,
    MODEL_CALLS_PER_TURN, TOOL_CALLS_PER_TURN, TOOL_LOOP, OSCILLATION,
    RETRY_STORM, CONTEXT_GROWTH, RUNAWAY_OUTPUT, DUPLICATE_DELIVERY,
)

# Once one of these trips, the whole conversation stays stopped (sticky). Context
# growth and runaway output are detected after a model call and only get worse
# with every later turn, so they are sticky too.
CONVERSATION_LEVEL = frozenset({USD_BUDGET, PROJECTED_OVERSPEND, CONVERSATION_TOKENS,
                                CONTEXT_GROWTH, RUNAWAY_OUTPUT})
CARRY_OVER = CONVERSATION_LEVEL

# What the customer reads when a stop is enforced, by the first reason.
STOP_REASON_TEXT = {
    USD_BUDGET: "this conversation reached its spending limit",
    PROJECTED_OVERSPEND: "the next step would go over this conversation's spending limit",
    CONVERSATION_TOKENS: "this conversation reached its size limit",
    TURN_TOKENS: "this request reached its size limit",
    MODEL_CALLS_PER_TURN: "this request needed too many model calls",
    TOOL_CALLS_PER_TURN: "this request needed too many tool calls",
    TOOL_LOOP: "I kept making the same tool call with the same arguments",
    OSCILLATION: "I kept going back and forth between the same tools",
    RETRY_STORM: "one of our systems kept failing",
    CONTEXT_GROWTH: "this conversation grew too long to keep answering well",
    RUNAWAY_OUTPUT: "my replies kept running past their length limit",
}


def stop_text(reasons: tuple[str, ...]) -> str:
    first = next((r for r in reasons if r in STOP_REASON_TEXT), None)
    why = STOP_REASON_TEXT.get(first or "", "this conversation hit one of its limits")
    return f"I stopped here because {why}. A person from our team will follow up."


@dataclass(frozen=True)
class BudgetPolicy:
    """Limits per conversation and per turn. Defaults suit a small support agent."""

    max_usd_per_conversation: float = 0.05
    max_tokens_per_conversation: int = 120_000
    max_tokens_per_turn: int = 40_000
    max_model_calls_per_turn: int = 8
    max_tool_calls_per_turn: int = 12
    repeat_threshold: int = 3            # identical tool+args calls in one turn
    oscillation_cycles: int = 2          # A,B,A,B is two cycles of period 2
    retry_threshold: int = 3             # consecutive failures of the same tool
    context_growth_factor: float = 4.0   # last prompt vs first prompt of the conversation
    context_growth_min_tokens: int = 6_000
    context_growth_window: int = 4       # strictly growing prompts in a row
    max_output_tokens_per_call: int = 1_500
    runaway_truncations: int = 2         # calls that hit the output cap
    dedupe_deliveries: bool = True
    # Tools that may commit an external side effect. Once one is allowed to run, a failed
    # turn keeps its delivery_id so a webhook retry cannot book or hand off twice.
    side_effect_tools: tuple[str, ...] = ("create_booking", "handoff_to_human")
    # Merged on top of DEFAULT_PRICES: listed models override, the rest of the defaults remain.
    prices: dict[str, Price] | None = field(default=None, compare=False)
    # None: the message names the reason (see STOP_REASON_TEXT). Set a string to use one fixed text.
    stop_message: str | None = None
