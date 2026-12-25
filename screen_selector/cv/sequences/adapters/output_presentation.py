"""Schema-driven bounded table/plot/trajectory projections."""

from __future__ import annotations

import math
from typing import Any, Mapping

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.payload_contracts import (
    CVPayloadEnvelope,
    CVPayloadStatus,
)
from screen_selector.cv.temporal.pose import CameraPoseSE3
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
    project_temporal_event_intervals,
)

from ..contracts import (
    SequenceBooleanLane,
    SequenceBooleanPoint,
    SequenceFramePairRef,
    SequenceEventInterval,
    SequenceInputRef,
    SequenceOutputColumn,
    SequenceOutputPresentation,
    SequenceOutputRow,
    SequenceOutputViewKind,
    SequencePayloadBinding,
    SequencePlotPoint,
    SequencePlotSeries,
    SequencePose3DSample,
    SequencePresentationStatus,
    SequenceTimelineSampleRef,
    SequenceTransform2DSample,
    SequenceTrajectoryPoint,
    SequenceWindowRef,
)
from .output_values import temporal_payload_value, typed_temporal_output_value
from screph_process.messages import translate


_ALIGNMENT_TO_INPUT_KIND = {
    TemporalOutputAlignment.FRAME: "sample",
    TemporalOutputAlignment.PAIR: "pair",
    TemporalOutputAlignment.WINDOW: "window",
    TemporalOutputAlignment.SEGMENT: "window",
}


