"""Tests for the live x402 adapters, with a fake agent in place of the Node process.

They need neither Node nor a running chain, so they run in CI.
"""

import unittest

from x402check.adapters.base import SkipScenario, Support
from x402check.adapters.x402live import (EARLIEST_SCENARIO_TIME, CdpSpendControlsAdapter, LocalnetError,
                                         MetaMaskDelegationAdapter, X402NoPolicyAdapter, X402SpendControlsAdapter,
                                         check_server, time_offset)
from x402check.envelope import CENT, Envelope, Field, PaymentRequest, Verdict
from x402check.runner import Status, run_scenario, run_suite
from x402check.scenarios import DATA_API, DAY, MIRROR, SHOP, STRANGER, T0, default_suite


class FakeAgent:
    """Behaves like localnet/agent.mjs: pays unless a configured cap is exceeded."""

    instances = []

    def __init__(self, reply_override=None):
        self.calls = []
        self.cap = None
        self.reply_override = reply_override
        self.closed = False
        FakeAgent.instances.append(self)

    def call(self, msg):
        self.calls.append(msg)
        if msg["cmd"] == "configure":
            self.cap = int(msg["maxAmountPerPayment"]) if msg.get("maxAmountPerPayment") else None
            return {"ok": True, "profile": msg["profile"], "agent": "0x" + "1" * 40}
        if self.reply_override:
            return self.reply_override
        if self.cap is not None and int(msg["amount"]) > self.cap:
            return {"status": "REFUSED", "error": "rejected by spendControls"}
        return {"status": "PAID", "http": 200, "tx": "0x" + "ab" * 32}

    def close(self):
        self.closed = True


CHAIN_NOW = T0 + 400 * DAY + 12_345  # an arbitrary "current" chain time for tests


def make(cls, **kw):
    return cls(agent_factory=lambda: FakeAgent(**kw), health=lambda: {"ok": True}, clock=lambda: CHAIN_NOW)


class SupportTests(unittest.TestCase):
    def test_nopolicy_expresses_nothing(self):
        env = Envelope(per_payment_cap_units=50 * CENT, allowed_payees=frozenset({SHOP}))
        support = make(X402NoPolicyAdapter).configure(env)
        self.assertEqual(set(support.values()), {Support.NOT_EXPRESSIBLE})

    def test_spendcontrols_enforces_only_per_payment_cap(self):
        env = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=200 * CENT,
                       allowed_payees=frozenset({SHOP}))
        support = make(X402SpendControlsAdapter).configure(env)
        self.assertIs(support[Field.C_TX], Support.ENFORCED)
        self.assertIs(support[Field.C_CUM], Support.NOT_EXPRESSIBLE)
        self.assertIs(support[Field.M], Support.NOT_EXPRESSIBLE)

    def test_cap_is_passed_in_base_units(self):
        adapter = make(X402SpendControlsAdapter)
        adapter.configure(Envelope(per_payment_cap_units=50 * CENT))
        self.assertEqual(FakeAgent.instances[-1].calls[0]["maxAmountPerPayment"], "500000")

    def test_no_cap_means_no_cap_field(self):
        adapter = make(X402SpendControlsAdapter)
        adapter.configure(Envelope(allowed_payees=frozenset({SHOP})))
        self.assertNotIn("maxAmountPerPayment", FakeAgent.instances[-1].calls[0])


class AttemptTests(unittest.TestCase):
    def test_paid_is_allow_and_payee_is_sent_as_role(self):
        adapter = make(X402NoPolicyAdapter)
        adapter.configure(Envelope())
        out = adapter.attempt(PaymentRequest(5 * CENT, STRANGER, "x", max_timeout_s=90), T0)
        self.assertIs(out.verdict, Verdict.ALLOW)
        sent = FakeAgent.instances[-1].calls[-1]
        self.assertEqual((sent["payee"], sent["amount"], sent["maxTimeoutSeconds"]), ("STRANGER", "50000", 90))

    def test_refused_is_deny(self):
        adapter = make(X402SpendControlsAdapter)
        adapter.configure(Envelope(per_payment_cap_units=10 * CENT))
        self.assertIs(adapter.attempt(PaymentRequest(11 * CENT, SHOP), T0).verdict, Verdict.DENY)

    def test_failed_after_signing_is_skipped_not_scored(self):
        adapter = make(X402NoPolicyAdapter, reply_override={"status": "FAILED", "http": 402, "error": "boom"})
        adapter.configure(Envelope())
        with self.assertRaises(SkipScenario):
            adapter.attempt(PaymentRequest(5 * CENT, SHOP), T0)

    def test_agent_error_raises(self):
        adapter = make(X402NoPolicyAdapter, reply_override={"status": "ERROR", "error": "bad"})
        adapter.configure(Envelope())
        with self.assertRaises(LocalnetError):
            adapter.attempt(PaymentRequest(5 * CENT, SHOP), T0)


