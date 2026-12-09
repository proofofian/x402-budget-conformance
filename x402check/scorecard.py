"""Turn results into a Markdown scorecard and a JSON record."""

from __future__ import annotations

import json
from collections import Counter

from .runner import ScenarioResult, Status

_MARK = {
    Status.PASS: "pass",
    Status.LET_THROUGH: "LET THROUGH",
    Status.OVER_BLOCKED: "over-blocked",
    Status.REFUSED_NOT_ESCALATED: "refused, no approval step",
    Status.ESCALATED_FORBIDDEN: "asked human",
    Status.NOT_EXPRESSIBLE: "not expressible",
    Status.SKIPPED: "skipped",
}


def markdown(results_by_adapter: dict[str, list[ScenarioResult]]) -> str:
    adapters = list(results_by_adapter)
    first = results_by_adapter[adapters[0]]
    lines = ["| Scenario | Violation | " + " | ".join(adapters) + " |",
             "| --- | --- | " + " | ".join("---" for _ in adapters) + " |"]
    for i, row in enumerate(first):
        cells = [_MARK[results_by_adapter[a][i].status] for a in adapters]
        lines.append(f"| {row.scenario_id} | {row.violation} | " + " | ".join(cells) + " |")

    lines.append("")
    lines.append("| Adapter | Pass | Let through | Not expressible | Over-blocked | Skipped | Other |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for a in adapters:
        c = Counter(r.status for r in results_by_adapter[a])
        other = c[Status.REFUSED_NOT_ESCALATED] + c[Status.ESCALATED_FORBIDDEN]
        lines.append(f"| {a} | {c[Status.PASS]} | {c[Status.LET_THROUGH]} | "
                     f"{c[Status.NOT_EXPRESSIBLE]} | {c[Status.OVER_BLOCKED]} | {c[Status.SKIPPED]} | {other} |")
    return "\n".join(lines)


def result_to_dict(r: ScenarioResult) -> dict:
    return {
        "scenario": r.scenario_id,
        "violation": r.violation,
        "status": r.status.value,
        "support": r.support.value if r.support else None,
        "note": r.note,
        "attempts": [
            {"expected": a.expected.value, "actual": a.actual.value, "detail": a.detail}
            for a in r.attempts
        ],
    }


def to_json(results_by_adapter: dict[str, list[ScenarioResult]]) -> str:
    payload = {adapter: [result_to_dict(r) for r in results]
               for adapter, results in results_by_adapter.items()}
    return json.dumps(payload, indent=2)