def build_sequence_output_presentation(
    schema: TemporalOutputSchema,
    *,
    input_ref: SequenceInputRef | None,
    viewport_projections: tuple[object, ...],
    active_projections: tuple[object, ...],
    fallback_anchor: int,
    boolean_projections: tuple[object, ...] | None = None,
    run_id: str = "",
    recipe_hash: str = "",
    producer_id: str = "",
    producer_revision: str = "",
    stream_id: str = "primary",
    synchronization_generation: int = 0,
) -> SequenceOutputPresentation:
    """Validate and project bounded observations without exposing raw payloads."""

    if not isinstance(schema, TemporalOutputSchema):
        raise TypeError("schema must be a TemporalOutputSchema.")
    (
        input_kind,
        input_start,
        input_end,
        anchor_frame,
    ) = _input_identity(input_ref, fallback_anchor)
    view_kind = SequenceOutputViewKind(
        schema.preferred_presentation.value
    )
    issue_codes: list[str] = []
    expected_input_kind = _ALIGNMENT_TO_INPUT_KIND.get(schema.alignment)
    if expected_input_kind is None:
        issue_codes.append("sequence_output_alignment_unsupported")
    elif expected_input_kind != input_kind:
        issue_codes.append("sequence_output_alignment_mismatch")
    if issue_codes:
        return _unavailable(
            schema,
            view_kind=view_kind,
            input_kind=input_kind,
            input_start=input_start,
            input_end=input_end,
            anchor_frame=anchor_frame,
            issue_codes=tuple(issue_codes),
            message=(
                translate(
                    "CVMessages",
                    "Output schema ожидает {value}, но selection содержит {input_kind}.",
                ).format(value=schema.alignment.value, input_kind=input_kind)
            ),
        )

    columns = tuple(
        SequenceOutputColumn(
            path=item.path,
            label=item.label,
            value_kind=item.value_kind.value,
            unit=item.unit,
        )
        for item in schema.fields
    )
    aligned_active_projections = _aligned_active_projections(
        schema,
        active_projections,
        anchor_frame=anchor_frame,
    )
    active_rows, active_issues, active_invalid = _project_rows(
        schema,
        aligned_active_projections,
        columns,
        selected_anchor=anchor_frame,
    )
    issue_codes.extend(active_issues)
    viewport_rows, viewport_issues, viewport_invalid = _project_rows(
        schema,
        viewport_projections,
        columns,
        selected_anchor=anchor_frame,
    )
    issue_codes.extend(viewport_issues)
    invalid = active_invalid or viewport_invalid
    exact_boolean_projections = (
        viewport_projections if boolean_projections is None else boolean_projections
    )
    boolean_rows, boolean_issues, boolean_invalid = (
        (viewport_rows, viewport_issues, viewport_invalid)
        if boolean_projections is None
        else _project_rows(
            schema, exact_boolean_projections, columns, selected_anchor=anchor_frame,
        )
    )
    issue_codes.extend(boolean_issues)
    invalid = invalid or boolean_invalid
    presentation_rows = _merge_selected_rows(
        viewport_rows,
        active_rows,
    )
    trajectory_issues, calibration_ref = (
        _trajectory_contract_issues(
            schema,
            presentation_rows,
        )
    )
    issue_codes.extend(trajectory_issues)
    transform_2d, transform_issues = _transform_2d_projection(
        schema,
        aligned_active_projections,
        anchor_frame=anchor_frame,
    )
    issue_codes.extend(transform_issues)
    if transform_2d is not None and not transform_2d.valid:
        issue_codes.append("sequence_output_transform_invalid")
    issue_codes.extend(
        _transform_trajectory_consistency_issues(
            schema,
            active_rows,
            transform_2d,
        )
    )
    pose_3d, pose_issues = _pose_3d_projection(
        schema,
        aligned_active_projections,
        anchor_frame=anchor_frame,
    )
    issue_codes.extend(pose_issues)
    if pose_3d is not None and not pose_3d.valid:
        issue_codes.append("sequence_output_pose_invalid")
    issue_codes.extend(
        _pose_trajectory_consistency_issues(
            schema,
            active_rows,
            pose_3d,
        )
    )
    issue_codes = list(dict.fromkeys(issue_codes))

    contract_mismatch = tuple(
        code
        for code in issue_codes
        if code
        in {
            "sequence_output_schema_mismatch",
            "sequence_output_units_mismatch",
            "sequence_output_coordinate_space_mismatch",
            "sequence_output_clock_domain_mismatch",
            "sequence_output_trajectory_kind_mismatch",
            "sequence_output_calibration_unavailable",
            "sequence_output_calibration_mismatch",
            "sequence_output_transform_missing",
            "sequence_output_transform_ambiguous",
            "sequence_output_transform_schema_mismatch",
            "sequence_output_transform_model_mismatch",
            "sequence_output_transform_direction_mismatch",
            "sequence_output_transform_source_space_mismatch",
            "sequence_output_transform_target_space_mismatch",
            "sequence_output_transform_target_frame_mismatch",
            "sequence_output_transform_target_frame_unverifiable",
            "sequence_output_transform_validity_mismatch",
            "sequence_output_transform_translation_mismatch",
            "sequence_output_pose_missing",
            "sequence_output_pose_ambiguous",
            "sequence_output_pose_schema_mismatch",
            "sequence_output_pose_kind_mismatch",
            "sequence_output_pose_direction_mismatch",
            "sequence_output_pose_source_space_mismatch",
            "sequence_output_pose_target_space_mismatch",
            "sequence_output_pose_translation_unit_mismatch",
            "sequence_output_pose_rotation_unit_mismatch",
            "sequence_output_pose_scale_status_mismatch",
            "sequence_output_pose_frame_convention_mismatch",
            "sequence_output_pose_source_frame_mismatch",
            "sequence_output_pose_frame_unverifiable",
            "sequence_output_pose_calibration_mismatch",
            "sequence_output_pose_trajectory_mismatch",
            "sequence_output_pose_validity_mismatch",
            "sequence_payload_envelope_invalid",
            "sequence_payload_binding_invalid",
            "sequence_payload_binding_lineage_unavailable",
        }
    )
    if contract_mismatch:
        early_payload_bindings, early_binding_issues = (
            _build_payload_bindings(
                schema,
                input_ref=input_ref,
                active_projections=aligned_active_projections,
                run_id=run_id,
                recipe_hash=recipe_hash,
                producer_id=producer_id,
                producer_revision=producer_revision,
                stream_id=stream_id,
                synchronization_generation=synchronization_generation,
            )
        )
        issue_codes.extend(early_binding_issues)
        return _unavailable(
            schema,
            view_kind=view_kind,
            input_kind=input_kind,
            input_start=input_start,
            input_end=input_end,
            anchor_frame=anchor_frame,
            issue_codes=tuple(dict.fromkeys(issue_codes)),
            calibration_ref=calibration_ref,
            payload_bindings=early_payload_bindings,
            message=(
                "Output contract mismatch: "
                + ", ".join(contract_mismatch)
                + "."
            ),
        )

    event_intervals: tuple[SequenceEventInterval, ...] = ()
    output_columns = columns
    output_rows = active_rows
    if schema.event is not None:
        event_intervals, event_issues = _event_intervals(
            schema,
            aligned_active_projections,
            input_start=input_start,
            input_end=input_end,
            anchor_frame=anchor_frame,
        )
        issue_codes.extend(event_issues)
        issue_codes = list(dict.fromkeys(issue_codes))
        event_contract_issues = tuple(
            code
            for code in event_issues
            if code
            in {
                "sequence_event_identity_invalid",
                "sequence_event_type_mismatch",
                "sequence_event_state_invalid",
                "sequence_event_state_order_invalid",
            }
        )
        if event_contract_issues:
            return _unavailable(
                schema,
                view_kind=view_kind,
                input_kind=input_kind,
                input_start=input_start,
                input_end=input_end,
                anchor_frame=anchor_frame,
                issue_codes=tuple(issue_codes),
                message=(
                    "Event contract mismatch: "
                    + ", ".join(event_contract_issues)
                    + "."
                ),
            )
        output_columns = _event_columns()
        output_rows = _event_rows(event_intervals)

    series = _plot_series(
        schema,
        columns,
        presentation_rows,
    )
    boolean_lanes = _boolean_lanes(
        schema,
        _merge_selected_rows(boolean_rows, active_rows),
        tuple(exact_boolean_projections) + tuple(aligned_active_projections),
        selected_anchor=anchor_frame,
    )
    trajectory_points, trajectory_gap_frames = _trajectory_projection(
        schema,
        presentation_rows,
    )
    if trajectory_gap_frames:
        issue_codes.append("sequence_trajectory_gap")
        issue_codes = list(dict.fromkeys(issue_codes))
    payload_bindings, payload_binding_issues = _build_payload_bindings(
        schema,
        input_ref=input_ref,
        active_projections=aligned_active_projections,
        run_id=run_id,
        recipe_hash=recipe_hash,
        producer_id=producer_id,
        producer_revision=producer_revision,
        stream_id=stream_id,
        synchronization_generation=synchronization_generation,
    )
    issue_codes.extend(payload_binding_issues)
    issue_codes = list(dict.fromkeys(issue_codes))
    payload_binding_contract_issues = tuple(
        code
        for code in payload_binding_issues
        if code
        in {
            "sequence_payload_envelope_invalid",
            "sequence_payload_binding_invalid",
            "sequence_payload_binding_lineage_unavailable",
            "sequence_payload_ref_mismatch",
            "sequence_payload_kind_mismatch",
            "sequence_payload_schema_mismatch",
            "sequence_payload_clock_domain_mismatch",
            "sequence_payload_coordinate_space_mismatch",
        }
    )
    if payload_binding_contract_issues:
        return _unavailable(
            schema,
            view_kind=view_kind,
            input_kind=input_kind,
            input_start=input_start,
            input_end=input_end,
            anchor_frame=anchor_frame,
            issue_codes=tuple(issue_codes),
            calibration_ref=calibration_ref,
            message=(
                "Typed payload binding unavailable: "
                + ", ".join(payload_binding_contract_issues)
                + "."
            ),
        )
    active_view_values = (
        bool(event_intervals)
        if schema.event is not None
        else _has_active_view_values(schema, active_rows)
    )
    if active_invalid and not active_view_values:
        status = SequencePresentationStatus.FAILED
        message = translate(
            "CVMessages",
            "Output payload не соответствует объявленным типам schema.",
        )
    elif not active_view_values:
        status = SequencePresentationStatus.EMPTY
        message = translate("CVMessages", "В выбранном input нет значений объявленной schema.")
    elif invalid or issue_codes:
        status = SequencePresentationStatus.PARTIAL
        message = (
            translate(
                "CVMessages",
                "Показаны только schema-valid значения; часть payload отклонена.",
            )
        )
    else:
        status = SequencePresentationStatus.READY
        message = ""

    return SequenceOutputPresentation(
        status=status,
        view_kind=view_kind,
        output_kind=schema.output_kind,
        schema_version=schema.schema_version,
        alignment=schema.alignment.value,
        coordinate_space=schema.coordinate_space,
        clock_domain=schema.clock_domain,
        input_kind=input_kind,
        input_start_frame=input_start,
        input_end_frame=input_end,
        anchor_frame=anchor_frame,
        columns=output_columns,
        rows=output_rows,
        event_intervals=event_intervals,
        series=series,
        boolean_lanes=boolean_lanes,
        trajectory_points=trajectory_points,
        trajectory_gap_frames=trajectory_gap_frames,
        trajectory_kind=schema.trajectory_kind,
        calibration_required=schema.calibration_required,
        calibration_ref=calibration_ref,
        transform_2d_expected=schema.transform_2d is not None,
        transform_2d=transform_2d,
        pose_3d_expected=schema.pose_3d is not None,
        pose_3d=pose_3d,
        payload_bindings=payload_bindings,
        issue_codes=tuple(issue_codes),
        message=message,
    )


