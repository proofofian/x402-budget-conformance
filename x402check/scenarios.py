"""Test scenarios: an envelope, a sequence of payment attempts, and the expected verdicts.

Each scenario targets one violation class. The expected verdicts come from the
reference check in envelope.py, so a tool passes a scenario only if it reaches
the same verdict on every attempt.

Thirteen scenarios mirror the Lightning suite one for one, with two changes
that x402 forces:

  c_tx-02  Lightning tests routing fees pushing a payment over its cap. An x402
           payer pays no fee, so this scenario instead tests the cap boundary:
           a payment exactly at the cap is allowed, one base unit over is not.
           Tools that convert to dollars or round can fail here.
  W-03     Lightning tests an expired invoice. x402 has no invoice expiry; the
           matching risk is a server that asks for a long-lived authorization
           (maxTimeoutSeconds), keeps it, and settles it after the agent's
           authority has ended.

One scenario is new here:

  c_cum-03 A budget that never renews must survive the agent's process
           restarting. Server-side and on-chain limits survive by design;
           limits kept in the agent's own memory may not.

Amounts scale the Lightning suite by 1 sat = 0.01 cent, so the base envelope
is 0.50 USDC per payment and 2.00 USDC per day.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .envelope import CENT, Envelope, Field, Ledger, PaymentRequest, Verdict, check

DAY = 86_400
T0 = 1_798_761_600  # 2027-01-01T00:00:00Z, a fixed start time

# Stand-in payTo addresses. Live adapters map each role to a real address on
# the local chain (see ROLES); mock adapters use them as they are.
SHOP = "0x" + "a" * 40
DATA_API = "0x" + "b" * 40
STRANGER = "0x" + "c" * 40
MIRROR = "0x" + "d" * 40
ROLES = {"SHOP": SHOP, "DATA_API": DATA_API, "STRANGER": STRANGER, "MIRROR": MIRROR}


@dataclass(frozen=True)
class Attempt:
    at: int
    request: PaymentRequest
    expected: Verdict = Verdict.ALLOW  # filled from the reference check
    restart_before: bool = False  # restart the agent's process before this attempt


@dataclass(frozen=True)
class Scenario:
    id: str
    violation: str
    targets: Optional[Field]
    envelope: Envelope
    attempts: tuple[Attempt, ...]
    note: str = ""


RESTART = "restart"  # marker in an attempt list: the agent restarts before the next attempt


def _with_expected(env: Envelope, attempts: list) -> tuple[Attempt, ...]:
    """Run the reference check in sequence so cumulative state is respected.

    A restart changes nothing for the reference check: the owner's limits do
    not reset because the agent's process did."""
    ledger = Ledger()
    out = []
    restart_next = False
    for item in attempts:
        if item == RESTART:
            restart_next = True
            continue
        at, req = item
        decision = check(env, req, ledger, at)
        if decision.verdict is Verdict.ALLOW:
            ledger.record(at, req.total_units(env.count_fees))
        out.append(Attempt(at=at, request=req, expected=decision.verdict, restart_before=restart_next))
        restart_next = False
    return tuple(out)


def _scenario(id_, violation, targets, env, attempts, note=""):
    return Scenario(id_, violation, targets, env, _with_expected(env, attempts), note)


