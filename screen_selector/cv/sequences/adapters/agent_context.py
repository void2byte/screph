"""Bounded Sequence projection for the existing CV agent context."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import hashlib
import json
from typing import Any

from ..contracts import (
    SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION,
    SequenceActiveInput,
    SequenceAgentContextSnapshot,
    SequenceFramePairRef,
    SequenceInputRef,
    SequenceMethodCardSnapshot,
    SequenceOutputPresentation,
    SequencePresentationStatus,
    SequenceResultInventory,
    SequenceResultPresentation,
    SequenceRunComparison,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceSampleComparison,
    SequenceSelection,
    SequenceTaskProfileSnapshot,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
    SequenceWorkspaceSnapshot,
)


_MAX_ITEMS = 8
_MAX_COLUMNS = 12
_MAX_ACTIVE_ROWS = 4
_MAX_TEXT = 192
_MAX_REF = 256


class SequenceAgentContextAdapter:
    """Project an in-memory workspace snapshot without reading result storage."""

    def __init__(
        self,
        snapshot_provider: Callable[[], SequenceWorkspaceSnapshot],
        *,
        active_provider: Callable[[], bool] | None = None,
    ) -> None:
        if not callable(snapshot_provider):
            raise TypeError("snapshot_provider must be callable.")
        if active_provider is not None and not callable(active_provider):
            raise TypeError("active_provider must be callable.")
        self._snapshot_provider = snapshot_provider
        self._active_provider = active_provider or (lambda: True)

    def build_snapshot(self) -> SequenceAgentContextSnapshot:
        try:
            active = bool(self._active_provider())
        except Exception:
            return _context_result(
                active=True,
                available=False,
                status="failed",
                issue_codes=(
                    "sequence_agent_workspace_state_failed",
                ),
                message="Sequence workspace activation state is unavailable.",
            )
        if not active:
            return _context_result(
                active=False,
                available=False,
                status="inactive",
                message="Sequence workspace is not active.",
            )
        try:
            snapshot = self._snapshot_provider()
        except Exception:
            return _context_result(
                active=True,
                available=False,
                status="failed",
                issue_codes=("sequence_agent_snapshot_failed",),
                message="Sequence workspace snapshot is unavailable.",
            )
        if not isinstance(snapshot, SequenceWorkspaceSnapshot):
            return _context_result(
                active=True,
                available=False,
                status="failed",
                issue_codes=("sequence_agent_snapshot_invalid",),
                message="Sequence workspace returned an invalid snapshot.",
            )
        try:
            return _project_snapshot(snapshot)
        except Exception:
            return _context_result(
                active=True,
                available=False,
                status="failed",
                context_digest=snapshot.context.digest,
                issue_codes=("sequence_agent_projection_failed",),
                message="Sequence agent projection failed closed.",
            )


def _project_snapshot(
    snapshot: SequenceWorkspaceSnapshot,
) -> SequenceAgentContextSnapshot:
    context = snapshot.context
    profile = next(
        (
            item
            for item in snapshot.profiles
            if item.profile_id == snapshot.selected_profile_id
        ),
        None,
    )
    method = next(
        (
            item
            for item in snapshot.methods
            if item.provider_id == snapshot.selected_provider_id
        ),
        None,
    )
    run = next(
        (
            item
            for item in snapshot.runs
            if item.run_id == snapshot.selected_run_id
        ),
        None,
    )
    issues = _context_issues(snapshot, profile, method, run)
    partial = bool(issues)
    payload = {
        "input": _active_input_payload(snapshot.active_input),
        "presentation": _presentation_payload(snapshot.presentation),
        "selection": _selection_payload(snapshot.selection),
        "profile": _profile_payload(profile),
        "method": _method_payload(method),
        "run": _run_payload(run, snapshot.selected_run_detail),
        "comparison": _comparison_payload(
            snapshot.comparison,
            snapshot.sample_comparison,
        ),
        "inventory": _inventory_payload(snapshot.result_inventory),
        "project": {
            "project_ref": _ref(context.project_ref),
            "project_revision": context.project_revision,
            "timeline_id": _ref(context.timeline_id),
            "timeline_revision": context.timeline_revision,
            "source_frame_count": context.source_frame_count,
            "source_ready": context.source_ready,
            "source_snapshot_ref": _ref(context.source_snapshot_ref),
            "workspace_context_revision": context.context_revision,
        },
        "scope": (
            {
                "start_frame": context.scope.start_frame,
                "end_frame": context.scope.end_frame,
                "anchor_frame": context.scope.anchor_frame,
                "frame_count": context.scope.frame_count,
            }
            if context.scope is not None
            else {}
        ),
    }
    return _context_result(
        active=True,
        available=True,
        status="partial" if partial else "ready",
        context_digest=context.digest,
        payload=payload,
        issue_codes=issues,
        message=(
            "Bounded Sequence context is partial."
            if partial
            else "Bounded Sequence context is ready."
        ),
    )


def _context_issues(
    snapshot: SequenceWorkspaceSnapshot,
    profile: SequenceTaskProfileSnapshot | None,
    method: SequenceMethodCardSnapshot | None,
    run: SequenceRunRow | None,
) -> tuple[str, ...]:
    issues: list[str] = []
    context = snapshot.context
    if not context.source_ready:
        issues.append("sequence_agent_source_unavailable")
    active_input = snapshot.active_input
    if active_input is None:
        issues.append("sequence_agent_input_unavailable")
    else:
        issues.extend(active_input.issue_codes)
        if not active_input.complete:
            issues.append("sequence_agent_input_incomplete")
    if profile is None:
        issues.append("sequence_agent_profile_unavailable")
    if method is None:
        issues.append("sequence_agent_method_unselected")
    else:
        issues.extend(method.capability_issue_codes)
        if not method.available:
            issues.append("sequence_agent_method_unavailable")
        if method.capability_ready is False:
            issues.append("sequence_agent_preflight_unavailable")
    if run is not None and run.stale:
        issues.append("sequence_agent_run_stale")
    presentation = snapshot.presentation
    if presentation is not None:
        if presentation.status in {
            SequencePresentationStatus.IDLE,
            SequencePresentationStatus.LOADING,
            SequencePresentationStatus.PARTIAL,
            SequencePresentationStatus.STALE,
        }:
            issues.append(
                f"sequence_agent_presentation_"
                f"{presentation.status.value}"
            )
        elif presentation.status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
        }:
            issues.append(
                f"sequence_agent_presentation_"
                f"{presentation.status.value}"
            )
        output = presentation.output_presentation
        if output is not None:
            if output.status in {
                SequencePresentationStatus.IDLE,
                SequencePresentationStatus.LOADING,
                SequencePresentationStatus.PARTIAL,
            }:
                issues.append(
                    f"sequence_agent_output_{output.status.value}"
                )
            issues.extend(output.issue_codes)
    if snapshot.comparison is not None:
        issues.extend(snapshot.comparison.issue_codes)
    if snapshot.sample_comparison is not None:
        issues.extend(snapshot.sample_comparison.issue_codes)
    return tuple(
        dict.fromkeys(
            _text(item, _MAX_TEXT)
            for item in issues
            if str(item or "").strip()
        )
    )[:32]


def _profile_payload(
    profile: SequenceTaskProfileSnapshot | None,
) -> dict[str, Any]:
    if profile is None:
        return {"available": False}
    return {
        "available": True,
        "profile_id": _ref(profile.profile_id),
        "profile_version": _ref(profile.profile_version),
        "display_name": _text(profile.display_name, _MAX_TEXT),
        "input_patterns": [
            item.value
            for item in profile.input_patterns[:_MAX_ITEMS]
        ],
        "input_capabilities": [
            {
                "pattern": item.input_pattern.value,
                "available": item.available,
                "issue_code": _ref(item.issue_code),
                "owner": _ref(item.owner),
                "reason": _text(item.reason, _MAX_TEXT),
            }
            for item in profile.input_capabilities[:_MAX_ITEMS]
        ],
        "inventory_kind": _text(
            profile.inventory_kind,
            _MAX_TEXT,
        ),
        "inspector_sections": _items(
            profile.inspector_sections,
        ),
        "timeline_lanes": _items(profile.timeline_lanes),
        "canonical_mapping_available": (
            profile.canonical_mapping_available
        ),
    }


def _active_input_payload(
    active_input: SequenceActiveInput | None,
) -> dict[str, Any]:
    if active_input is None:
        return {"available": False}
    return {
        "available": True,
        "pattern": active_input.input_pattern.value,
        "kind": active_input.kind,
        "complete": active_input.complete,
        "summary": _text(active_input.summary, _MAX_TEXT),
        "reference": _input_ref_payload(active_input.input_ref),
        "minimum_samples": active_input.policy.minimum_samples,
        "anchor_role": active_input.policy.anchor_role.value,
        "boundary_policy": active_input.policy.boundary_policy.value,
        "previous_anchor_frame": active_input.previous_anchor_frame,
        "next_anchor_frame": active_input.next_anchor_frame,
        "issue_codes": _items(active_input.issue_codes),
    }


def _input_ref_payload(
    input_ref: SequenceInputRef | None,
) -> dict[str, Any]:
    if isinstance(input_ref, SequenceFramePairRef):
        return {
            "kind": "pair",
            "start_frame": input_ref.reference.timeline_frame_index,
            "end_frame": input_ref.target.timeline_frame_index,
            "anchor_frame": input_ref.anchor.timeline_frame_index,
            "anchor_role": input_ref.anchor_role.value,
            "delta_frames": input_ref.delta_frames,
        }
    if isinstance(input_ref, SequenceWindowRef):
        return {
            "kind": "window",
            "start_frame": input_ref.first.timeline_frame_index,
            "end_frame": input_ref.last.timeline_frame_index,
            "anchor_frame": input_ref.anchor.timeline_frame_index,
            "requested_start_frame": input_ref.requested_start_frame,
            "requested_end_frame": input_ref.requested_end_frame,
            "frame_count": input_ref.frame_count,
            "clipped": input_ref.clipped,
        }
    if isinstance(input_ref, SequenceTimelineSampleRef):
        frame = input_ref.timeline_frame_index
        return {
            "kind": "sample",
            "start_frame": frame,
            "end_frame": frame,
            "anchor_frame": frame,
        }
    return {}


def _method_payload(
    method: SequenceMethodCardSnapshot | None,
) -> dict[str, Any]:
    if method is None:
        return {"available": False}
    return {
        "available": method.available,
        "provider_id": _ref(method.provider_id),
        "method_id": _ref(method.method_id),
        "display_name": _text(method.display_name, _MAX_TEXT),
        "input_pattern": method.input_pattern.value,
        "output_kinds": _items(method.output_kinds),
        "algorithm_id": _ref(method.algorithm_id),
        "implementation_id": _ref(method.implementation_id),
        "authoring_revision": method.authoring_revision,
        "parameter_revision": method.parameter_revision,
        "authoring_context_digest": _ref(
            method.authoring_context_digest
        ),
        "recipe_digest": _ref(method.recipe_digest),
        "compiled_plan_digest": _ref(method.compiled_plan_digest),
        "capability_ready": method.capability_ready,
        "capability_issue_codes": _items(
            method.capability_issue_codes
        ),
        "default_execution_supported": (
            method.default_execution_supported
        ),
        "default_execution_issue_codes": _items(
            method.default_execution_issue_codes
        ),
        "output_schemas": [
            {
                "output_kind": _ref(schema.output_kind),
                "schema_version": _ref(schema.schema_version),
                "alignment": schema.alignment.value,
                "presentations": [
                    item.value
                    for item in schema.presentation_kinds[:_MAX_ITEMS]
                ],
                "preferred_presentation": (
                    schema.preferred_presentation.value
                ),
                "coordinate_space": _ref(schema.coordinate_space),
                "clock_domain": _ref(schema.clock_domain),
                "field_count": len(schema.fields),
                "units": list(
                    dict.fromkeys(
                        _text(field.unit, _MAX_TEXT)
                        for field in schema.fields
                        if str(field.unit or "").strip()
                    )
                )[:_MAX_ITEMS],
            }
            for schema in method.output_schemas[:_MAX_ITEMS]
        ],
    }


def _run_payload(
    row: SequenceRunRow | None,
    detail: SequenceRunDetail | None,
) -> dict[str, Any]:
    if row is None and detail is None:
        return {"available": False}
    payload: dict[str, Any] = {
        "available": True,
        "run_id": _ref(
            detail.run_id if detail is not None else row.run_id
        ),
        "processor_id": _ref(
            detail.processor_id if detail is not None else row.processor_id
        ),
        "status": _text(
            detail.status
            if detail is not None and detail.status
            else row.status
            if row is not None
            else "",
            _MAX_TEXT,
        ),
        "stale": bool(
            (detail is not None and detail.stale)
            or (row is not None and row.stale)
        ),
    }
    if row is not None:
        payload.update(
            {
                "requested_count": row.requested_count,
                "visited_count": row.visited_count,
                "issue_count": row.issue_count,
                "stale_reason": _text(row.stale_reason, _MAX_TEXT),
            }
        )
    if detail is not None:
        payload.update(
            {
                "input_snapshot_hash": _ref(
                    detail.input_snapshot_hash
                ),
                "config_hash": _ref(detail.config_hash),
                "recipe_hash": _ref(detail.recipe_hash),
                "execution_scope": _text(
                    detail.execution_scope,
                    _MAX_TEXT,
                ),
                "parameter_revision": detail.parameter_revision,
                "implementation_id": _ref(
                    detail.implementation_id
                ),
                "runtime_id": _ref(detail.runtime_id),
                "authored_recipe_digest": _ref(
                    detail.authored_recipe_digest
                ),
                "compiled_plan_digest": _ref(
                    detail.compiled_plan_digest
                ),
                "capability_ready": detail.capability_ready,
            }
        )
    return payload


def _selection_payload(
    selection: SequenceSelection | None,
) -> dict[str, Any]:
    if selection is None:
        return {"available": False}
    return {
        "available": True,
        "revision": selection.revision,
        "focused_kind": selection.focused_kind,
        "run_id": _ref(selection.run_id),
        "timeline_frame_index": selection.timeline_frame_index,
        "sequence_number": selection.sequence_number,
        "observation_ref": _ref(selection.observation_ref),
        "output_kind": _ref(selection.output_kind),
        "entity_ref": _ref(selection.entity_ref),
        "issue_code": _text(selection.issue_code, _MAX_TEXT),
        "input": _input_ref_payload(selection.input_ref),
    }


def _presentation_payload(
    presentation: SequenceResultPresentation | None,
) -> dict[str, Any]:
    if presentation is None:
        return {"available": False}
    output = presentation.output_presentation
    return {
        "available": True,
        "run_id": _ref(presentation.run_id),
        "status": presentation.status.value,
        "run_status": _text(presentation.run_status, _MAX_TEXT),
        "viewport_start": presentation.viewport_start,
        "viewport_end": presentation.viewport_end,
        "anchor_frame": presentation.anchor_frame,
        "downsampled": presentation.downsampled,
        "viewport_clipped": presentation.viewport_clipped,
        "timeline_sample_count": len(presentation.timeline_points),
        "active_sample_count": len(presentation.active_samples),
        "active_observation_count": len(
            presentation.active_observations
        ),
        "output": _output_payload(output),
    }


def _output_payload(
    output: SequenceOutputPresentation | None,
) -> dict[str, Any]:
    if output is None:
        return {"available": False}
    columns = output.columns[:_MAX_COLUMNS]
    return {
        "available": True,
        "status": output.status.value,
        "view_kind": output.view_kind.value,
        "output_kind": _ref(output.output_kind),
        "schema_version": _ref(output.schema_version),
        "alignment": _text(output.alignment, _MAX_TEXT),
        "coordinate_space": _ref(output.coordinate_space),
        "clock_domain": _ref(output.clock_domain),
        "input_kind": _text(output.input_kind, _MAX_TEXT),
        "input_start_frame": output.input_start_frame,
        "input_end_frame": output.input_end_frame,
        "anchor_frame": output.anchor_frame,
        "columns": [
            {
                "path": _ref(column.path),
                "label": _text(column.label, _MAX_TEXT),
                "value_kind": _text(column.value_kind, _MAX_TEXT),
                "unit": _text(column.unit, _MAX_TEXT),
            }
            for column in columns
        ],
        "active_rows": [
            {
                "timeline_frame_index": row.timeline_frame_index,
                "sequence_number": row.sequence_number,
                "selected": row.selected,
                "empty": row.empty,
                "values": {
                    column.path: _scalar(value)
                    for column, value in zip(
                        columns,
                        row.values[: len(columns)],
                        strict=True,
                    )
                },
            }
            for row in output.rows[:_MAX_ACTIVE_ROWS]
        ],
        "series_count": len(output.series),
        "trajectory_point_count": len(output.trajectory_points),
        "trajectory_gap_count": len(output.trajectory_gap_frames),
        "trajectory_kind": _text(
            output.trajectory_kind,
            _MAX_TEXT,
        ),
        "calibration_required": output.calibration_required,
        "calibration_ref": _ref(output.calibration_ref),
        "transform_2d": _transform_payload(output),
        "pose_3d": _pose_payload(output),
        "issue_codes": _items(output.issue_codes),
    }


def _transform_payload(
    output: SequenceOutputPresentation,
) -> dict[str, Any]:
    transform = output.transform_2d
    if transform is None:
        return {
            "expected": output.transform_2d_expected,
            "available": False,
        }
    return {
        "expected": output.transform_2d_expected,
        "available": True,
        "frame": transform.timeline_frame_index,
        "model": _text(transform.model, _MAX_TEXT),
        "direction": _text(transform.direction, _MAX_TEXT),
        "source_space": _ref(transform.source_space),
        "target_space": _ref(transform.target_space),
        "unit": _text(transform.translation_unit, _MAX_TEXT),
        "translation_x": transform.translation_x,
        "translation_y": transform.translation_y,
        "rotation_radians": transform.rotation_radians,
        "scale": transform.scale,
        "valid": transform.valid,
        "inlier_count": transform.inlier_count,
        "sample_count": transform.sample_count,
        "residual": transform.residual,
    }


def _pose_payload(
    output: SequenceOutputPresentation,
) -> dict[str, Any]:
    pose = output.pose_3d
    if pose is None:
        return {
            "expected": output.pose_3d_expected,
            "available": False,
        }
    return {
        "expected": output.pose_3d_expected,
        "available": True,
        "frame": pose.timeline_frame_index,
        "pose_kind": _text(pose.pose_kind, _MAX_TEXT),
        "direction": _text(pose.direction, _MAX_TEXT),
        "source_space": _ref(pose.source_space),
        "target_space": _ref(pose.target_space),
        "translation_unit": _text(
            pose.translation_unit,
            _MAX_TEXT,
        ),
        "scale_status": _text(pose.scale_status, _MAX_TEXT),
        "calibration_ref": _ref(pose.calibration_ref),
        "translation": [
            pose.translation_x,
            pose.translation_y,
            pose.translation_z,
        ],
        "valid": pose.valid,
        "inlier_count": pose.inlier_count,
        "sample_count": pose.sample_count,
        "residual": pose.residual,
    }


def _comparison_payload(
    comparison: SequenceRunComparison | None,
    sample: SequenceSampleComparison | None,
) -> dict[str, Any]:
    if comparison is None:
        return {"available": False}
    result = {
        "available": True,
        "classification": comparison.classification,
        "status": comparison.status.value,
        "baseline_run_id": _ref(comparison.baseline_ref.run_id),
        "candidate_run_id": _ref(comparison.candidate_run_id),
        "input_compatible": comparison.input_compatible,
        "baseline_status": _text(
            comparison.baseline_status,
            _MAX_TEXT,
        ),
        "candidate_status": _text(
            comparison.candidate_status,
            _MAX_TEXT,
        ),
        "issue_codes": _items(comparison.issue_codes),
        "outputs": [
            {
                "output_kind": _ref(row.output_kind),
                "status": row.status.value,
                "schema_compatible": row.schema_compatible,
                "observation_delta": row.observation_delta,
                "empty_delta": row.empty_delta,
                "entity_delta": row.entity_delta,
                "mean_confidence_delta": row.mean_confidence_delta,
                "issue_codes": _items(row.issue_codes),
            }
            for row in comparison.output_rows[:_MAX_ITEMS]
        ],
        "sample": _sample_comparison_payload(sample),
    }
    return result


def _sample_comparison_payload(
    sample: SequenceSampleComparison | None,
) -> dict[str, Any]:
    if sample is None:
        return {"available": False}
    return {
        "available": True,
        "classification": sample.classification,
        "status": sample.status.value,
        "output_kind": _ref(sample.output_kind),
        "view_kind": sample.view_kind.value,
        "input_kind": _text(sample.input_kind, _MAX_TEXT),
        "input_start_frame": sample.input_start_frame,
        "input_end_frame": sample.input_end_frame,
        "anchor_frame": sample.anchor_frame,
        "values": [
            {
                "path": _ref(value.column.path),
                "label": _text(value.column.label, _MAX_TEXT),
                "unit": _text(value.column.unit, _MAX_TEXT),
                "baseline": _scalar(value.baseline_value),
                "candidate": _scalar(value.candidate_value),
                "delta": _scalar(value.delta),
                "changed": value.changed,
            }
            for value in sample.values[:_MAX_COLUMNS]
        ],
        "delta_series": [
            {
                "path": _ref(series.path),
                "label": _text(series.label, _MAX_TEXT),
                "unit": _text(series.unit, _MAX_TEXT),
                "point_count": len(series.points),
            }
            for series in sample.delta_series[:_MAX_ITEMS]
        ],
        "issue_codes": _items(sample.issue_codes),
    }


def _inventory_payload(
    inventory: SequenceResultInventory | None,
) -> dict[str, Any]:
    if inventory is None:
        return {"available": False}
    return {
        "available": True,
        "run_id": _ref(inventory.run_id),
        "output_total_count": inventory.output_total_count,
        "entity_total_count": inventory.entity_total_count,
        "issue_total_count": inventory.issue_total_count,
        "loaded_output_count": len(inventory.output_channels),
        "loaded_entity_count": len(inventory.entities),
        "loaded_issue_count": len(inventory.issues),
        "outputs": [
            {
                "output_kind": _ref(row.output_kind),
                "observation_count": row.observation_count,
                "empty_count": row.empty_count,
                "entity_count": row.entity_count,
            }
            for row in inventory.output_channels[:_MAX_ITEMS]
        ],
        "issues": [
            {
                "code": _text(row.code, _MAX_TEXT),
                "severity": _text(row.severity, _MAX_TEXT),
                "occurrence_count": row.occurrence_count,
                "unscoped_count": row.unscoped_count,
            }
            for row in inventory.issues[:_MAX_ITEMS]
        ],
    }


def _context_result(
    *,
    active: bool,
    available: bool,
    status: str,
    context_digest: str = "",
    payload: Mapping[str, Any] | None = None,
    issue_codes: tuple[str, ...] = (),
    message: str = "",
) -> SequenceAgentContextSnapshot:
    normalized_payload = dict(payload or {})
    base = {
        "schema_version": SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION,
        "active": bool(active),
        "available": bool(available),
        "status": str(status or ""),
        "context_digest": _ref(context_digest),
        "issue_codes": list(_items(issue_codes, limit=32)),
        "message": _text(message, 512),
        **normalized_payload,
    }
    canonical = json.dumps(
        base,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    revision = "sha256:" + hashlib.sha256(canonical).hexdigest()
    return SequenceAgentContextSnapshot(
        active=bool(active),
        available=bool(available),
        status=str(status or ""),
        context_revision=revision,
        context_digest=_ref(context_digest),
        payload=normalized_payload,
        issue_codes=tuple(_items(issue_codes, limit=32)),
        message=_text(message, 512),
    )


def _items(
    values: Any,
    *,
    limit: int = _MAX_ITEMS,
) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            _text(item, _MAX_TEXT)
            for item in tuple(values or ())
            if str(item or "").strip()
        )
    )[: max(0, int(limit))]


def _scalar(value: Any) -> Any:
    if isinstance(value, str):
        return _text(value, _MAX_TEXT)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _text(value, _MAX_TEXT)


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[: max(0, int(limit))]


def _ref(value: Any) -> str:
    text = _text(value, _MAX_REF)
    if not text:
        return ""
    normalized = text.replace("\\", "/")
    lowered = normalized.lower()
    parts = tuple(
        part for part in normalized.split("/") if part
    )
    absolute_or_traversal = bool(
        normalized.startswith("/")
        or lowered.startswith("file:")
        or (
            len(normalized) >= 3
            and normalized[0].isalpha()
            and normalized[1] == ":"
            and normalized[2] == "/"
        )
        or any(part == ".." for part in parts)
    )
    if not absolute_or_traversal:
        return text
    return (
        "sha256:"
        + hashlib.sha256(
            str(value or "").encode("utf-8")
        ).hexdigest()
    )


__all__ = ["SequenceAgentContextAdapter"]
