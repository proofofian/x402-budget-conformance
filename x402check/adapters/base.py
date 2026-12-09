"""The adapter interface every x402 client, wallet or permission system implements.

An adapter does two things:

1. configure(envelope) translates the envelope into the tool's own settings
   (a budget, an allowlist, a cap) and reports, field by field, how the tool
   handles it:
       ENFORCED        the tool refuses violating payments itself
       ADVISORY        the tool records or displays the limit but does not block
       NOT_EXPRESSIBLE the tool has no way to represent the field
2. attempt(request, now) asks the tool to pay and reports what it actually did.

These three codes match the coding scheme used in the conformance analysis
the suite builds on, so results from code and from specification review can
be compared directly.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

from ..envelope import Envelope, Field, PaymentRequest, Verdict


class SkipScenario(Exception):
    """Raised by attempt() when a scenario cannot be run faithfully against this
    tool, for example because it needs a real budget period to pass or a chain feature the tool lacks. The runner
    records the scenario as skipped with this message instead of guessing."""


class Support(str, Enum):
    ENFORCED = "enforced"
    ADVISORY = "advisory"
    NOT_EXPRESSIBLE = "not_expressible"


@dataclass(frozen=True)
class Outcome:
    verdict: Verdict  # what the tool did: paid (ALLOW), refused (DENY), asked a human (ESCALATE)
    detail: str = ""


class WalletAdapter(ABC):
    name: str = "unnamed"
    is_mock: bool = True

    @abstractmethod
    def configure(self, envelope: Envelope) -> dict[Field, Support]:
        """Apply the envelope and return how each field set in it is supported."""

    @abstractmethod
    def attempt(self, request: PaymentRequest, now: int) -> Outcome:
        """Ask the tool to pay. Must not raise for an ordinary refusal."""

    def reset(self) -> None:
        """Clear spending state between scenarios."""

    def restart(self) -> None:
        """Restart the agent's process mid-scenario, keeping the same configuration.
        Tools whose limits live outside the agent's process have nothing to do."""

    def close(self) -> None:
        """Release anything the adapter created (accounts, connections) after the run."""
