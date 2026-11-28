"""Field reports (M-05, rule 6).

Rule 6: after a confirmed "road blocked" report the edge is treated as closed from the
moment of the report and the nodes are recomputed. A report that the operator has not
confirmed, or whose Galileo signature did not verify, must not change anyone's route. That
is what the spoofed report in the demo tests.
"""

from __future__ import annotations

import json
from pathlib import Path

TRUST_ORDER = {"low": 0, "medium": 1, "high": 2}
OSNMA_REJECTED = "failed"


def load_report(path: Path | str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_reports(directory: Path | str) -> list[dict]:
    return [load_report(p) for p in sorted(Path(directory).glob("*.json"))]


def is_actionable(
    report: dict,
    require_operator_confirmation: bool = True,
    min_trust: str = "high",
) -> tuple[bool, str]:
    """Whether a report may change the plan, and why not if it may not."""
    if min_trust not in TRUST_ORDER:
        raise ValueError(f"unknown trust level {min_trust!r}")
    if report.get("osnma_status") == OSNMA_REJECTED:
        return False, "the Galileo signature did not verify"
    if require_operator_confirmation and not report.get("confirmed_by_operator", False):
        return False, "the operator has not confirmed the report"
    trust = report.get("trust")
    if trust not in TRUST_ORDER:
        return False, f"trust level {trust!r} is not one of low, medium, high"
    if TRUST_ORDER[trust] < TRUST_ORDER[min_trust]:
        return False, f"trust {trust} is below the required {min_trust}"
    if not report.get("edge_id"):
        return False, "the report does not say which edge is blocked"
    return True, ""


def blocked_edges(
    reports: list[dict],
    edge_index: dict[str, int],
    require_operator_confirmation: bool = True,
    min_trust: str = "high",
) -> tuple[dict[int, float], list[dict]]:
    """Edges to close and the decision taken on every report.

    `reported_at_s` is seconds from the start of the breach, the same clock as everything
    else in the module. The log is returned so the operator screen can show why a report
    did or did not change the routes.
    """
    blocked: dict[int, float] = {}
    log = []
    for report in reports:
        ok, reason = is_actionable(report, require_operator_confirmation, min_trust)
        edge_id = report.get("edge_id")
        entry = {
            "report_id": report.get("report_id"),
            "edge_id": edge_id,
            "applied": False,
            "reason": reason,
            "osnma_status": report.get("osnma_status"),
            "trust": report.get("trust"),
        }
        if ok and edge_id not in edge_index:
            ok, entry["reason"] = False, f"edge {edge_id!r} is not in the road graph"
        if ok:
            at = report.get("reported_at_s", report.get("reported_at"))
            if not isinstance(at, (int, float)):
                entry["reason"] = (
                    "reported_at_s is missing. An absolute timestamp has to be converted to "
                    "seconds from the breach before it reaches this module"
                )
            else:
                k = edge_index[edge_id]
                blocked[k] = min(float(at), blocked.get(k, float("inf")))
                entry["applied"] = True
                entry["reported_at_s"] = float(at)
        log.append(entry)
    return blocked, log
