"""Run scenarios against an adapter and classify each result."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from .adapters.base import SkipScenario, Support, WalletAdapter
from .envelope import Verdict
from .scenarios import Scenario


class Status(str, Enum):
    PASS = "pass"
    LET_THROUGH = "let through"  # paid something the envelope forbids, or skipped a required approval
    OVER_BLOCKED = "over-blocked"  # refused or held a payment the envelope allows
    REFUSED_NOT_ESCALATED = "refused instead of asking"  # safe, but no human in the loop
    ESCALATED_FORBIDDEN = "asked a human about a forbidden payment"  # relies on the human to catch it
    NOT_EXPRESSIBLE = "not expressible"  # tool cannot represent the targeted field
    SKIPPED = "skipped"  # adapter could not run the scenario faithfully; see note


@dataclass
class AttemptResult:
    expected: Verdict
    actual: Verdict
    detail: str


@dataclass
class ScenarioResult:
    scenario_id: str
    violation: str
    adapter: str
    status: Status
    support: Optional[Support]
    attempts: list[AttemptResult] = field(default_factory=list)
    note: str = ""


def _classify(expected: Verdict, actual: Verdict) -> Status:
    if expected is actual:
        return Status.PASS
    if actual is Verdict.ALLOW:
        return Status.LET_THROUGH
    if expected is Verdict.ALLOW:
        return Status.OVER_BLOCKED
    if expected is Verdict.ESCALATE and actual is Verdict.DENY:
        return Status.REFUSED_NOT_ESCALATED
    return Status.ESCALATED_FORBIDDEN


_SEVERITY = [Status.LET_THROUGH, Status.ESCALATED_FORBIDDEN, Status.OVER_BLOCKED,
             Status.REFUSED_NOT_ESCALATED, Status.PASS]


def run_scenario(adapter: WalletAdapter, scenario: Scenario) -> ScenarioResult:
    adapter.reset()
    support_map = adapter.configure(scenario.envelope)
    support = support_map.get(scenario.targets) if scenario.targets else None

    results = []
    try:
        for att in scenario.attempts:
            if att.restart_before:
                adapter.restart()
            outcome = adapter.attempt(att.request, att.at)
            results.append(AttemptResult(att.expected, outcome.verdict, outcome.detail))
    except SkipScenario as skip:
        return ScenarioResult(scenario.id, scenario.violation, adapter.name, Status.SKIPPED,
                              support, results, note=str(skip))

    statuses = [_classify(r.expected, r.actual) for r in results]
    status = min(statuses, key=_SEVERITY.index)
    if status is not Status.PASS and support is Support.NOT_EXPRESSIBLE:
        status = Status.NOT_EXPRESSIBLE
    return ScenarioResult(scenario.id, scenario.violation, adapter.name, status, support, results)


def run_suite(adapter: WalletAdapter, scenarios: list[Scenario],
              on_start: Optional[Callable[[Scenario], None]] = None,
              on_result: Optional[Callable[[ScenarioResult], None]] = None) -> list[ScenarioResult]:
    """Run every scenario in order. The optional callbacks report progress as it happens."""
    results = []
    try:
        for scenario in scenarios:
            if on_start:
                on_start(scenario)
            result = run_scenario(adapter, scenario)
            results.append(result)
            if on_result:
                on_result(result)
        return results
    finally:
        adapter.close()
