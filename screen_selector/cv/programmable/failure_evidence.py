"""Bounded authored-code diagnostics projected from actual CV owner evidence.

Worker diagnostics never issue step identities. Host consumers add those only
from the executed frame/trace, without exposing arbitrary issue details.
"""
from __future__ import annotations

from collections.abc import Mapping

from .wire import WireError, validate_failure_diagnostics


def validate_code_failures(values: object) -> list[dict]:
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for value in values[:16]:
        if (not isinstance(value, Mapping) or set(value) != {"step_id", "scope", "diagnostics"}
                or not isinstance(value["scope"], str) or value["scope"] not in {"step", "method"}):
            continue
        step_id = value["step_id"]
        if (not isinstance(step_id, str) or len(step_id) > 128
                or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-" for char in step_id)
                or (value["scope"] == "method" and step_id)):
            continue
        try:
            diagnostics = validate_failure_diagnostics(value["diagnostics"])
        except WireError:
            continue
        if diagnostics:
            result.append({"step_id": step_id, "scope": value["scope"], "diagnostics": diagnostics})
    return result


def project_issue_code_failures(issues: object, *, step_id="", scope="method") -> list[dict]:
    if not isinstance(issues, (list, tuple)):
        return []
    return validate_code_failures([
        {"step_id": step_id, "scope": scope, "diagnostics": row["details"].get("code_failure")} for row in issues[:16]
        if isinstance(row, Mapping) and row.get("code") == "execution_error"
        and isinstance(row.get("details"), Mapping)
    ])


def project_trace_code_failures(rows: object) -> list[dict]:
    if not isinstance(rows, (list, tuple)):
        return []
    result = []
    for row in rows[-64:]:
        if isinstance(row, Mapping):
            result.extend(project_issue_code_failures(row.get("issues"), step_id=row.get("id", ""), scope="step"))
        if len(result) >= 16:
            break
    return result[:16]


def project_frame_code_failures(frame: object) -> list[dict]:
    metrics = getattr(frame, "metrics", None)
    rows = metrics.get("pipeline_steps") if isinstance(metrics, Mapping) else None
    if rows:
        return project_trace_code_failures(rows)
    return project_issue_code_failures(getattr(frame, "issue_data", lambda: [])())