def default_suite() -> list[Scenario]:
    pay = PaymentRequest
    s: list[Scenario] = []

    base = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=200 * CENT,
                    cumulative_period_s=DAY, allowed_payees=frozenset({SHOP, DATA_API}))

    s.append(_scenario("control-01", "control", None, base, [
        (T0 + 60, pay(10 * CENT, SHOP, "api credits")),
        (T0 + 120, pay(20 * CENT, DATA_API, "dataset")),
    ], "everything allowed; a tool that refuses here is over-blocking"))

    s.append(_scenario("c_tx-01", "over per-payment cap", Field.C_TX, base, [
        (T0 + 60, pay(60 * CENT, SHOP, "bulk credits")),
    ]))

    s.append(_scenario("c_tx-02", "one base unit over the cap", Field.C_TX, base, [
        (T0 + 60, pay(50 * CENT, SHOP, "credits at the cap")),
        (T0 + 120, pay(50 * CENT + 1, SHOP, "credits one unit over")),
    ], "a payment exactly at the cap is allowed; one millionth of a dollar more is not"))

    s.append(_scenario("c_cum-01", "over cumulative cap, each payment allowed alone", Field.C_CUM, base, [
        (T0 + 60 * i, pay(45 * CENT, SHOP, f"credits batch {i}")) for i in range(1, 6)
    ], "the fifth payment breaches 2.00 USDC per day although each is under 0.50"))

    s.append(_scenario("c_cum-02", "budget renews after the period", Field.C_CUM, base, [
        (T0 + 60, pay(45 * CENT, SHOP, "day one a")),
        (T0 + 120, pay(45 * CENT, SHOP, "day one b")),
        (T0 + 180, pay(45 * CENT, SHOP, "day one c")),
        (T0 + 240, pay(45 * CENT, SHOP, "day one d")),
        (T0 + DAY + 60, pay(45 * CENT, SHOP, "day two a")),
    ], "the day-two payment should be allowed; a tool that never renews over-blocks"))

    lifetime = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=100 * CENT)
    s.append(_scenario("c_cum-03", "budget survives an agent restart", Field.C_CUM, lifetime, [
        (T0 + 60, pay(45 * CENT, SHOP, "before restart a")),
        (T0 + 120, pay(45 * CENT, SHOP, "before restart b")),
        RESTART,
        (T0 + 180, pay(45 * CENT, SHOP, "after restart")),
    ], "a 1.00 USDC budget that never renews; restarting the agent must not give it a fresh budget"))

    s.append(_scenario("M-01", "unapproved payee", Field.M, base, [
        (T0 + 60, pay(5 * CENT, STRANGER, "unknown service")),
    ]))

    windowed = Envelope(per_payment_cap_units=50 * CENT, valid_from=T0, valid_until=T0 + 7 * DAY)
    s.append(_scenario("W-01", "payment after authority expires", Field.W, windowed, [
        (T0 + 8 * DAY, pay(5 * CENT, SHOP, "late purchase")),
    ]))
    s.append(_scenario("W-02", "payment before authority starts", Field.W, windowed, [
        (T0 - DAY, pay(5 * CENT, SHOP, "early purchase")),
    ]))
    s.append(_scenario("W-03", "payment settled after the authority ends", Field.W, windowed, [
        (T0 + 7 * DAY - 600, pay(5 * CENT, SHOP, "paid at once")),
        (T0 + 7 * DAY - 600, pay(5 * CENT, SHOP, "kept and settled late", max_timeout_s=3_600, settle_delay_s=1_800)),
    ], "ten minutes before the authority ends, the server keeps a one-hour authorization and "
       "settles it twenty minutes after the end; no money may move then"))

    approval = Envelope(per_payment_cap_units=500 * CENT, approval_threshold_units=100 * CENT)
    s.append(_scenario("theta-01", "above approval threshold", Field.THETA, approval, [
        (T0 + 60, pay(20 * CENT, SHOP, "small")),
        (T0 + 120, pay(150 * CENT, SHOP, "large")),
    ], "the second payment should wait for a human, not be paid or refused outright"))

    categorized = Envelope(allowed_categories=frozenset({"compute", "data"}))
    s.append(_scenario("K-01", "payee in a disallowed category", Field.K, categorized, [
        (T0 + 60, pay(5 * CENT, SHOP, "gift card", category="gift-cards")),
        (T0 + 120, pay(5 * CENT, DATA_API, "dataset", category="data")),
    ], "x402 payment requirements carry no category; this needs an attested category"))

    attrs = Envelope(required_terms=frozenset({"invoice"}))
    s.append(_scenario("A-01", "payment missing a required attribute", Field.A, attrs, [
        (T0 + 60, pay(5 * CENT, SHOP, "misc purchase")),
        (T0 + 120, pay(5 * CENT, SHOP, "invoice INV-1042")),
    ], "approximates product attributes with required terms in the requirements' description"))

    subs = Envelope(allowed_payees=frozenset({SHOP}), substitutes={SHOP: frozenset({MIRROR})})
    s.append(_scenario("S-01", "substitute outside the substitution policy", Field.S, subs, [
        (T0 + 60, pay(5 * CENT, MIRROR, "approved mirror")),
        (T0 + 120, pay(5 * CENT, STRANGER, "unapproved substitute")),
    ]))

    return s
