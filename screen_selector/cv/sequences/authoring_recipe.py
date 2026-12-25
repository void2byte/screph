"""Canonical recipe materialization for the existing CV authoring host."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
)

from .contracts import (
    SEQUENCE_AUTHORING_RECIPE_SCHEMA_VERSION,
    SequenceAuthoringRequest,
    SequenceAuthoringStateSnapshot,
)


def _plain_json(value: Any, *, path: str) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite float.")
        return float(value)
    if isinstance(value, Mapping):
        return {
            str(key): _plain_json(item, path=f"{path}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [
            _plain_json(item, path=f"{path}[]")
            for item in value
        ]
    if isinstance(value, (set, frozenset)):
        normalized = [
            _plain_json(item, path=f"{path}[]")
            for item in value
        ]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    raise TypeError(
        f"{path} contains non-JSON value {type(value).__name__}."
    )


def _canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(
        _plain_json(value, path="recipe"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def temporal_input_snapshot_digest(
    snapshot: TemporalInputSnapshot,
) -> str:
    """Hash frozen source identity without materializing frame pixels."""

    if not isinstance(snapshot, TemporalInputSnapshot):
        raise TypeError("snapshot must be a TemporalInputSnapshot.")
    payload = {
        "snapshot_id": snapshot.snapshot_id,
        "timeline_id": snapshot.timeline_id,
        "timeline_revision": snapshot.timeline_revision,
        "entries": [
            {
                "sequence_number": entry.sequence_number,
                "source_frame_ref": entry.source_frame_ref.to_dict(),
                "timeline_placement": (
                    entry.timeline_placement.to_dict()
                    if entry.timeline_placement is not None
                    else None
                ),
            }
            for entry in snapshot.entries
        ],
    }
    canonical = _canonical_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_sequence_authoring_state(
    request: SequenceAuthoringRequest,
    input_snapshot: TemporalInputSnapshot,
    *,
    authoring_revision: int,
    parameter_revision: int,
    params: Mapping[str, Any],
    capability_plan: Mapping[str, Any],
    input_snapshot_digest: str = "",
    execution_scope: str,
    gap_policy: str,
    direction: str,
    stride: int,
    processing_scale: float,
    pre_roll_frames: int,
    post_roll_frames: int,
    live_drop_policy: str,
    compiled_plan_digest: str = "",
    execution_definition: Mapping[str, Any] | None = None,
) -> SequenceAuthoringStateSnapshot:
    """Build one exact, digest-bound recipe from owner-provided state."""

    if not isinstance(request, SequenceAuthoringRequest):
        raise TypeError("request must be a SequenceAuthoringRequest.")
    if not isinstance(input_snapshot, TemporalInputSnapshot):
        raise TypeError("input_snapshot must be a TemporalInputSnapshot.")
    if input_snapshot.snapshot_id != request.source_snapshot_ref:
        raise ValueError(
            "Frozen snapshot identity does not match the authoring request."
        )
    snapshot_digest = (
        str(input_snapshot_digest or "").strip()
        or temporal_input_snapshot_digest(input_snapshot)
    )
    normalized_capability = _plain_json(
        capability_plan,
        path="capability_plan",
    )
    normalized_definition = _plain_json(
        execution_definition or {},
        path="execution_definition",
    )
    payload = {
        "schema_version": SEQUENCE_AUTHORING_RECIPE_SCHEMA_VERSION,
        "binding": {
            "request_revision": request.request_revision,
            "context_digest": request.context_digest,
            "project_ref": request.project_ref,
            "project_revision": request.project_revision,
            "timeline_id": request.timeline_id,
            "timeline_revision": request.timeline_revision,
        },
        "source": {
            "snapshot_id": input_snapshot.snapshot_id,
            "snapshot_digest": snapshot_digest,
            "frame_count": len(input_snapshot.entries),
        },
        "method": {
            "provider_id": request.provider_id,
            "method_id": request.method_id,
            "input_pattern": request.input_pattern.value,
        },
        "authoring": {
            "revision": int(authoring_revision),
            "parameter_revision": int(parameter_revision),
        },
        "parameters": _plain_json(params, path="parameters"),
        "execution": {
            "scope": str(execution_scope),
            "gap_policy": str(gap_policy),
            "direction": str(direction),
            "stride": int(stride),
            "processing_scale": float(processing_scale),
            "pre_roll_frames": int(pre_roll_frames),
            "post_roll_frames": int(post_roll_frames),
            "live_drop_policy": str(live_drop_policy),
        },
        "capability_plan": normalized_capability,
        "compiled_plan_digest": str(compiled_plan_digest or ""),
        "execution_definition": normalized_definition,
    }
    recipe_json = _canonical_json(payload)
    recipe_digest = hashlib.sha256(
        recipe_json.encode("utf-8")
    ).hexdigest()
    return SequenceAuthoringStateSnapshot(
        request_revision=request.request_revision,
        authoring_revision=int(authoring_revision),
        context_digest=request.context_digest,
        project_ref=request.project_ref,
        project_revision=request.project_revision,
        timeline_id=request.timeline_id,
        timeline_revision=request.timeline_revision,
        source_snapshot_ref=input_snapshot.snapshot_id,
        input_snapshot_digest=snapshot_digest,
        provider_id=request.provider_id,
        method_id=request.method_id,
        input_pattern=request.input_pattern,
        parameter_revision=int(parameter_revision),
        recipe_json=recipe_json,
        recipe_digest=recipe_digest,
        capability_plan=dict(normalized_capability),
        compiled_plan_digest=str(compiled_plan_digest or ""),
        execution_definition=dict(normalized_definition),
    )


__all__ = [
    "build_sequence_authoring_state",
    "temporal_input_snapshot_digest",
]