def _build_payload_bindings(
    schema: TemporalOutputSchema,
    *,
    input_ref: SequenceInputRef | None,
    active_projections: tuple[object, ...],
    run_id: str,
    recipe_hash: str,
    producer_id: str,
    producer_revision: str,
    stream_id: str,
    synchronization_generation: int,
) -> tuple[tuple[SequencePayloadBinding, ...], tuple[str, ...]]:
    """Bind active typed observations without exposing their values.

    Direct callers of the projection builder may omit lineage while migrating
    old read-only tests.  The production Sequence query supplies all lineage
    fields; if it supplies a partial set, the result is explicitly
    unavailable instead of inventing an identity.
    """

    if input_ref is None:
        return (), ()
    if not (run_id or recipe_hash or producer_id):
        return (), ()
    if not run_id or not recipe_hash or not producer_id:
        return (), ("sequence_payload_binding_lineage_unavailable",)

    bindings: list[SequencePayloadBinding] = []
    issues: list[str] = []
    seen: set[tuple[str, int, int]] = set()
    for projection in active_projections:
        frame_index = int(
            getattr(projection, "timeline_frame_index", -1)
        )
        sequence_number = int(getattr(projection, "sequence_number", -1))
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        ):
            if (
                str(getattr(observation, "output_kind", "") or "")
                != schema.output_kind
            ):
                continue
            try:
                envelope = _observation_payload_envelope(
                    schema,
                    observation,
                )
                binding = SequencePayloadBinding.from_envelope(
                    envelope,
                    run_id=run_id,
                    producer_id=producer_id,
                    input_ref=input_ref,
                    recipe_hash=recipe_hash,
                    producer_revision=producer_revision,
                    stream_id=stream_id,
                    synchronization_generation=(
                        synchronization_generation
                    ),
                )
                mismatch = binding.validate_envelope(envelope)
                if mismatch:
                    issues.extend(mismatch)
                    continue
            except (TypeError, ValueError):
                issues.append("sequence_payload_envelope_invalid")
                continue
            identity = (
                binding.payload_ref,
                frame_index,
                sequence_number,
            )
            if identity in seen:
                continue
            seen.add(identity)
            bindings.append(binding)
    return (
        tuple(bindings),
        tuple(dict.fromkeys(issues)),
    )


def _observation_payload_envelope(
    schema: TemporalOutputSchema,
    observation: object,
) -> CVPayloadEnvelope:
    payload = getattr(observation, "payload", {})
    if isinstance(payload, CVPayloadEnvelope):
        return payload
    if not isinstance(payload, Mapping):
        raise TypeError("Temporal observation payload must be a mapping.")
    nested_contract = payload.get("spatial_coordinate_contract")
    nested_space = (
        str(
            nested_contract.get("coordinate_space")
            or nested_contract.get("space")
            or ""
        ).strip()
        if isinstance(nested_contract, Mapping)
        else ""
    )
    coordinate_space = str(
        payload.get("coordinate_space") or nested_space
    ).strip()
    if not coordinate_space:
        coordinate_space = _payload_field_text(
            schema,
            payload,
            role="trajectory_coordinate_space",
        )
    clock_domain = str(payload.get("clock_domain") or "").strip()
    units: object = payload.get("units")
    declared_schema_version = str(payload.get("schema_version") or "").strip()
    if not declared_schema_version:
        raise ValueError(
            "Typed temporal payload requires an explicit schema_version."
        )
    if not clock_domain:
        raise ValueError(
            "Typed temporal payload requires an explicit clock_domain."
        )
    if schema.output_kind in {
        "frame_raster",
        "mask",
        "depth_map",
        "frame_geometry",
        "detections",
        "keypoints",
        "descriptors",
        "frame_pair_matches",
        "optical_flow",
        "pair_transform",
        "camera_pose",
        "camera_pose_se3",
        "pose_trajectory",
        "motion_increment",
        "object_observation",
        "object_track",
        "track_observation",
        "image_transform_path",
        "point_cloud",
    } and not coordinate_space and not bool(
        getattr(observation, "empty", False)
    ):
        raise ValueError(
            "Typed spatial payload requires an explicit coordinate_space."
        )
    if (
        any(field.unit for field in schema.fields)
        and not units
        and not bool(getattr(observation, "empty", False))
    ):
        nested_unit = _payload_field_text(
            schema,
            payload,
            role="trajectory_units",
        )
        if nested_unit:
            units = {
                field.path: nested_unit
                for field in schema.fields
                if field.unit
            }
        else:
            raise ValueError(
                "Typed payload with declared units requires explicit units."
            )
    source_frame_ref = getattr(observation, "source_frame_ref", None)
    frame_id = ""
    if source_frame_ref is not None:
        frame_id = ":".join(
            str(item)
            for item in (
                getattr(source_frame_ref, "asset_id", ""),
                getattr(source_frame_ref, "asset_revision_id", ""),
                getattr(source_frame_ref, "source_frame_ordinal", ""),
            )
            if str(item or "")
        )
    artifact_ref = str(
        payload.get("artifact_ref")
        or payload.get("payload_ref")
        or ""
    ).strip()
    value = (
        None
        if artifact_ref or bool(getattr(observation, "empty", False))
        else dict(payload)
    )
    raw_status = str(payload.get("payload_status") or "").strip().lower()
    if bool(getattr(observation, "empty", False)):
        status = CVPayloadStatus.EMPTY
    elif raw_status:
        # Let the common envelope normalize only its explicit compatibility
        # aliases; an unknown status fails closed.
        status = raw_status
    else:
        status = CVPayloadStatus.PRESENT
    issue_values = tuple(payload.get("payload_issues") or ())
    if status in {
        CVPayloadStatus.PARTIAL,
        CVPayloadStatus.UNAVAILABLE,
        CVPayloadStatus.FAILED,
    } and not issue_values:
        issue_values = ("sequence_payload_status_without_issue",)
    return CVPayloadEnvelope(
        kind=str(getattr(observation, "output_kind", "") or schema.output_kind),
        schema_version=declared_schema_version,
        status=status,
        issues=issue_values,
        coordinate_space=coordinate_space,
        frame_id=frame_id,
        transform_ref=str(
            payload.get("transform_ref")
            or payload.get("raw_path_transform_ref")
            or ""
        ),
        units=units,
        clock_domain=clock_domain,
        value=value,
        artifact_ref=artifact_ref,
        source_ref=frame_id,
    )


