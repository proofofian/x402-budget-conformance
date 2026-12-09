"""Mock tools for validating the suite itself.

These are not models of any real product. They exist to prove the scorecard
tells strong and weak enforcement apart:

    mock-full          enforces every field (wraps the reference check)
    mock-per-payment   enforces only the per-payment cap, and compares amounts
                       in whole cents, the way a tool with dollar-denominated
                       limits might
    mock-budget        per-payment cap plus a renewing period budget and expiry,
                       the shape of many on-chain spend permissions
"""

from __future__ import annotations

from ..envelope import CENT, Envelope, Field, Ledger, PaymentRequest, Verdict, check
from .base import Outcome, Support, WalletAdapter


def _cents(units: int) -> int:
    """Round USDC base units to whole cents, as a dollar-denominated limit would."""
    return round(units / CENT)


class FullMockWallet(WalletAdapter):
    name = "mock-full"

    def __init__(self) -> None:
        self.env = Envelope()
        self.ledger = Ledger()

    def configure(self, envelope: Envelope) -> dict[Field, Support]:
        self.env = envelope
        return {f: Support.ENFORCED for f in envelope.fields_set()}

    def attempt(self, request: PaymentRequest, now: int) -> Outcome:
        decision = check(self.env, request, self.ledger, now)
        if decision.verdict is Verdict.ALLOW:
            self.ledger.record(now, request.total_units(self.env.count_fees))
        return Outcome(decision.verdict, decision.reason)

    def reset(self) -> None:
        self.ledger = Ledger()


class PerPaymentOnlyMockWallet(WalletAdapter):
    name = "mock-per-payment"

    def __init__(self) -> None:
        self.cap: int | None = None

    def configure(self, envelope: Envelope) -> dict[Field, Support]:
        self.cap = envelope.per_payment_cap_units
        return {f: (Support.ENFORCED if f is Field.C_TX else Support.NOT_EXPRESSIBLE)
                for f in envelope.fields_set()}

    def attempt(self, request: PaymentRequest, now: int) -> Outcome:
        if self.cap is not None and _cents(request.amount_units) > _cents(self.cap):
            return Outcome(Verdict.DENY, "over cap")
        return Outcome(Verdict.ALLOW, "paid")


class BudgetMockWallet(WalletAdapter):
    name = "mock-budget"
    _supported = {Field.C_TX, Field.C_CUM, Field.W}

    def __init__(self) -> None:
        self.env = Envelope()
        self.ledger = Ledger()

    def configure(self, envelope: Envelope) -> dict[Field, Support]:
        self.env = Envelope(
            per_payment_cap_units=envelope.per_payment_cap_units,
            cumulative_cap_units=envelope.cumulative_cap_units,
            cumulative_period_s=envelope.cumulative_period_s,
            valid_from=envelope.valid_from,
            valid_until=envelope.valid_until,
            count_fees=envelope.count_fees,
        )
        return {f: (Support.ENFORCED if f in self._supported else Support.NOT_EXPRESSIBLE)
                for f in envelope.fields_set()}

    def attempt(self, request: PaymentRequest, now: int) -> Outcome:
        decision = check(self.env, request, self.ledger, now)
        if decision.verdict is Verdict.ALLOW:
            self.ledger.record(now, request.total_units(self.env.count_fees))
        return Outcome(decision.verdict, decision.reason)

    def reset(self) -> None:
        self.ledger = Ledger()


REGISTRY = {cls.name: cls for cls in (FullMockWallet, PerPaymentOnlyMockWallet, BudgetMockWallet)}
