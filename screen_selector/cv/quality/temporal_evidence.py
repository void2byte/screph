"""Plan 40 intake for the existing typed temporal evidence artifact."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from .contracts import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityEvidenceRef,
    CVQualityQualificationRecord,
)


_TEMPORAL_EVIDENCE_JSON_ROLE = "screph_temporal_evidence_handoff"
_TEMPORAL_EVIDENCE_SCHEMA_VERSION = 1
_TEMPORAL_EVIDENCE_MAX_BYTES = 8 * 1024 * 1024
_TEMPORAL_EVIDENCE_MAX_OBSERVATIONS = 10_000
_SHA256_HEX_LENGTH = 64


class TemporalQualityEvidenceError(ValueError):
    """Typed temporal evidence cannot be accepted by the Plan 40 owner."""


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: object) -> str:
    return hashlib.sha256(_canonical_json_bytes(value)).hexdigest()


def _digest(value: object, field_name: str) -> str:
    normalized = str(value or "").strip().lower()
    if (
        len(normalized) != _SHA256_HEX_LENGTH
        or any(character not in "0123456789abcdef" for character in normalized)
    ):
        raise TemporalQualityEvidenceError(
            f"{field_name} must be a lowercase sha256 digest"
        )
    return normalized


def _text(value: object, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise TemporalQualityEvidenceError(f"{field_name} is required")
    return normalized


def _non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TemporalQualityEvidenceError(
            f"{field_name} must be a non-negative integer"
        )
    return value


def _positive_int(value: object, field_name: str) -> int:
    normalized = _non_negative_int(value, field_name)
    if normalized == 0:
        raise TemporalQualityEvidenceError(
            f"{field_name} must be positive"
        )
    return normalized


def _strict_mapping(
    value: object,
    *,
    field_name: str,
    expected: set[str],
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TemporalQualityEvidenceError(
            f"{field_name} must be a mapping"
        )
    data = dict(value)
    unknown = set(data) - expected
    missing = expected - set(data)
    if unknown:
        raise TemporalQualityEvidenceError(
            f"{field_name} has unexpected fields: {sorted(unknown)}"
        )
    if missing:
        raise TemporalQualityEvidenceError(
            f"{field_name} has missing fields: {sorted(missing)}"
        )
    return data


def _plain_json_mapping(
    value: object,
    field_name: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TemporalQualityEvidenceError(
            f"{field_name} must be a mapping"
        )
    try:
        decoded = json.loads(_canonical_json_bytes(dict(value)))
    except (TypeError, ValueError, OverflowError) as exc:
        raise TemporalQualityEvidenceError(
            f"{field_name} must contain finite JSON values"
        ) from exc
    if not isinstance(decoded, dict):
        raise TemporalQualityEvidenceError(
            f"{field_name} must encode a JSON object"
        )
    return decoded


def read_temporal_evidence_bytes(raw: bytes) -> CVQualityEvidenceRef:
    if not isinstance(raw, bytes):
        raise TypeError("temporal evidence payload must be bytes")
    if not raw or len(raw) > _TEMPORAL_EVIDENCE_MAX_BYTES:
        raise TemporalQualityEvidenceError(
            "temporal evidence violates its byte budget"
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TemporalQualityEvidenceError(
            "temporal evidence must be valid UTF-8 JSON"
        ) from exc
    return read_temporal_evidence_mapping(payload)


def read_temporal_evidence_mapping(
    value: Mapping[str, Any],
) -> CVQualityEvidenceRef:
    # Keep the Plan 40 contract/reader port headless.  The provider-owned
    # schema is loaded only when a temporal artifact is actually consumed;
    # importing ``screen_selector.cv.temporal`` currently composes optional
    # runtime/UI providers through its package initializer.
    from screen_selector.cv.temporal.output_schema import TemporalOutputSchema

    try:
        payload = _plain_json_mapping(value, "temporal evidence")
        if (
            len(_canonical_json_bytes(payload))
            > _TEMPORAL_EVIDENCE_MAX_BYTES
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence violates its byte budget"
            )
        payload = _strict_mapping(
            payload,
            field_name="temporal evidence",
            expected={
                "json_role",
                "schema_version",
                "artifact_kind",
                "classification",
                "qualification_status",
                "context",
                "run",
                "selection",
                "output_contract",
                "evidence",
                "integrity",
            },
        )
        if (
            payload["json_role"] != _TEMPORAL_EVIDENCE_JSON_ROLE
            or isinstance(payload["schema_version"], bool)
            or not isinstance(payload["schema_version"], int)
            or payload["schema_version"]
            != _TEMPORAL_EVIDENCE_SCHEMA_VERSION
            or payload["artifact_kind"]
            != "typed_temporal_result_evidence"
        ):
            raise TemporalQualityEvidenceError(
                "unsupported temporal evidence role/version/kind"
            )
        if (
            payload["classification"] != "exploratory"
            or payload["qualification_status"] != "not_evaluated"
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence must remain exploratory/not_evaluated"
            )

        integrity = _strict_mapping(
            payload["integrity"],
            field_name="temporal evidence integrity",
            expected={"algorithm", "content_digest"},
        )
        if integrity["algorithm"] != "sha256":
            raise TemporalQualityEvidenceError(
                "temporal evidence integrity algorithm is unsupported"
            )
        content_digest = _digest(
            integrity["content_digest"],
            "content_digest",
        )
        body = dict(payload)
        body.pop("integrity")
        if _sha256(body) != content_digest:
            raise TemporalQualityEvidenceError(
                "temporal evidence content digest mismatch"
            )

        context = _strict_mapping(
            payload["context"],
            field_name="temporal evidence context",
            expected={
                "project_ref",
                "project_revision",
                "run_project_generation",
                "timeline_id",
                "timeline_revision",
            },
        )
        project_ref = _text(context["project_ref"], "project_ref")
        timeline_id = _text(context["timeline_id"], "timeline_id")
        project_revision = _non_negative_int(
            context["project_revision"],
            "project_revision",
        )
        timeline_revision = _non_negative_int(
            context["timeline_revision"],
            "timeline_revision",
        )

        run = _strict_mapping(
            payload["run"],
            field_name="temporal evidence run",
            expected={
                "run_id",
                "processor_id",
                "status",
                "input_snapshot_hash",
                "config_hash",
                "recipe_hash",
                "implementation_id",
                "runtime_id",
                "coverage",
                "config",
                "provenance",
                "codegen_ir",
            },
        )
        if run["status"] != "completed":
            raise TemporalQualityEvidenceError(
                "quality intake requires completed temporal evidence"
            )
        run_id = _text(run["run_id"], "run_id")
        processor_id = _text(run["processor_id"], "processor_id")
        implementation_id = _text(
            run["implementation_id"],
            "implementation_id",
        )
        runtime_id = _text(run["runtime_id"], "runtime_id")
        input_snapshot_hash = _digest(
            run["input_snapshot_hash"],
            "input_snapshot_hash",
        )
        config_hash = _digest(run["config_hash"], "config_hash")
        recipe_hash = _digest(run["recipe_hash"], "recipe_hash")
        provenance = _plain_json_mapping(
            run["provenance"],
            "temporal evidence provenance",
        )
        if provenance.get("implementation_id") != implementation_id:
            raise TemporalQualityEvidenceError(
                "temporal evidence implementation/provenance mismatch"
            )
        if (
            "runtime_id" in provenance
            and provenance["runtime_id"] != runtime_id
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence runtime/provenance mismatch"
            )
        raw_provenance_schemas = provenance.get("output_schemas")
        if not isinstance(raw_provenance_schemas, list):
            raise TemporalQualityEvidenceError(
                "temporal evidence provenance has no output schema set"
            )

        selection = _strict_mapping(
            payload["selection"],
            field_name="temporal evidence selection",
            expected={
                "kind",
                "start_frame",
                "end_frame",
                "anchor_frame",
                "selected_frame_count",
                "source_entries",
                "source_entries_digest",
            },
        )
        selection_kind = _text(selection["kind"], "selection.kind")
        if selection_kind not in {"pair", "window"}:
            raise TemporalQualityEvidenceError(
                "temporal evidence selection must be pair or window"
            )
        start_frame = _non_negative_int(
            selection["start_frame"],
            "selection.start_frame",
        )
        end_frame = _non_negative_int(
            selection["end_frame"],
            "selection.end_frame",
        )
        anchor_frame = _non_negative_int(
            selection["anchor_frame"],
            "selection.anchor_frame",
        )
        if (
            end_frame < start_frame
            or not start_frame <= anchor_frame <= end_frame
            or (
                selection_kind == "pair"
                and start_frame == end_frame
            )
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence selection bounds are invalid"
            )
        selected_frame_count = _positive_int(
            selection["selected_frame_count"],
            "selection.selected_frame_count",
        )
        source_entries = selection["source_entries"]
        if not isinstance(source_entries, list) or not source_entries:
            raise TemporalQualityEvidenceError(
                "temporal evidence source_entries must be a non-empty list"
            )
        if (
            _sha256(source_entries)
            != _digest(
                selection["source_entries_digest"],
                "selection.source_entries_digest",
            )
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence source_entries digest mismatch"
            )
        selected_frames: set[int] = set()
        for item in source_entries:
            if not isinstance(item, Mapping):
                raise TemporalQualityEvidenceError(
                    "temporal evidence source entry must be a mapping"
                )
            placement = item.get("timeline_placement")
            if not isinstance(placement, Mapping):
                raise TemporalQualityEvidenceError(
                    "temporal evidence source entry has no placement"
                )
            frame = _non_negative_int(
                placement.get("timeline_frame_index"),
                "source entry timeline_frame_index",
            )
            if not start_frame <= frame <= end_frame:
                raise TemporalQualityEvidenceError(
                    "temporal evidence source entry is outside selection"
                )
            selected_frames.add(frame)
        if (
            len(selected_frames) != selected_frame_count
            or anchor_frame not in selected_frames
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence selected frame identity mismatch"
            )

        output_contract = _strict_mapping(
            payload["output_contract"],
            field_name="temporal evidence output contract",
            expected={
                "output_kind",
                "schema",
                "schema_digest",
                "view_kind",
                "catalog_summary",
            },
        )
        raw_schema = _plain_json_mapping(
            output_contract["schema"],
            "temporal evidence output schema",
        )
        schema = TemporalOutputSchema.from_mapping(raw_schema)
        if schema.to_dict() != raw_schema:
            raise TemporalQualityEvidenceError(
                "temporal evidence output schema is not canonical"
            )
        output_schema_digest = _digest(
            output_contract["schema_digest"],
            "output_schema_digest",
        )
        if _sha256(raw_schema) != output_schema_digest:
            raise TemporalQualityEvidenceError(
                "temporal evidence output schema digest mismatch"
            )
        output_kind = _text(
            output_contract["output_kind"],
            "output_kind",
        )
        view_kind = _text(
            output_contract["view_kind"],
            "view_kind",
        )
        if (
            output_kind != schema.output_kind
            or view_kind != schema.preferred_presentation.value
            or view_kind
            not in {
                item.value for item in schema.presentation_kinds
            }
            or schema.alignment.value != selection_kind
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence output schema/capability mismatch"
            )
        matching_provenance_schemas = [
            item
            for item in raw_provenance_schemas
            if isinstance(item, Mapping)
            and item.get("output_kind") == output_kind
        ]
        if len(matching_provenance_schemas) != 1:
            raise TemporalQualityEvidenceError(
                "temporal evidence has no unique persisted output schema"
            )
        persisted_schema_payload = _plain_json_mapping(
            matching_provenance_schemas[0],
            "temporal evidence persisted output schema",
        )
        persisted_schema = TemporalOutputSchema.from_mapping(
            persisted_schema_payload
        )
        if (
            persisted_schema.to_dict() != persisted_schema_payload
            or _sha256(persisted_schema_payload) != output_schema_digest
            or persisted_schema.to_dict() != schema.to_dict()
        ):
            raise TemporalQualityEvidenceError(
                "temporal evidence persisted output schema mismatch"
            )

        evidence = _strict_mapping(
            payload["evidence"],
            field_name="temporal evidence projection",
            expected={
                "typed_presentation",
                "typed_presentation_digest",
                "observation_digest",
                "observation_count",
                "first_sequence",
                "last_sequence",
                "raw_payloads_included",
            },
        )
        if evidence["raw_payloads_included"] is not False:
            raise TemporalQualityEvidenceError(
                "quality intake rejects raw temporal payloads"
            )
        presentation = _plain_json_mapping(
            evidence["typed_presentation"],
            "typed_presentation",
        )
        allowed_presentation_fields = {
            "status",
            "view_kind",
            "output_kind",
            "schema_version",
            "alignment",
            "coordinate_space",
            "clock_domain",
            "input_kind",
            "input_start_frame",
            "input_end_frame",
            "anchor_frame",
            "columns",
            "rows",
            "series",
            "trajectory_points",
            "trajectory_gap_frames",
            "trajectory_kind",
            "calibration_required",
            "calibration_ref",
            "transform_2d_expected",
            "transform_2d",
            "pose_3d_expected",
            "pose_3d",
            "issue_codes",
            "message",
        }
        unexpected_presentation = (
            set(presentation) - allowed_presentation_fields
        )
        if unexpected_presentation:
            raise TemporalQualityEvidenceError(
                "typed_presentation has unexpected fields: "
                f"{sorted(unexpected_presentation)}"
            )
        presentation_digest = _digest(
            evidence["typed_presentation_digest"],
            "typed_presentation_digest",
        )
        if _sha256(presentation) != presentation_digest:
            raise TemporalQualityEvidenceError(
                "typed presentation digest mismatch"
            )
        exact_presentation = {
            "status": "ready",
            "view_kind": view_kind,
            "output_kind": output_kind,
            "schema_version": schema.schema_version,
            "alignment": schema.alignment.value,
            "coordinate_space": schema.coordinate_space,
            "clock_domain": schema.clock_domain,
            "input_kind": selection_kind,
            "input_start_frame": start_frame,
            "input_end_frame": end_frame,
            "anchor_frame": anchor_frame,
        }
        for name, expected in exact_presentation.items():
            if presentation.get(name) != expected:
                raise TemporalQualityEvidenceError(
                    f"typed presentation {name} mismatch"
                )
        issue_codes = presentation.get("issue_codes", [])
        if not isinstance(issue_codes, list) or issue_codes:
            raise TemporalQualityEvidenceError(
                "typed presentation contains unresolved issues"
            )
        for name in ("rows", "series", "trajectory_points"):
            if not isinstance(presentation.get(name), list):
                raise TemporalQualityEvidenceError(
                    f"typed presentation {name} must be a list"
                )
        expected_columns = [
            {
                "path": item.path,
                "label": item.label,
                "value_kind": item.value_kind.value,
                "unit": item.unit,
            }
            for item in schema.fields
        ]
        if presentation.get("columns") != expected_columns:
            raise TemporalQualityEvidenceError(
                "typed presentation columns/schema mismatch"
            )
        has_values = {
            "table": bool(presentation.get("rows")),
            "plot": any(
                item.get("points")
                for item in presentation.get("series", [])
                if isinstance(item, Mapping)
            ),
            "trajectory": bool(
                presentation.get("trajectory_points")
            ),
        }.get(view_kind, False)
        if not has_values:
            raise TemporalQualityEvidenceError(
                "typed presentation contains no selected values"
            )
        observation_count = _positive_int(
            evidence["observation_count"],
            "observation_count",
        )
        if observation_count > _TEMPORAL_EVIDENCE_MAX_OBSERVATIONS:
            raise TemporalQualityEvidenceError(
                "temporal evidence observation count exceeds its budget"
            )
        observation_digest = _digest(
            evidence["observation_digest"],
            "observation_digest",
        )
        first_sequence = _non_negative_int(
            evidence["first_sequence"],
            "first_sequence",
        )
        last_sequence = _non_negative_int(
            evidence["last_sequence"],
            "last_sequence",
        )
        if last_sequence < first_sequence:
            raise TemporalQualityEvidenceError(
                "temporal evidence sequence bounds are invalid"
            )

        return CVQualityEvidenceRef(
            artifact_kind=payload["artifact_kind"],
            artifact_ref=(
                "temporal-evidence:sha256:" + content_digest
            ),
            content_digest="sha256:" + content_digest,
            project_ref=project_ref,
            project_revision=project_revision,
            timeline_id=timeline_id,
            timeline_revision=timeline_revision,
            run_id=run_id,
            processor_id=processor_id,
            implementation_id=implementation_id,
            runtime_id=runtime_id,
            input_snapshot_hash="sha256:" + input_snapshot_hash,
            config_hash="sha256:" + config_hash,
            recipe_hash="sha256:" + recipe_hash,
            selection_kind=selection_kind,
            start_frame=start_frame,
            end_frame=end_frame,
            anchor_frame=anchor_frame,
            output_kind=output_kind,
            output_schema_version=schema.schema_version,
            output_schema_digest="sha256:" + output_schema_digest,
            alignment=schema.alignment.value,
            coordinate_space=schema.coordinate_space,
            clock_domain=schema.clock_domain,
            view_kind=view_kind,
            typed_presentation_digest=(
                "sha256:" + presentation_digest
            ),
            observation_digest="sha256:" + observation_digest,
            observation_count=observation_count,
        )
    except TemporalQualityEvidenceError:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise TemporalQualityEvidenceError(
            f"temporal evidence contract mismatch: {exc}"
        ) from exc


def build_not_evaluated_temporal_record(
    evidence: CVQualityEvidenceRef,
    *,
    capability_key: str,
    created_at_utc: str,
    valid_from_utc: str,
    valid_until_utc: str = "",
    code_identity_ref: str = "",
    build_manifest_ref: str = "",
    environment_profile_ref: str = "",
    model_manifest_refs: tuple[str, ...] = (),
    settings_snapshot_ref: str = "",
    executor_ref: str,
    supersedes_record_ref: str = "",
) -> CVQualityQualificationRecord:
    """Register verified evidence without inventing an evaluation verdict."""

    if not isinstance(evidence, CVQualityEvidenceRef):
        raise TypeError("evidence must be a CVQualityEvidenceRef")
    assessment = CVQualityAssessment(
        evaluation_state=CVQualityEvaluationState.NOT_EVALUATED,
        decision=CVQualityDecision.NOT_EVALUATED,
        evidence_refs=(evidence,),
        issue_codes=("quality.evaluation_not_run",),
    )
    return CVQualityQualificationRecord(
        capability_key=capability_key,
        assessment=assessment,
        created_at_utc=created_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        environment_profile_ref=environment_profile_ref,
        model_manifest_refs=model_manifest_refs,
        settings_snapshot_ref=settings_snapshot_ref,
        executor_ref=executor_ref,
        supersedes_record_ref=supersedes_record_ref,
    )


__all__ = [
    "TemporalQualityEvidenceError",
    "build_not_evaluated_temporal_record",
    "read_temporal_evidence_bytes",
    "read_temporal_evidence_mapping",
]
