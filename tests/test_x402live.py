"""Tests for the live x402 adapters, with a fake agent in place of the Node process.

They need neither Node nor a running chain, so they run in CI.
"""

import unittest

from x402check.adapters.base import SkipScenario, Support
from x402check.adapters.x402live import (LocalnetError, X402NoPolicyAdapter, X402SpendControlsAdapter,
                                         check_server)
from x402check.envelope import CENT, Envelope, Field, PaymentRequest, Verdict
from x402check.runner import Status, run_scenario, run_suite
from x402check.scenarios import SHOP, STRANGER, T0, default_suite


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


def make(cls, **kw):
    return cls(agent_factory=lambda: FakeAgent(**kw), health=lambda: {"ok": True})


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


class LifecycleTests(unittest.TestCase):
    def test_each_scenario_gets_a_fresh_agent_and_all_are_closed(self):
        FakeAgent.instances.clear()
        suite = default_suite()
        run_suite(make(X402SpendControlsAdapter), suite)
        self.assertEqual(len(FakeAgent.instances), len(suite))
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