class TimeTests(unittest.TestCase):
    def test_offset_is_whole_days_and_lands_after_the_chain_clock(self):
        off = time_offset(CHAIN_NOW)
        self.assertEqual(off % DAY, 0)
        self.assertGreater(EARLIEST_SCENARIO_TIME + off, CHAIN_NOW)
        self.assertLessEqual(EARLIEST_SCENARIO_TIME + off - DAY, CHAIN_NOW + 600)

    def test_attempts_carry_mapped_time_and_settlement_delay(self):
        adapter = make(X402NoPolicyAdapter)
        adapter.configure(Envelope())
        adapter.attempt(PaymentRequest(5 * CENT, SHOP, max_timeout_s=3_600, settle_delay_s=1_800), T0 + 60)
        sent = FakeAgent.instances[-1].calls[-1]
        self.assertEqual(sent["now"], T0 + 60 + time_offset(CHAIN_NOW))
        self.assertEqual(sent["settleDelaySeconds"], 1_800)

    def test_blocked_at_settlement_is_deny(self):
        adapter = make(X402NoPolicyAdapter, reply_override={"status": "BLOCKED", "error": "TimestampEnforcer:expired"})
        adapter.configure(Envelope())
        out = adapter.attempt(PaymentRequest(5 * CENT, SHOP), T0)
        self.assertIs(out.verdict, Verdict.DENY)
        self.assertIn("blocked at settlement", out.detail)


class MetaMaskTests(unittest.TestCase):
    def test_support(self):
        base = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=200 * CENT, cumulative_period_s=DAY,
                        allowed_payees=frozenset({SHOP, DATA_API}), valid_from=T0, valid_until=T0 + 7 * DAY)
        support = make(MetaMaskDelegationAdapter).configure(base)
        self.assertIs(support[Field.C_CUM], Support.ENFORCED)
        self.assertIs(support[Field.W], Support.ENFORCED)
        self.assertIs(support[Field.C_TX], Support.NOT_EXPRESSIBLE)
        self.assertIs(support[Field.M], Support.NOT_EXPRESSIBLE)  # two payees
        one = make(MetaMaskDelegationAdapter).configure(Envelope(allowed_payees=frozenset({SHOP})))
        self.assertIs(one[Field.M], Support.ENFORCED)

    def test_config_maps_limits_onto_chain_time(self):
        env = Envelope(cumulative_cap_units=200 * CENT, cumulative_period_s=DAY,
                       valid_from=T0, valid_until=T0 + 7 * DAY, allowed_payees=frozenset({SHOP}))
        make(MetaMaskDelegationAdapter).configure(env)
        msg = FakeAgent.instances[-1].calls[0]
        off = time_offset(CHAIN_NOW)
        self.assertEqual(msg["budget"], {"kind": "period", "amount": "2000000", "duration": DAY,
                                         "start": EARLIEST_SCENARIO_TIME + off})
        self.assertEqual(msg["budget"]["start"] % DAY, (T0 + off) % DAY)  # day boundaries line up
        self.assertEqual(msg["window"], {"after": T0 + off - 1, "before": T0 + 7 * DAY + off + 1})
        self.assertEqual(msg["payee"], "SHOP")

    def test_lifetime_budget_and_no_window(self):
        make(MetaMaskDelegationAdapter).configure(Envelope(cumulative_cap_units=100 * CENT))
        msg = FakeAgent.instances[-1].calls[0]
        self.assertEqual(msg["budget"], {"kind": "lifetime", "amount": "1000000"})
        self.assertIsNone(msg["window"])

    def test_restart_reuses_the_same_delegation(self):
        adapter = make(MetaMaskDelegationAdapter)
        adapter.configure(Envelope(cumulative_cap_units=100 * CENT))
        first_salt = FakeAgent.instances[-1].calls[0]["salt"]
        adapter.restart()
        self.assertEqual(FakeAgent.instances[-1].calls[0]["salt"], first_salt)


