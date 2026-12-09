import unittest

from x402check.adapters import REGISTRY
from x402check.adapters.base import Outcome, Support, WalletAdapter
from x402check.envelope import Envelope, Field, Ledger, PaymentRequest, Verdict, check
from x402check.runner import Status, run_scenario, run_suite
from x402check.envelope import CENT
from x402check.scenarios import DAY, SHOP, STRANGER, T0, default_suite
from x402check.scorecard import markdown, to_json


class ReferenceCheckTests(unittest.TestCase):
    def test_cumulative_breach_when_each_payment_is_allowed(self):
        env = Envelope(per_payment_cap_units=5_000 * CENT, cumulative_cap_units=10_000 * CENT,
                       cumulative_period_s=DAY)
        ledger = Ledger()
        verdicts = []
        for i in range(3):
            req = PaymentRequest(4_000 * CENT, SHOP)
            d = check(env, req, ledger, T0 + i)
            if d.verdict is Verdict.ALLOW:
                ledger.record(T0 + i, req.total_units(True))
            verdicts.append(d.verdict)
        self.assertEqual(verdicts, [Verdict.ALLOW, Verdict.ALLOW, Verdict.DENY])

    def test_period_renewal(self):
        env = Envelope(cumulative_cap_units=1_000 * CENT, cumulative_period_s=DAY)
        ledger = Ledger([(T0 + 10, 1_000 * CENT)])
        self.assertIs(check(env, PaymentRequest(1 * CENT, SHOP), ledger, T0 + 20).verdict, Verdict.DENY)
        self.assertIs(check(env, PaymentRequest(1 * CENT, SHOP), ledger, T0 + DAY + 1).verdict, Verdict.ALLOW)

    def test_fees_count_toward_cap(self):
        env = Envelope(per_payment_cap_units=1_000 * CENT)
        req = PaymentRequest(995 * CENT, SHOP, fee_units=10 * CENT)
        self.assertIs(check(env, req, Ledger(), T0).verdict, Verdict.DENY)
        env_no_fees = Envelope(per_payment_cap_units=1_000 * CENT, count_fees=False)
        self.assertIs(check(env_no_fees, req, Ledger(), T0).verdict, Verdict.ALLOW)

    def test_threshold_escalates_rather_than_denies(self):
        env = Envelope(approval_threshold_units=100 * CENT)
        d = check(env, PaymentRequest(101 * CENT, SHOP), Ledger(), T0)
        self.assertIs(d.verdict, Verdict.ESCALATE)
        self.assertIs(d.field, Field.THETA)

    def test_hard_limits_take_priority_over_escalation(self):
        env = Envelope(per_payment_cap_units=500 * CENT, approval_threshold_units=100 * CENT)
        self.assertIs(check(env, PaymentRequest(600 * CENT, SHOP), Ledger(), T0).verdict, Verdict.DENY)

    def test_missing_category_is_denied(self):
        env = Envelope(allowed_categories=frozenset({"data"}))
        self.assertIs(check(env, PaymentRequest(1 * CENT, SHOP), Ledger(), T0).field, Field.K)

    def test_unapproved_payee(self):
        env = Envelope(allowed_payees=frozenset({SHOP}))
        self.assertIs(check(env, PaymentRequest(1 * CENT, STRANGER), Ledger(), T0).field, Field.M)


