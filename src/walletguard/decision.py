"""The answer WalletGuard gives at every check point."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Action = Literal["allow", "warn", "stop", "skip"]


@dataclass(frozen=True)
class GuardDecision:
    """`action` is what the policy says; `enforced` says whether the agent must obey.

    In observe mode a breach comes back as action="stop" with enforced=False:
    it is recorded and tagged in Sentry, but the agent keeps going.
    """

    action: Action = "allow"
    reasons: tuple[str, ...] = ()
    detail: dict[str, Any] = field(default_factory=dict)
    enforced: bool = False
    fail_open: bool = False
    message: str | None = None
    # Set by before_model_call when the call is allowed: the id of the cost reserved
    # for it. Pass it back to after_model_call (or release_call if the call fails).
    call_id: str | None = None

    @property
    def should_stop(self) -> bool:
        return self.enforced and self.action in ("stop", "skip")

    @property
    def breached(self) -> bool:
        return self.action in ("stop", "skip", "warn")

    @classmethod
    def allow(cls, *, fail_open: bool = False) -> "GuardDecision":
        return cls("allow", fail_open=fail_open)


class WalletGuardTripped(RuntimeError):
    """Optional exception for agents that prefer raising over checking a decision."""

    def __init__(self, decision: GuardDecision) -> None:
        super().__init__(f"WalletGuard stopped the conversation: {', '.join(decision.reasons)}")
        self.decision = decision
