from __future__ import annotations

from typing import Any


FEATURE_OPERATION_HISTORY_LIMIT = 100
FEATURE_OPERATION_HISTORY_EXPORT_LIMIT = 20
_ALLOWED_STATUSES = {"ok", "blocked", "partial", "failed"}
_ALLOWED_SUBJECT_KINDS = {"feature", "feature_match"}


def compact_feature_operation_history(
    history: Any,
    *,
    limit: int = FEATURE_OPERATION_HISTORY_EXPORT_LIMIT,
) -> list[dict[str, object]]:
    if not isinstance(history, list):
        return []
    compacted: list[dict[str, object]] = []
    for raw_entry in history:
        if not isinstance(raw_entry, dict):
            continue
        operation = str(raw_entry.get("operation") or "").strip()
        subject_kind = str(raw_entry.get("subject_kind") or "").strip()
        status = str(raw_entry.get("status") or "").strip()
        recorded_at = str(raw_entry.get("recorded_at") or "").strip()
        if (
            not operation
            or subject_kind not in _ALLOWED_SUBJECT_KINDS
            or status not in _ALLOWED_STATUSES
            or not recorded_at
        ):
            continue
        compacted.append(
            {
                "operation": operation,
                "subject_kind": subject_kind,
                "subject_id": str(raw_entry.get("subject_id") or ""),
                "ok": bool(raw_entry.get("ok")),
                "status": status,
                "removed_relation_ids": _string_list(
                    raw_entry.get("removed_relation_ids")
                ),
                "removed_match_ids": _string_list(
                    raw_entry.get("removed_match_ids")
                ),
                "error": str(raw_entry.get("error") or ""),
                "recorded_at": recorded_at,
            }
        )
    resolved_limit = max(1, min(FEATURE_OPERATION_HISTORY_LIMIT, int(limit)))
    return compacted[-resolved_limit:]


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item or "").strip()]