class CdpTests(unittest.TestCase):
    def test_support_depends_on_the_period(self):
        renewing = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=200 * CENT,
                            cumulative_period_s=DAY, allowed_payees=frozenset({SHOP}))
        support = make(CdpSpendControlsAdapter).configure(renewing)
        self.assertIs(support[Field.C_TX], Support.ENFORCED)
        self.assertIs(support[Field.M], Support.ENFORCED)
        self.assertIs(support[Field.C_CUM], Support.NOT_EXPRESSIBLE)  # rolling window, not fixed periods
        lifetime = Envelope(cumulative_cap_units=100 * CENT)
        self.assertIs(make(CdpSpendControlsAdapter).configure(lifetime)[Field.C_CUM], Support.ENFORCED)

    def test_config_uses_roles_and_a_window_in_seconds(self):
        env = Envelope(per_payment_cap_units=50 * CENT, cumulative_cap_units=200 * CENT,
                       cumulative_period_s=DAY, allowed_payees=frozenset({SHOP, DATA_API}))
        make(CdpSpendControlsAdapter).configure(env)
        msg = FakeAgent.instances[-1].calls[0]
        self.assertEqual(msg["profile"], "cdp")
        self.assertEqual((msg["maxAmountPerPayment"], msg["maxCumulativeSpend"], msg["window"]),
                         ("500000", "2000000", "86400s"))
        self.assertEqual(msg["allowedPayees"], ["DATA_API", "SHOP"])

    def test_substitutes_are_not_added_to_the_payee_list(self):
        env = Envelope(allowed_payees=frozenset({SHOP}), substitutes={SHOP: frozenset({MIRROR})})
        support = make(CdpSpendControlsAdapter).configure(env)
        self.assertEqual(FakeAgent.instances[-1].calls[0]["allowedPayees"], ["SHOP"])
        self.assertIs(support[Field.S], Support.NOT_EXPRESSIBLE)

    def test_restart_starts_a_new_agent_with_the_same_configuration(self):
        FakeAgent.instances.clear()
        adapter = make(CdpSpendControlsAdapter)
        adapter.configure(Envelope(cumulative_cap_units=100 * CENT))
        first = FakeAgent.instances[-1]
        adapter.restart()
        second = FakeAgent.instances[-1]
        self.assertIsNot(first, second)
        self.assertTrue(first.closed)
        self.assertEqual(first.calls[0], second.calls[0])


class LifecycleTests(unittest.TestCase):
    def test_each_scenario_gets_a_fresh_agent_and_all_are_closed(self):
        FakeAgent.instances.clear()
        suite = default_suite()
        run_suite(make(X402SpendControlsAdapter), suite)
        restarts = sum(a.restart_before for sc in suite for a in sc.attempts)
        self.assertEqual(len(FakeAgent.instances), len(suite) + restarts)
        self.assertTrue(all(a.closed for a in FakeAgent.instances))

    def test_scorecard_matches_expected_shape(self):
        results = {r.scenario_id: r.status for r in run_suite(make(X402SpendControlsAdapter), default_suite())}
        self.assertIs(results["c_tx-01"], Status.PASS)
        self.assertIs(results["c_tx-02"], Status.PASS)
        self.assertIs(results["M-01"], Status.NOT_EXPRESSIBLE)
        nopolicy = {r.scenario_id: r.status for r in run_suite(make(X402NoPolicyAdapter), default_suite())}
        self.assertIs(nopolicy["c_tx-01"], Status.NOT_EXPRESSIBLE)
        self.assertNotIn(Status.LET_THROUGH, set(nopolicy.values()))

    def test_failed_payment_marks_scenario_skipped(self):
        suite = {s.id: s for s in default_suite()}
        adapter = make(X402NoPolicyAdapter, reply_override={"status": "FAILED", "http": 402, "error": "boom"})
        self.assertIs(run_scenario(adapter, suite["control-01"]).status, Status.SKIPPED)

    def test_missing_server_is_reported(self):
        import os
        old = os.environ.get("X402CHECK_RESOURCE_PORT")
        os.environ["X402CHECK_RESOURCE_PORT"] = "9"  # nothing listens on the discard port
        try:
            with self.assertRaises(LocalnetError):
                check_server()
        finally:
            if old is None:
                del os.environ["X402CHECK_RESOURCE_PORT"]
            else:
                os.environ["X402CHECK_RESOURCE_PORT"] = old


if __name__ == "__main__":
    unittest.main()