def _payload_field_text(
    schema: TemporalOutputSchema,
    payload: Mapping[str, Any],
    *,
    role: str,
) -> str:
    for field in schema.fields:
        if field.role != role:
            continue
        raw, present = temporal_payload_value(payload, field.path)
        if present and raw is not None:
            return str(raw).strip()
    return ""


def _aligned_active_projections(
    schema: TemporalOutputSchema,
    projections: tuple[object, ...],
    *,
    anchor_frame: int,
) -> tuple[object, ...]:
    """Select the exact output anchor without borrowing a neighbouring result."""

    if schema.alignment not in {
        TemporalOutputAlignment.FRAME,
        TemporalOutputAlignment.PAIR,
        TemporalOutputAlignment.WINDOW,
    }:
        return tuple(projections)
    return tuple(
        item
        for item in projections
        if int(getattr(item, "timeline_frame_index", -1)) == anchor_frame
    )


def _project_rows(
    schema: TemporalOutputSchema,
    projections: tuple[object, ...],
    columns: tuple[SequenceOutputColumn, ...],
    *,
    selected_anchor: int,
) -> tuple[tuple[SequenceOutputRow, ...], tuple[str, ...], bool]:
    rows: list[SequenceOutputRow] = []
    issue_codes: list[str] = []
    invalid = False
    for projection in projections:
        frame_index = int(
            getattr(projection, "timeline_frame_index", -1)
        )
        sequence_number = int(getattr(projection, "sequence_number", -1))
        if frame_index < 0 or sequence_number < 0:
            invalid = True
            issue_codes.append("sequence_output_alignment_invalid")
            continue
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        ):
            if (
                str(getattr(observation, "output_kind", "") or "")
                != schema.output_kind
            ):
                continue
            payload = getattr(observation, "payload", {})
            if not isinstance(payload, Mapping):
                invalid = True
                issue_codes.append("sequence_output_payload_not_mapping")
                continue
            mismatch = sequence_output_contract_mismatches(
                schema,
                payload,
                observation_empty=bool(
                    getattr(observation, "empty", False)
                ),
            )
            if mismatch:
                issue_codes.extend(mismatch)
                continue
            values = []
            row_invalid = False
            for field in schema.fields:
                raw, present = temporal_payload_value(payload, field.path)
                if not present:
                    values.append(None)
                    if (
                        field.required
                        and not bool(getattr(observation, "empty", False))
                    ):
                        row_invalid = True
                        issue_codes.append(
                            "sequence_output_required_field_missing"
                        )
                    continue
                try:
                    values.append(typed_temporal_output_value(field, raw))
                except (TypeError, ValueError):
                    values.append(None)
                    row_invalid = True
                    issue_codes.append("sequence_output_value_type_mismatch")
            invalid = invalid or row_invalid
            if all(value is None for value in values):
                continue
            rows.append(
                SequenceOutputRow(
                    timeline_frame_index=frame_index,
                    sequence_number=sequence_number,
                    values=tuple(values),
                    selected=frame_index == selected_anchor,
                    empty=bool(getattr(observation, "empty", False)),
                )
            )
    return tuple(rows), tuple(dict.fromkeys(issue_codes)), invalid


