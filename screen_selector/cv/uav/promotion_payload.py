"""Read-only comparison of a pending UAV operation with freshly reviewed intent.

This is not a filesystem resolver, journal lock, or Canvas authorization owner.
Only the three package-link slots may use run-relative/root-relative spellings.
Allocation UUIDs and feature construction times are not candidate-derived data;
all other operation fields (including nested review timestamps) are compared.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime
import json
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID


_ERROR = "UAV canonical markup payload does not match current reviewed candidate"


def require_matching_uav_promotion_operations(
    patch: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    run_ref: str = "",
) -> None:
    """Reject a different canonical operation without changing either input.

    ``expected`` must come from the real provider using the current run/review.
    ``run_ref`` comes from that review, never from the untrusted pending patch.
    No suffix/basename matching, filesystem access, or wildcard field removal.
    """
    aliases: set[str] = set()
    if "markup_refs_ref" in expected:
        relative = _package_path(expected["markup_refs_ref"])
        aliases.add(relative)
        if run_ref:
            run_path = PurePosixPath(_package_path(run_ref))
            aliases.add((run_path.parent / relative).as_posix())
    for key in ("schema_version", "apply_contract_schema_version", "cv_mode"):
        if patch.get(key) != expected.get(key):
            raise ValueError(f"{_ERROR}: {key}.")
    actual_operation = _operation_intent(patch, aliases)
    expected_operation = _operation_intent(expected, aliases)
    try:
        # JSON key order is immaterial; booleans are not interchangeable with 0/1.
        actual_json = json.dumps(actual_operation, sort_keys=True, allow_nan=False)
        expected_json = json.dumps(expected_operation, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{_ERROR}: non-JSON or non-finite operation.") from exc
    if actual_json != expected_json:
        raise ValueError(f"{_ERROR}: canonical operations differ.")


def _operation_intent(
    patch: Mapping[str, Any], aliases: set[str],
) -> dict[str, Any]:
    operations = patch.get("operations")
    if not isinstance(operations, list) or len(operations) != 1:
        raise ValueError(f"{_ERROR}: exactly one canonical operation is required.")
    if not isinstance(operations[0], Mapping):
        raise ValueError(f"{_ERROR}: operation must be an object.")
    operation = deepcopy(dict(operations[0]))
    payload = operation.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("properties"), dict):
        raise ValueError(f"{_ERROR}: payload/properties must be objects.")
    properties = payload["properties"]
    slots = ((patch, "markup_refs_ref"), (properties, "markup_refs_ref"),
             (properties, "mode_package_ref"))
    for owner, key in slots:
        if aliases:
            if key not in owner or _package_path(owner[key]) not in aliases:
                raise ValueError(f"{_ERROR}: unverified {key}.")
        elif key in owner:
            raise ValueError(f"{_ERROR}: unexpected {key}.")
    if aliases:
        properties.pop("markup_refs_ref")
        properties.pop("mode_package_ref")

    kind = operation.get("target_kind")
    if kind == "element":
        # ScreenElement allocates uuid4 on every provider reconstruction. It is
        # not the target_ref; UUID collision checks still belong to the owner.
        value = payload.pop("uuid_val", None)
        try:
            if not isinstance(value, str) or UUID(value).version != 4:
                raise ValueError("expected an allocated UUID4")
        except (ValueError, AttributeError) as exc:
            raise ValueError(f"{_ERROR}: invalid allocated uuid_val.") from exc
    elif kind == "feature":
        # ImagePrimitiveFeature uses utc_now_iso default factories. Do not
        # remove properties.review.created_at or any other audit timestamp.
        for key in ("created_at", "updated_at"):
            value = payload.pop(key, None)
            try:
                if not isinstance(value, str) or datetime.fromisoformat(value).utcoffset() is None:
                    raise ValueError("expected a timezone-aware construction time")
            except ValueError as exc:
                raise ValueError(f"{_ERROR}: invalid feature {key}.") from exc
    else:
        raise ValueError(f"{_ERROR}: unsupported UAV target kind.")
    return operation


def _package_path(value: Any) -> str:
    # The current markup-package writer uses a descendant of the run directory.
    # Do not reinterpret traversal/symlink paths or change the general loader.
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{_ERROR}: empty package reference.")
    text = value.strip().replace("\\", "/")
    path = PurePosixPath(text)
    if (path.is_absolute() or ":" in text or "\x00" in text
            or ".." in path.parts or not path.parts):
        raise ValueError(f"{_ERROR}: unsupported package reference.")
    return path.as_posix()