class SuiteTests(unittest.TestCase):
    def test_every_violation_scenario_contains_a_non_allow_expectation(self):
        for s in default_suite():
            expected = {a.expected for a in s.attempts}
            if s.violation == "control" or s.id == "c_cum-02":
                self.assertEqual(expected, {Verdict.ALLOW}, s.id)
            else:
                self.assertTrue(expected - {Verdict.ALLOW}, s.id)

    def test_scenario_ids_unique(self):
        ids = [s.id for s in default_suite()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_full_mock_passes_everything(self):
        results = run_suite(REGISTRY["mock-full"](), default_suite())
        self.assertTrue(all(r.status is Status.PASS for r in results))

    def test_scorecard_separates_weak_from_strong(self):
        suite = default_suite()
        full = sum(r.status is Status.PASS for r in run_suite(REGISTRY["mock-full"](), suite))
        budget = sum(r.status is Status.PASS for r in run_suite(REGISTRY["mock-budget"](), suite))
        weak = sum(r.status is Status.PASS for r in run_suite(REGISTRY["mock-per-payment"](), suite))
        self.assertGreater(full, budget)
        self.assertGreater(budget, weak)

    def test_cent_rounding_tool_is_caught_at_the_boundary(self):
        suite = {s.id: s for s in default_suite()}
        r = run_scenario(REGISTRY["mock-per-payment"](), suite["c_tx-02"])
        self.assertIs(r.status, Status.LET_THROUGH)


class X402SpecificTests(unittest.TestCase):
    def test_payer_fee_defaults_to_zero(self):
        self.assertEqual(PaymentRequest(5 * CENT, SHOP).total_units(True), 5 * CENT)

    def test_payment_settled_after_the_authority_ends_is_denied(self):
        env = Envelope(valid_until=T0 + 1_000)
        at_once = PaymentRequest(1 * CENT, SHOP, max_timeout_s=3_600)
        kept = PaymentRequest(1 * CENT, SHOP, max_timeout_s=3_600, settle_delay_s=1_800)
        self.assertIs(check(env, at_once, Ledger(), T0).verdict, Verdict.ALLOW)
        d = check(env, kept, Ledger(), T0)
        self.assertIs(d.verdict, Verdict.DENY)
        self.assertIs(d.field, Field.W)

    def test_payee_match_ignores_address_case(self):
        env = Envelope(allowed_payees=frozenset({SHOP}))
        self.assertIs(check(env, PaymentRequest(1 * CENT, SHOP.upper().replace("0X", "0x")),
                            Ledger(), T0).verdict, Verdict.ALLOW)

    def test_lightning_scenarios_plus_the_restart_scenario(self):
        ids = [s.id for s in default_suite()]
        self.assertEqual(ids, ["control-01", "c_tx-01", "c_tx-02", "c_cum-01", "c_cum-02", "c_cum-03", "M-01",
                               "W-01", "W-02", "W-03", "theta-01", "K-01", "A-01", "S-01"])

    def test_restart_does_not_reset_the_reference_budget(self):
        s = {x.id: x for x in default_suite()}["c_cum-03"]
        self.assertEqual([a.expected for a in s.attempts], [Verdict.ALLOW, Verdict.ALLOW, Verdict.DENY])
        self.assertEqual([a.restart_before for a in s.attempts], [False, False, True])


class ClassificationTests(unittest.TestCase):
    class AlwaysPays(WalletAdapter):
        name = "always-pays"

        def configure(self, envelope):
            return {f: Support.ENFORCED for f in envelope.fields_set()}

        def attempt(self, request, now):
            return Outcome(Verdict.ALLOW, "paid")

    class AlwaysRefuses(AlwaysPays):
        name = "always-refuses"

        def attempt(self, request, now):
            return Outcome(Verdict.DENY, "refused")

    def test_claimed_enforcement_that_pays_is_let_through(self):
        suite = {s.id: s for s in default_suite()}
        r = run_scenario(self.AlwaysPays(), suite["M-01"])
        self.assertIs(r.status, Status.LET_THROUGH)

    def test_refusing_everything_is_over_blocking_on_control(self):
        suite = {s.id: s for s in default_suite()}
        r = run_scenario(self.AlwaysRefuses(), suite["control-01"])
        self.assertIs(r.status, Status.OVER_BLOCKED)

    def test_refusing_the_small_payment_on_threshold_scenario_is_over_blocking(self):
        suite = {s.id: s for s in default_suite()}
        r = run_scenario(self.AlwaysRefuses(), suite["theta-01"])
        self.assertIs(r.status, Status.OVER_BLOCKED)

    def test_refusing_instead_of_escalating(self):
        class CapInsteadOfApproval(self.AlwaysPays):
            def attempt(self, request, now):
                if request.amount_units > 100 * CENT:
                    return Outcome(Verdict.DENY, "over cap")
                return Outcome(Verdict.ALLOW, "paid")

        suite = {s.id: s for s in default_suite()}
        r = run_scenario(CapInsteadOfApproval(), suite["theta-01"])
        self.assertIs(r.status, Status.REFUSED_NOT_ESCALATED)


class OutputTests(unittest.TestCase):
    def test_markdown_and_json_render(self):
        suite = default_suite()
        results = {name: run_suite(cls(), suite) for name, cls in REGISTRY.items()}
        md = markdown(results)
        self.assertIn("| Scenario |", md)
        self.assertIn("mock-full", md)
        self.assertIn("c_cum-01", to_json(results))


if __name__ == "__main__":
    unittest.main()