def sequence_output_contract_mismatches(
    schema: TemporalOutputSchema,
    payload: Mapping[str, Any],
    *,
    observation_empty: bool = False,
) -> tuple[str, ...]:
    """Return exact persisted-schema mismatches for one temporal payload."""

    issues = []
    payload_schema = str(payload.get("schema_version") or "").strip()
    if (
        schema.schema_version
        and not observation_empty
        and not payload_schema
    ) or (
        payload_schema
        and payload_schema != schema.schema_version
    ):
        issues.append("sequence_output_schema_mismatch")
    payload_space = str(payload.get("coordinate_space") or "").strip()
    spatial_contract = payload.get("spatial_coordinate_contract")
    if not payload_space and isinstance(spatial_contract, Mapping):
        payload_space = str(
            spatial_contract.get("coordinate_space")
            or spatial_contract.get("space")
            or ""
        ).strip()
    field_roles = {
        str(field.role or "").strip()
        for field in schema.fields
    }
    nested_contract = bool(
        field_roles
        & {
            "trajectory_coordinate_space",
            "trajectory_units",
            "trajectory_kind",
            "pose_kind",
            "transform_kind",
        }
    )
    require_top_level_contract = not nested_contract
    if (
        schema.coordinate_space
        and not observation_empty
        and require_top_level_contract
        and not payload_space
    ) or (
        payload_space
        and payload_space != schema.coordinate_space
    ):
        issues.append("sequence_output_coordinate_space_mismatch")
    payload_clock = str(payload.get("clock_domain") or "").strip()
    if (
        schema.clock_domain
        and not observation_empty
        and require_top_level_contract
        and not payload_clock
    ) or (
        payload_clock
        and payload_clock != schema.clock_domain
    ):
        issues.append("sequence_output_clock_domain_mismatch")
    declared_units = payload.get("units")
    expected_units = {
        item.path: item.unit
        for item in schema.fields
        if item.unit
    }
    if isinstance(declared_units, Mapping):
        if not observation_empty:
            for path, expected in expected_units.items():
                actual = str(declared_units.get(path) or "").strip()
                if (not actual and require_top_level_contract) or (
                    actual and actual != expected
                ):
                    issues.append("sequence_output_units_mismatch")
                    break
        else:
            for path, expected in expected_units.items():
                actual = str(declared_units.get(path) or "").strip()
                if actual and actual != expected:
                    issues.append("sequence_output_units_mismatch")
                    break
    elif declared_units:
        actual = str(declared_units).strip()
        if len(set(expected_units.values())) != 1 or (
            expected_units and actual not in set(expected_units.values())
        ):
            issues.append("sequence_output_units_mismatch")
    elif (
        expected_units
        and not observation_empty
        and require_top_level_contract
    ):
        issues.append("sequence_output_units_mismatch")
    return tuple(dict.fromkeys(issues))


def _event_intervals(
    schema: TemporalOutputSchema,
    projections: tuple[object, ...],
    *,
    input_start: int,
    input_end: int,
    anchor_frame: int,
) -> tuple[tuple[SequenceEventInterval, ...], tuple[str, ...]]:
    intervals, issues = project_temporal_event_intervals(
        schema,
        projections,
        input_start=input_start,
        input_end=input_end,
        anchor_frame=anchor_frame,
    )
    return (
        tuple(
            SequenceEventInterval(
                event_id=item.event_id,
                event_type=item.event_type,
                start_frame=item.start_frame,
                end_frame=item.end_frame,
                first_sequence=item.first_sequence,
                last_sequence=item.last_sequence,
                observation_count=item.observation_count,
                terminal_state=item.terminal_state,
                clipped_before=item.clipped_before,
                clipped_after=item.clipped_after,
                selected=item.selected,
            )
            for item in intervals
        ),
        tuple(
            (
                f"sequence_{code}"
                if code.startswith("event_")
                else code
            )
            for code in issues
        ),
    )


def _event_columns() -> tuple[SequenceOutputColumn, ...]:
    return (
        SequenceOutputColumn(
            "event.interval.id",
            "Event",
            TemporalValueKind.TEXT.value,
        ),
        SequenceOutputColumn(
            "event.interval.type",
            "Type",
            TemporalValueKind.TEXT.value,
        ),
        SequenceOutputColumn(
            "event.interval.start_frame",
            "Start",
            TemporalValueKind.INTEGER.value,
            "frame",
        ),
        SequenceOutputColumn(
            "event.interval.end_frame",
            "End",
            TemporalValueKind.INTEGER.value,
            "frame",
        ),
        SequenceOutputColumn(
            "event.interval.state",
            "State",
            TemporalValueKind.TEXT.value,
        ),
        SequenceOutputColumn(
            "event.interval.observation_count",
            "Samples",
            TemporalValueKind.INTEGER.value,
        ),
        SequenceOutputColumn(
            "event.interval.clipped_before",
            "Clipped before",
            TemporalValueKind.BOOLEAN.value,
        ),
        SequenceOutputColumn(
            "event.interval.clipped_after",
            "Clipped after",
            TemporalValueKind.BOOLEAN.value,
        ),
    )


def _event_rows(
    intervals: tuple[SequenceEventInterval, ...],
) -> tuple[SequenceOutputRow, ...]:
    return tuple(
        SequenceOutputRow(
            timeline_frame_index=item.start_frame,
            sequence_number=item.first_sequence,
            values=(
                item.event_id,
                item.event_type,
                item.start_frame,
                item.end_frame,
                item.terminal_state,
                item.observation_count,
                item.clipped_before,
                item.clipped_after,
            ),
            selected=item.selected,
        )
        for item in intervals
    )


def _plot_series(
    schema: TemporalOutputSchema,
    columns: tuple[SequenceOutputColumn, ...],
    rows: tuple[SequenceOutputRow, ...],
) -> tuple[SequencePlotSeries, ...]:
    if schema.preferred_presentation is not TemporalPresentationKind.PLOT:
        return ()
    result = []
    for index, field in enumerate(schema.fields):
        if not field.plottable:
            continue
        points = tuple(
            SequencePlotPoint(
                timeline_frame_index=row.timeline_frame_index,
                sequence_number=row.sequence_number,
                value=float(row.values[index]),
                selected=row.selected,
            )
            for row in rows
            if row.values[index] is not None
        )
        if points:
            result.append(
                SequencePlotSeries(
                    path=field.path,
                    label=columns[index].label,
                    unit=field.unit,
                    points=points,
                )
            )
    return tuple(result)


def _boolean_lanes(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
    projections: tuple[object, ...],
    *,
    selected_anchor: int,
) -> tuple[SequenceBooleanLane, ...]:
    """Use exact typed values, including missing observations, without inference."""

    if schema.preferred_presentation is not TemporalPresentationKind.PLOT:
        return ()
    identities = {
        (int(getattr(item, "timeline_frame_index", -1)),
         int(getattr(item, "sequence_number", -1)))
        for item in projections
    }
    identities = {identity for identity in identities if min(identity) >= 0}
    if not identities:
        return ()
    lanes = []
    for index, field in enumerate(schema.fields):
        if field.value_kind is not TemporalValueKind.BOOLEAN:
            continue
        values = {
            (row.timeline_frame_index, row.sequence_number): row.values[index]
            for row in rows
        }
        lanes.append(SequenceBooleanLane(
            path=field.path,
            label=field.label,
            points=tuple(SequenceBooleanPoint(
                timeline_frame_index=frame,
                sequence_number=sequence,
                value=values.get((frame, sequence)),
                selected=frame == selected_anchor,
            ) for frame, sequence in sorted(identities)),
        ))
    return tuple(lanes)


