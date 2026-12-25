from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class GraphValidationFinding:
    key: str
    severity: str
    title: str
    message: str
    target_type: str = "graph"
    target_id: str = ""


_SEVERITY_ORDER = {
    "blocker": 0,
    "warning": 1,
    "note": 2,
}


def build_validation_findings(report) -> list[GraphValidationFinding]:
    node_reports = dict(getattr(report, "node_reports", {}) or {})
    ordered_node_ids = [
        str(item or "").strip()
        for item in (getattr(report, "ordered_node_ids", []) or [])
        if str(item or "").strip()
    ]
    node_order = {node_id: index for index, node_id in enumerate(ordered_node_ids)}
    findings: list[tuple[int, int, int, GraphValidationFinding]] = []

    def _append(
        *,
        severity: str,
        title: str,
        message: str,
        target_type: str,
        target_id: str,
        sort_index: int,
        local_index: int,
    ) -> None:
        normalized_severity = str(severity or "warning").strip().lower() or "warning"
        finding = GraphValidationFinding(
            key=f"{normalized_severity}:{target_type}:{target_id}:{local_index}:{message}",
            severity=normalized_severity,
            title=str(title or "").strip() or ("Graph" if target_type == "graph" else "Node"),
            message=str(message or "").strip(),
            target_type=str(target_type or "graph").strip() or "graph",
            target_id=str(target_id or "").strip(),
        )
        findings.append(
            (
                _SEVERITY_ORDER.get(normalized_severity, 99),
                int(sort_index),
                int(local_index),
                finding,
            )
        )

    for local_index, message in enumerate(list(getattr(report, "issues", []) or []), start=1):
        _append(
            severity="blocker",
            title="Graph",
            message=message,
            target_type="graph",
            target_id="",
            sort_index=-1,
            local_index=local_index,
        )
    for local_index, message in enumerate(list(getattr(report, "warnings", []) or []), start=1):
        _append(
            severity="warning",
            title="Graph",
            message=message,
            target_type="graph",
            target_id="",
            sort_index=-1,
            local_index=local_index,
        )
    for local_index, message in enumerate(list(getattr(report, "notes", []) or []), start=1):
        _append(
            severity="note",
            title="Graph",
            message=message,
            target_type="graph",
            target_id="",
            sort_index=-1,
            local_index=local_index,
        )

    for node_id, node_report in node_reports.items():
        normalized_node_id = str(node_id or "").strip()
        if not normalized_node_id:
            continue
        node_title = str(getattr(node_report, "title", "") or getattr(node_report, "node_type", "") or normalized_node_id)
        sort_index = node_order.get(normalized_node_id, len(node_order) + 1)
        offset = 0
        for local_index, message in enumerate(list(getattr(node_report, "issues", []) or []), start=1):
            _append(
                severity="blocker",
                title=node_title,
                message=message,
                target_type="node",
                target_id=normalized_node_id,
                sort_index=sort_index,
                local_index=offset + local_index,
            )
        offset += len(list(getattr(node_report, "issues", []) or []))
        for local_index, message in enumerate(list(getattr(node_report, "warnings", []) or []), start=1):
            _append(
                severity="warning",
                title=node_title,
                message=message,
                target_type="node",
                target_id=normalized_node_id,
                sort_index=sort_index,
                local_index=offset + local_index,
            )
        offset += len(list(getattr(node_report, "warnings", []) or []))
        for local_index, message in enumerate(list(getattr(node_report, "notes", []) or []), start=1):
            _append(
                severity="note",
                title=node_title,
                message=message,
                target_type="node",
                target_id=normalized_node_id,
                sort_index=sort_index,
                local_index=offset + local_index,
            )
    return [finding for *_meta, finding in sorted(findings, key=lambda item: (item[0], item[1], item[2]))]


def count_validation_findings(findings: Iterable[GraphValidationFinding], severity: str) -> int:
    normalized = str(severity or "").strip().lower()
    return sum(1 for item in findings if str(getattr(item, "severity", "")).strip().lower() == normalized)


def find_next_validation_finding(
    findings: Iterable[GraphValidationFinding],
    *,
    current_key: str | None,
    severity: str,
) -> GraphValidationFinding | None:
    normalized = str(severity or "").strip().lower()
    ordered = [
        item
        for item in findings
        if str(getattr(item, "severity", "")).strip().lower() == normalized
    ]
    if not ordered:
        return None
    start_index = -1
    if current_key:
        for index, item in enumerate(ordered):
            if str(getattr(item, "key", "")).strip() == str(current_key).strip():
                start_index = index
                break
    next_index = start_index + 1
    if 0 <= next_index < len(ordered):
        return ordered[next_index]
    if start_index < 0:
        return ordered[0]
    return None
