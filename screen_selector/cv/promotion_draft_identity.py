"""Canonical target constructor allocations in exact reviewed CV drafts."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from uuid import UUID
from typing import Any, Mapping

def with_reviewed_constructor_fields(fresh: Any, approved: Any) -> Any:
    """Retain allocations from the canonical target draft's construction.

    ScreenElement allocates UUID4; ImagePrimitiveFeature allocates timezone-aware
    construction timestamps. Approval owns those exact values. Every other field,
    including nested evidence/review timestamps, must match the owner validation.
    """
    if not isinstance(fresh, Mapping) or not isinstance(approved, Mapping):
        return fresh
    result = deepcopy(dict(fresh))
    current = result.get("operations")
    reviewed = approved.get("operations")
    if not isinstance(current, list) or not isinstance(reviewed, list) or len(current) != len(reviewed):
        return result
    for operation, frozen in zip(current, reviewed):
        if not isinstance(operation, Mapping) or not isinstance(frozen, Mapping):
            continue
        if operation.get("target_kind") not in {"element", "feature"} or (
                operation.get("target_kind") != frozen.get("target_kind")):
            continue
        payload, identity = operation.get("payload"), frozen.get("payload")
        if not isinstance(payload, dict) or not isinstance(identity, Mapping):
            continue
        if operation["target_kind"] == "element":
            if not (_uuid4(payload.get("uuid_val")) and _uuid4(identity.get("uuid_val"))):
                raise ValueError("Invalid canonical element constructor UUID4")
            payload["uuid_val"] = identity["uuid_val"]
        if operation["target_kind"] == "feature":
            if not all(_aware_timestamp(source.get(key)) for source in (payload, identity)
                       for key in ("created_at", "updated_at")):
                raise ValueError("Invalid canonical feature constructor timestamps")
            for key in ("created_at", "updated_at"):
                payload[key] = identity[key]
    return result


def require_draft_of_current_candidate(draft: Any, current: Any, *, label: str) -> None:
    """Refuse a promotion draft that the current candidate no longer produces.

    ``current`` is the owner's fresh projection of the same candidate and review.
    Matching ids are not enough: a candidate keeps its id when its geometry or
    properties change. Compared as JSON text because ``True == 1`` in Python.
    """
    message = f"{label} promotion patch does not match the current candidate; prepare it again."
    try:
        matches = _json_text(with_reviewed_constructor_fields(current, draft)) == _json_text(draft)
    except (TypeError, ValueError) as exc:
        raise ValueError(message) from exc
    if not matches:
        raise ValueError(message)


def _json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _uuid4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return UUID(value).version == 4
    except ValueError:
        return False


def _aware_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.tzinfo is not None and parsed.utcoffset() is not None
    except ValueError:
        return False