def _trajectory_contract_issues(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
) -> tuple[tuple[str, ...], str]:
    if (
        schema.preferred_presentation
        is not TemporalPresentationKind.TRAJECTORY
    ):
        return (), ""
    coordinate_index = _role_index(
        schema,
        "trajectory_coordinate_space",
    )
    units_index = _role_index(schema, "trajectory_units")
    kind_index = _role_index(schema, "trajectory_kind")
    x_index = _role_index(schema, "trajectory_x")
    calibration_index = _optional_role_index(
        schema,
        "calibration_ref",
    )
    expected_units = schema.fields[x_index].unit
    issues: list[str] = []
    calibration_refs: set[str] = set()
    for row in rows:
        coordinate_space = str(
            row.values[coordinate_index] or ""
        ).strip()
        if coordinate_space != schema.coordinate_space:
            issues.append(
                "sequence_output_coordinate_space_mismatch"
            )
        units = str(row.values[units_index] or "").strip()
        if units != expected_units:
            issues.append("sequence_output_units_mismatch")
        trajectory_kind = str(row.values[kind_index] or "").strip()
        if trajectory_kind != schema.trajectory_kind:
            issues.append(
                "sequence_output_trajectory_kind_mismatch"
            )
        if schema.calibration_required:
            calibration_ref = (
                str(row.values[calibration_index] or "").strip()
                if calibration_index is not None
                else ""
            )
            if calibration_ref:
                calibration_refs.add(calibration_ref)
            else:
                issues.append(
                    "sequence_output_calibration_unavailable"
                )
    if len(calibration_refs) > 1:
        issues.append("sequence_output_calibration_mismatch")
    return (
        tuple(dict.fromkeys(issues)),
        next(iter(calibration_refs), ""),
    )


def _trajectory_projection(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
) -> tuple[tuple[SequenceTrajectoryPoint, ...], tuple[int, ...]]:
    if (
        schema.preferred_presentation
        is not TemporalPresentationKind.TRAJECTORY
    ):
        return (), ()
    x_index = _role_index(schema, "trajectory_x")
    y_index = _role_index(schema, "trajectory_y")
    valid_index = _role_index(schema, "trajectory_valid")
    state_index = _optional_role_index(schema, "state")
    points: list[SequenceTrajectoryPoint] = []
    gaps: list[int] = []
    segment_index = 0
    previous_frame: int | None = None
    previous_sequence: int | None = None
    for row in rows:
        if (
            previous_frame is not None
            and previous_sequence is not None
            and (
                row.timeline_frame_index != previous_frame + 1
                or row.sequence_number != previous_sequence + 1
            )
        ):
            segment_index += 1
        x = row.values[x_index]
        y = row.values[y_index]
        valid = row.values[valid_index]
        if row.empty or valid is not True or x is None or y is None:
            gaps.append(row.timeline_frame_index)
            segment_index += 1
            previous_frame = row.timeline_frame_index
            previous_sequence = row.sequence_number
            continue
        state = (
            str(row.values[state_index] or "")
            if state_index is not None
            else ""
        )
        points.append(
            SequenceTrajectoryPoint(
                timeline_frame_index=row.timeline_frame_index,
                sequence_number=row.sequence_number,
                x=float(x),
                y=float(y),
                segment_index=segment_index,
                selected=row.selected,
                state=state,
            )
        )
        previous_frame = row.timeline_frame_index
        previous_sequence = row.sequence_number
    return tuple(points), tuple(dict.fromkeys(gaps))


def _transform_2d_projection(
    schema: TemporalOutputSchema,
    projections: tuple[object, ...],
    *,
    anchor_frame: int,
) -> tuple[SequenceTransform2DSample | None, tuple[str, ...]]:
    contract = schema.transform_2d
    if contract is None:
        return None, ()
    candidates: list[
        tuple[int, int, object, Mapping[str, Any]]
    ] = []
    for projection in projections:
        frame_index = int(
            getattr(projection, "timeline_frame_index", -1)
        )
        sequence_number = int(
            getattr(projection, "sequence_number", -1)
        )
        if frame_index != anchor_frame:
            continue
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        ):
            if (
                str(getattr(observation, "output_kind", "") or "")
                != schema.output_kind
                or bool(getattr(observation, "empty", False))
            ):
                continue
            payload = getattr(observation, "payload", {})
            if isinstance(payload, Mapping):
                candidates.append(
                    (
                        frame_index,
                        sequence_number,
                        observation,
                        payload,
                    )
                )
    if not candidates:
        return None, ()
    if len(candidates) != 1:
        return None, ("sequence_output_transform_ambiguous",)
    frame_index, sequence_number, observation, payload = candidates[0]
    raw_transform, present = temporal_payload_value(payload, contract.path)
    if not present:
        return None, ("sequence_output_transform_missing",)
    try:
        transform = FrameTransform2D.from_data(raw_transform)
    except (TypeError, ValueError):
        return None, ("sequence_output_transform_schema_mismatch",)

    issues: list[str] = []
    if transform.model != contract.model:
        issues.append("sequence_output_transform_model_mismatch")
    if transform.direction != contract.direction:
        issues.append("sequence_output_transform_direction_mismatch")
    if transform.source_space != contract.source_space:
        issues.append(
            "sequence_output_transform_source_space_mismatch"
        )
    if transform.target_space != contract.target_space:
        issues.append(
            "sequence_output_transform_target_space_mismatch"
        )
    target_ordinal = _frame_ref_ordinal(transform.target_frame_ref)
    observation_ordinal = _frame_ref_ordinal(
        getattr(observation, "source_frame_ref", None)
    )
    if target_ordinal is None or observation_ordinal is None:
        issues.append(
            "sequence_output_transform_target_frame_unverifiable"
        )
    elif target_ordinal != observation_ordinal:
        issues.append(
            "sequence_output_transform_target_frame_mismatch"
        )
    if issues:
        return None, tuple(dict.fromkeys(issues))

    matrix = transform.matrix
    return (
        SequenceTransform2DSample(
            timeline_frame_index=frame_index,
            sequence_number=sequence_number,
            transform_kind=contract.transform_kind,
            model=transform.model,
            direction=transform.direction,
            source_space=transform.source_space,
            target_space=transform.target_space,
            translation_unit=contract.translation_unit,
            rotation_unit=contract.rotation_unit,
            frame_convention=contract.frame_convention,
            matrix=matrix,
            valid=transform.valid,
            source_frame_ordinal=_frame_ref_ordinal(
                transform.source_frame_ref
            ),
            target_frame_ordinal=target_ordinal,
            overlap_ratio=transform.overlap_ratio,
            inlier_count=transform.inlier_count,
            sample_count=transform.sample_count,
            residual=transform.residual,
        ),
        (),
    )


