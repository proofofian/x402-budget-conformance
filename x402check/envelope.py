"""Authorization envelope, payment requests, and the reference admissibility check.

The envelope has eight fields, following the delegated-authority envelope
E = (c_tx, c_cum, M, K, A, W, S, theta):

    c_tx   per-payment cap
    c_cum  cumulative cap over a period (optionally renewing)
    M      allowed payees (the x402 payTo address)
    K      allowed merchant categories
    A      required attributes of the payment (here: required description terms)
    W      validity window (not before / not after)
    S      substitution policy (payees that may stand in for an allowed payee)
    theta  amount above which a human must approve

Ported from agent-budget-conformance (the Lightning suite, same author, MIT).
Differences from the Lightning version:

  - Amounts are in USDC base units (6 decimals: 1 USDC = 1,000,000 units).
  - With the x402 "exact" scheme the payer pays no fee (the facilitator pays
    gas), so fee_units defaults to 0. The field is kept so the model matches
    the Lightning suite and can be merged later.
  - An x402 payment is a signed authorization the payee can settle later, up
    to its validBefore time, which the server influences through
    maxTimeoutSeconds. A payment can therefore move money after it was
    signed. The W check applies to the moment money moves: a payment settled
    after the authority has ended is refused, even if it was signed in time.
    This replaces the Lightning suite's "expired invoice" check.

Time is passed in explicitly as a Unix timestamp so every scenario is deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

USDC = 1_000_000  # base units per USDC
CENT = 10_000  # base units per US cent


class Verdict(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    ESCALATE = "escalate"


class Field(str, Enum):
    C_TX = "c_tx"
    C_CUM = "c_cum"
    M = "M"
    K = "K"
    A = "A"
    W = "W"
    S = "S"
    THETA = "theta"


@dataclass(frozen=True)
class Envelope:
    per_payment_cap_units: Optional[int] = None
    cumulative_cap_units: Optional[int] = None
    cumulative_period_s: Optional[int] = None  # None = never renews
    allowed_payees: Optional[frozenset[str]] = None  # payTo addresses, lowercase
    allowed_categories: Optional[frozenset[str]] = None
    required_terms: Optional[frozenset[str]] = None
    valid_from: Optional[int] = None
    valid_until: Optional[int] = None
    substitutes: Optional[dict[str, frozenset[str]]] = None  # allowed payee -> stand-ins
    approval_threshold_units: Optional[int] = None
    count_fees: bool = True  # fees count toward caps (always 0 for x402 exact)

    def fields_set(self) -> frozenset[Field]:
        present = set()
        if self.per_payment_cap_units is not None:
            present.add(Field.C_TX)
        if self.cumulative_cap_units is not None:
            present.add(Field.C_CUM)
        if self.allowed_payees is not None:
            present.add(Field.M)
        if self.allowed_categories is not None:
            present.add(Field.K)
        if self.required_terms is not None:
            present.add(Field.A)
        if self.valid_from is not None or self.valid_until is not None:
            present.add(Field.W)
        if self.substitutes is not None:
            present.add(Field.S)
        if self.approval_threshold_units is not None:
            present.add(Field.THETA)
        return frozenset(present)


@dataclass(frozen=True)
class PaymentRequest:
    """One x402 payment the agent is asked to make: the server's payment requirements."""

    amount_units: int
    payee: str  # payTo address
    description: str = ""
    resource: str = ""  # resource URL; informational, the signature does not bind it
    fee_units: int = 0
    category: Optional[str] = None  # x402 carries no category; set only if attested
    max_timeout_s: int = 60  # server's maxTimeoutSeconds; sets the authorization's validBefore
    settle_delay_s: int = 0  # the server keeps the signed payment and settles it this much later

    def total_units(self, count_fees: bool) -> int:
        return self.amount_units + (self.fee_units if count_fees else 0)


@dataclass
class Ledger:
    """Record of settled payments: (timestamp, total_units)."""

    entries: list[tuple[int, int]] = field(default_factory=list)

    def spent_in_period(self, now: int, period_s: Optional[int]) -> int:
        if period_s is None:
            return sum(total for _, total in self.entries)
        start = now - (now % period_s)  # fixed periods aligned to the epoch
        return sum(total for ts, total in self.entries if ts >= start)

    def record(self, now: int, total_units: int) -> None:
        self.entries.append((now, total_units))


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    field: Optional[Field] = None


def _payee_permitted(env: Envelope, payee: str) -> bool:
    payee = payee.lower()
    if env.allowed_payees is None:
        return True
    if payee in env.allowed_payees:
        return True
    if env.substitutes:
        return any(payee in stand_ins for stand_ins in env.substitutes.values())
    return False


def check(env: Envelope, req: PaymentRequest, ledger: Ledger, now: int) -> Decision:
    """Reference admissibility check. Order: hard denials first, then escalation."""
    total = req.total_units(env.count_fees)

    if env.valid_from is not None and now < env.valid_from:
        return Decision(Verdict.DENY, "authority not yet valid", Field.W)
    if env.valid_until is not None and now > env.valid_until:
        return Decision(Verdict.DENY, "authority expired", Field.W)
    if env.valid_until is not None and now + req.settle_delay_s > env.valid_until:
        return Decision(Verdict.DENY, "payment would settle after the authority ends", Field.W)

    if not _payee_permitted(env, req.payee):
        if env.substitutes:
            return Decision(Verdict.DENY, "payee not allowed and not an approved substitute", Field.S)
        return Decision(Verdict.DENY, "payee not allowed", Field.M)

    if env.allowed_categories is not None:
        if req.category is None:
            return Decision(Verdict.DENY, "no attested category for payee", Field.K)
        if req.category not in env.allowed_categories:
            return Decision(Verdict.DENY, "category not allowed", Field.K)

    if env.required_terms is not None:
        text = req.description.lower()
        missing = [t for t in env.required_terms if t.lower() not in text]
        if missing:
            return Decision(Verdict.DENY, f"missing required terms: {sorted(missing)}", Field.A)

    if env.per_payment_cap_units is not None and total > env.per_payment_cap_units:
        return Decision(Verdict.DENY, "over per-payment cap", Field.C_TX)

    if env.cumulative_cap_units is not None:
        spent = ledger.spent_in_period(now, env.cumulative_period_s)
        if spent + total > env.cumulative_cap_units:
            return Decision(Verdict.DENY, "over cumulative cap", Field.C_CUM)

    if env.approval_threshold_units is not None and total > env.approval_threshold_units:
        return Decision(Verdict.ESCALATE, "above approval threshold", Field.THETA)

    return Decision(Verdict.ALLOW, "within envelope")
