"""WalletGuard: a real-time cost circuit breaker for AI agents, native to Sentry Agent Tracing."""

from .decision import GuardDecision, WalletGuardTripped
from .guard import ConversationState, WalletGuard, tool_signature
from .policy import ALL_REASONS, BudgetPolicy
from .pricing import DEFAULT_PRICES, Price, price_for, register_price
from .tracing import SpanHandle, Tracer, cost_attributes

__all__ = [
    "ALL_REASONS", "BudgetPolicy", "ConversationState", "DEFAULT_PRICES", "GuardDecision",
    "Price", "SpanHandle", "Tracer", "WalletGuard", "WalletGuardTripped", "cost_attributes", "price_for", "register_price",
    "tool_signature",
]
__version__ = "0.1.0"