def _frame_ref_ordinal(value: object) -> int | None:
    if isinstance(value, Mapping):
        raw = value.get("source_frame_ordinal")
    else:
        raw = getattr(value, "source_frame_ordinal", None)
    if isinstance(raw, bool):
        return None
    try:
        normalized = int(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return normalized if normalized >= 0 else None


def _transform_trajectory_consistency_issues(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
    transform: SequenceTransform2DSample | None,
) -> tuple[str, ...]:
    if (
        transform is None
        or schema.preferred_presentation
        is not TemporalPresentationKind.TRAJECTORY
    ):
        return ()
    selected = tuple(row for row in rows if row.selected)
    if len(selected) != 1:
        return ()
    row = selected[0]
    valid = row.values[_role_index(schema, "trajectory_valid")]
    x = row.values[_role_index(schema, "trajectory_x")]
    y = row.values[_role_index(schema, "trajectory_y")]
    issues: list[str] = []
    if valid is not transform.valid:
        issues.append("sequence_output_transform_validity_mismatch")
    if valid is True and x is not None and y is not None and (
        not math.isclose(
            float(x),
            transform.translation_x,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
        or not math.isclose(
            float(y),
            transform.translation_y,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
    ):
        issues.append("sequence_output_transform_translation_mismatch")
    return tuple(issues)


def _pose_3d_projection(
    schema: TemporalOutputSchema,
    projections: tuple[object, ...],
    *,
    anchor_frame: int,
) -> tuple[SequencePose3DSample | None, tuple[str, ...]]:
    contract = schema.pose_3d
    if contract is None:
        return None, ()
    candidates: list[
        tuple[int, int, object, Mapping[str, Any]]
    ] = []
    for projection in projections:
        frame_index = int(
            getattr(projection, "timeline_frame_index", -1)
        )
        sequence_number = int(
            getattr(projection, "sequence_number", -1)
        )
        if frame_index != anchor_frame:
            continue
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        ):
            if (
                str(getattr(observation, "output_kind", "") or "")
                != schema.output_kind
                or bool(getattr(observation, "empty", False))
            ):
                continue
            payload = getattr(observation, "payload", {})
            if isinstance(payload, Mapping):
                candidates.append(
                    (
                        frame_index,
                        sequence_number,
                        observation,
                        payload,
                    )
                )
    if not candidates:
        return None, ()
    if len(candidates) != 1:
        return None, ("sequence_output_pose_ambiguous",)
    frame_index, sequence_number, observation, payload = candidates[0]
    raw_pose, present = temporal_payload_value(payload, contract.path)
    if not present:
        return None, ("sequence_output_pose_missing",)
    try:
        pose = CameraPoseSE3.from_data(raw_pose)
    except (TypeError, ValueError):
        return None, ("sequence_output_pose_schema_mismatch",)

    exact = (
        ("pose_kind", "sequence_output_pose_kind_mismatch"),
        ("direction", "sequence_output_pose_direction_mismatch"),
        (
            "source_space",
            "sequence_output_pose_source_space_mismatch",
        ),
        (
            "target_space",
            "sequence_output_pose_target_space_mismatch",
        ),
        (
            "translation_unit",
            "sequence_output_pose_translation_unit_mismatch",
        ),
        (
            "rotation_unit",
            "sequence_output_pose_rotation_unit_mismatch",
        ),
        (
            "scale_status",
            "sequence_output_pose_scale_status_mismatch",
        ),
        (
            "frame_convention",
            "sequence_output_pose_frame_convention_mismatch",
        ),
    )
    issues = [
        issue
        for name, issue in exact
        if getattr(pose, name) != getattr(contract, name)
    ]
    source_ordinal = _frame_ref_ordinal(pose.source_frame_ref)
    target_ordinal = _frame_ref_ordinal(pose.target_frame_ref)
    observation_ordinal = _frame_ref_ordinal(
        getattr(observation, "source_frame_ref", None)
    )
    if (
        source_ordinal is None
        or target_ordinal is None
        or observation_ordinal is None
    ):
        issues.append("sequence_output_pose_frame_unverifiable")
    elif source_ordinal != observation_ordinal:
        issues.append("sequence_output_pose_source_frame_mismatch")
    if issues:
        return None, tuple(dict.fromkeys(issues))
    return (
        SequencePose3DSample(
            timeline_frame_index=frame_index,
            sequence_number=sequence_number,
            pose_kind=pose.pose_kind,
            direction=pose.direction,
            source_space=pose.source_space,
            target_space=pose.target_space,
            translation_unit=pose.translation_unit,
            rotation_unit=pose.rotation_unit,
            scale_status=pose.scale_status,
            frame_convention=pose.frame_convention,
            calibration_ref=pose.calibration_ref,
            trajectory_x_axis=contract.trajectory_x_axis,
            trajectory_y_axis=contract.trajectory_y_axis,
            matrix=pose.matrix,
            valid=pose.valid,
            source_frame_ordinal=source_ordinal,
            target_frame_ordinal=target_ordinal,
            inlier_count=pose.inlier_count,
            sample_count=pose.sample_count,
            residual=pose.residual,
        ),
        (),
    )


def _pose_trajectory_consistency_issues(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
    pose: SequencePose3DSample | None,
) -> tuple[str, ...]:
    if pose is None:
        return ()
    selected = tuple(row for row in rows if row.selected)
    if len(selected) != 1:
        return ()
    row = selected[0]
    issues: list[str] = []
    valid = row.values[_role_index(schema, "trajectory_valid")]
    if valid is not pose.valid:
        issues.append("sequence_output_pose_validity_mismatch")
    calibration = str(
        row.values[_role_index(schema, "calibration_ref")] or ""
    ).strip()
    if calibration != pose.calibration_ref:
        issues.append("sequence_output_pose_calibration_mismatch")
    scale_status = str(
        row.values[_role_index(schema, "scale_status")] or ""
    ).strip()
    if scale_status != pose.scale_status:
        issues.append("sequence_output_pose_scale_status_mismatch")
    x = row.values[_role_index(schema, "trajectory_x")]
    y = row.values[_role_index(schema, "trajectory_y")]
    expected_x, expected_y = pose.trajectory_coordinates()
    if valid is True and x is not None and y is not None and (
        not math.isclose(
            float(x),
            expected_x,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
        or not math.isclose(
            float(y),
            expected_y,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
    ):
        issues.append("sequence_output_pose_trajectory_mismatch")
    return tuple(dict.fromkeys(issues))


def _role_index(
    schema: TemporalOutputSchema,
    role: str,
) -> int:
    index = _optional_role_index(schema, role)
    if index is None:
        raise ValueError(
            f"Output schema does not declare required role {role!r}."
        )
    return index


def _optional_role_index(
    schema: TemporalOutputSchema,
    role: str,
) -> int | None:
    return next(
        (
            index
            for index, field in enumerate(schema.fields)
            if field.role == role
        ),
        None,
    )


def _merge_selected_rows(
    viewport_rows: tuple[SequenceOutputRow, ...],
    active_rows: tuple[SequenceOutputRow, ...],
) -> tuple[SequenceOutputRow, ...]:
    """Keep the exact selected output even when the viewport is panned away."""

    result = list(viewport_rows)
    identities = {
        (
            item.timeline_frame_index,
            item.sequence_number,
            item.values,
            item.empty,
        )
        for item in result
    }
    for item in active_rows:
        identity = (
            item.timeline_frame_index,
            item.sequence_number,
            item.values,
            item.empty,
        )
        if identity not in identities:
            result.append(item)
            identities.add(identity)
    return tuple(
        sorted(
            result,
            key=lambda item: (
                item.timeline_frame_index,
                item.sequence_number,
            ),
        )
    )


def _has_active_view_values(
    schema: TemporalOutputSchema,
    rows: tuple[SequenceOutputRow, ...],
) -> bool:
    if schema.preferred_presentation is TemporalPresentationKind.TABLE:
        return bool(rows)
    if (
        schema.preferred_presentation
        is TemporalPresentationKind.TRAJECTORY
    ):
        x_index = _role_index(schema, "trajectory_x")
        y_index = _role_index(schema, "trajectory_y")
        valid_index = _role_index(schema, "trajectory_valid")
        return any(
            not row.empty
            and row.values[valid_index] is True
            and row.values[x_index] is not None
            and row.values[y_index] is not None
            for row in rows
        )
    plottable_indexes = tuple(
        index
        for index, field in enumerate(schema.fields)
        if field.plottable or field.value_kind is TemporalValueKind.BOOLEAN
    )
    return any(
        row.values[index] is not None
        for row in rows
        for index in plottable_indexes
    )


def _input_identity(
    input_ref: SequenceInputRef | None,
    fallback_anchor: int,
) -> tuple[str, int, int, int]:
    anchor = max(0, int(fallback_anchor))
    if isinstance(input_ref, SequenceFramePairRef):
        return (
            "pair",
            input_ref.reference.timeline_frame_index,
            input_ref.target.timeline_frame_index,
            input_ref.anchor.timeline_frame_index,
        )
    if isinstance(input_ref, SequenceWindowRef):
        return (
            "window",
            input_ref.first.timeline_frame_index,
            input_ref.last.timeline_frame_index,
            input_ref.anchor.timeline_frame_index,
        )
    if isinstance(input_ref, SequenceTimelineSampleRef):
        frame = input_ref.timeline_frame_index
        return "sample", frame, frame, frame
    return "unavailable", anchor, anchor, anchor


def _unavailable(
    schema: TemporalOutputSchema,
    *,
    view_kind: SequenceOutputViewKind,
    input_kind: str,
    input_start: int,
    input_end: int,
    anchor_frame: int,
    issue_codes: tuple[str, ...],
    message: str,
    calibration_ref: str = "",
    payload_bindings: tuple[SequencePayloadBinding, ...] = (),
) -> SequenceOutputPresentation:
    return SequenceOutputPresentation(
        status=SequencePresentationStatus.UNAVAILABLE,
        view_kind=view_kind,
        output_kind=schema.output_kind,
        schema_version=schema.schema_version,
        alignment=schema.alignment.value,
        coordinate_space=schema.coordinate_space,
        clock_domain=schema.clock_domain,
        input_kind=input_kind,
        input_start_frame=input_start,
        input_end_frame=input_end,
        anchor_frame=anchor_frame,
        trajectory_kind=schema.trajectory_kind,
        calibration_required=schema.calibration_required,
        calibration_ref=calibration_ref,
        transform_2d_expected=schema.transform_2d is not None,
        pose_3d_expected=schema.pose_3d is not None,
        payload_bindings=payload_bindings,
        columns=tuple(
            SequenceOutputColumn(
                path=item.path,
                label=item.label,
                value_kind=item.value_kind.value,
                unit=item.unit,
            )
            for item in schema.fields
        ),
        issue_codes=issue_codes,
        message=message,
    )


__all__ = [
    "build_sequence_output_presentation",
    "sequence_output_contract_mismatches",
]
