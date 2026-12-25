from dataclasses import replace
import hashlib
import json

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelineMappingService,
    TimelinePlacement,
)
from screen_selector.cv.quality import (
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityRecordReadStatus,
    TemporalQualityEvidenceError,
    build_not_evaluated_temporal_record,
    canonical_quality_record_bytes,
    decode_quality_record_bytes,
    publish_quality_record,
    read_quality_record_path,
    read_temporal_evidence_bytes,
)
from screen_selector.cv.result_store.temporal_store import StoredRunStatus, TemporalRunStoreService
from screen_selector.cv.sequences.adapters.evidence_handoff import (
    SequenceEvidenceHandoffAdapter,
)
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequenceScope,
    SequenceSelection,
    SequenceTimelineSampleRef,
)
from screen_selector.cv.sequences.profile_projection import (
    build_default_sequence_profiles,
)
from screen_selector.cv.temporal import (
    TemporalObservation,
    TemporalProjectBinding,
    TemporalRunSpec,
)
from screen_selector.cv.temporal.execution_recipe import (
    build_temporal_execution_recipe,
)
from screen_selector.cv.temporal.export import (
    TEMPORAL_EVIDENCE_HANDOFF_JSON_ROLE,
    TemporalArtifactExportService,
    TemporalEvidenceHandoffError,
    TemporalEvidenceHandoffRequest,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.temporal.service import (
    stable_config_hash,
    stable_input_snapshot_hash,
)


def _store(tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer = store.create_writer(
        run_id="run", processor_id="tracker", input_snapshot_id="snapshot",
        input_snapshot_hash="input", config_hash="config", requested_count=1,
        input_snapshot={"entries": [{"sequence_number": 0, "source_frame_ref": ref.to_dict()}]},
        config_snapshot={"params": {}}, provenance={"implementation_id": "test"},
    )
    writer.start()
    writer.append_observations((TemporalObservation(0, ref, "track_observation", {"track_id": "t", "bbox": [2, 3, 8, 9], "state": "tracked"}),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    return store


def test_neutral_json_and_annotated_preview_export_from_query(tmp_path):
    store = _store(tmp_path)
    service = TemporalArtifactExportService(store.query_service())
    json_path = service.export_neutral_json("run", tmp_path / "run.json")
    mapping = TimelineMappingService(
        timeline_id="timeline", timeline_revision=1,
        clips=({"clip_id": "clip", "asset_id": "asset", "asset_revision_id": "revision", "start_frame": 0, "end_frame": 0, "source_start_frame": 0, "frame_count": 1},),
    )
    video_path = service.export_annotated_preview(
        "run", tmp_path / "preview.avi", mapping_service=mapping,
        frame_getter=lambda _index, _color: np.zeros((32, 32, 3), np.uint8),
        start_frame=0, end_frame=0, fps=10,
    )

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["json_role"] == "screph_temporal_cv_neutral_export"
    assert payload["observations"][0]["source_frame_ref"]["asset_id"] == "asset"
    assert payload["run"]["provenance"]["implementation_id"] == "test"
    assert video_path.stat().st_size > 0


def _evidence_store(tmp_path):
    refs = tuple(
        SourceFrameRef(
            "asset",
            "revision",
            source_frame_ordinal=frame,
        )
        for frame in (2, 3)
    )
    entries = tuple(
        TemporalInputEntry(
            sequence,
            ref,
            TimelinePlacement(
                "timeline",
                7,
                "clip",
                sequence + 2,
                ref,
            ),
        )
        for sequence, ref in enumerate(refs)
    )
    snapshot = TemporalInputSnapshot(
        "snapshot-evidence",
        entries,
        "timeline",
        7,
    )
    schema = TemporalOutputSchema(
        output_kind="pair_metric",
        schema_version="test.pair_metric.v1",
        alignment=TemporalOutputAlignment.PAIR,
        presentation_kinds=(TemporalPresentationKind.PLOT,),
        preferred_presentation=TemporalPresentationKind.PLOT,
        coordinate_space="source_image_px",
        clock_domain="timeline_frame",
        fields=(
            TemporalOutputField(
                path="value",
                label="Value",
                value_kind=TemporalValueKind.FLOAT,
                unit="px/frame",
                plottable=True,
            ),
        ),
    )
    execution_provenance = {
        "implementation_id": "test.pair_metric.impl",
        "output_schemas": [schema.to_dict()],
    }
    run_spec = TemporalRunSpec(
        run_id="evidence-run",
        processor_id="pair-metric",
        input_snapshot=snapshot,
        project_binding=TemporalProjectBinding("project.screph", 5),
    )
    input_hash = stable_input_snapshot_hash(run_spec)
    config_hash = stable_config_hash(
        run_spec,
        execution_provenance,
    )
    recipe = build_temporal_execution_recipe(
        run_spec,
        input_snapshot_hash=input_hash,
        execution_provenance=execution_provenance,
    )
    input_payload = {
        "snapshot_id": snapshot.snapshot_id,
        "project_ref": "project.screph",
        "project_generation": 5,
        "timeline_id": "timeline",
        "timeline_revision": 7,
        "entries": [
            {
                "sequence_number": entry.sequence_number,
                "source_frame_ref": entry.source_frame_ref.to_dict(),
                "timeline_placement": entry.timeline_placement.to_dict(),
            }
            for entry in snapshot.entries
        ],
        "source_verification": {},
    }
    config_payload = {
        "processor_id": run_spec.processor_id,
        "project_binding": run_spec.project_binding.to_dict(),
        "params": {},
        "gap_policy": run_spec.gap_policy,
        "scope": run_spec.scope,
        "parameter_revision": 0,
        "direction": run_spec.direction,
        "stride": 1,
        "processing_scale": 1.0,
        "pre_roll_frames": 0,
        "post_roll_frames": 0,
        "execution_definition": {},
        "authored_recipe_digest": "",
        "compiled_plan_digest": "",
        "capability_plan": {},
        "execution_recipe": recipe,
        "execution_recipe_hash": recipe["recipe_hash"],
    }
    store = TemporalRunStoreService(tmp_path / "evidence-runs")
    writer = store.create_writer(
        run_id=run_spec.run_id,
        processor_id=run_spec.processor_id,
        input_snapshot_id=snapshot.snapshot_id,
        input_snapshot_hash=input_hash,
        config_hash=config_hash,
        requested_count=2,
        input_snapshot=input_payload,
        config_snapshot=config_payload,
        provenance={
            "runtime_id": "test.runtime.v1",
            **execution_provenance,
        },
    )
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                1,
                refs[1],
                "pair_metric",
                {
                    "schema_version": schema.schema_version,
                    "coordinate_space": schema.coordinate_space,
                    "clock_domain": schema.clock_domain,
                    "units": {"value": "px/frame"},
                    "value": 1.5,
                },
            ),
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    schema_digest = hashlib.sha256(
        json.dumps(
            schema.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    request = TemporalEvidenceHandoffRequest(
        run_id=run_spec.run_id,
        processor_id=run_spec.processor_id,
        project_ref="project.screph",
        project_revision=9,
        timeline_id="timeline",
        timeline_revision=7,
        input_snapshot_hash=input_hash,
        config_hash=config_hash,
        recipe_hash=recipe["recipe_hash"],
        implementation_id="test.pair_metric.impl",
        runtime_id="test.runtime.v1",
        selection_kind="pair",
        start_frame=2,
        end_frame=3,
        anchor_frame=3,
        output_kind=schema.output_kind,
        output_schema_version=schema.schema_version,
        output_schema_digest=schema_digest,
        alignment=schema.alignment.value,
        coordinate_space=schema.coordinate_space,
        clock_domain=schema.clock_domain,
        view_kind="plot",
        typed_presentation={
            "status": "ready",
            "view_kind": "plot",
            "output_kind": schema.output_kind,
            "schema_version": schema.schema_version,
            "alignment": "pair",
            "coordinate_space": schema.coordinate_space,
            "clock_domain": schema.clock_domain,
            "input_kind": "pair",
            "input_start_frame": 2,
            "input_end_frame": 3,
            "anchor_frame": 3,
            "columns": [
                {
                    "path": "value",
                    "label": "Value",
                    "value_kind": "float",
                    "unit": "px/frame",
                }
            ],
            "rows": [
                {
                    "timeline_frame_index": 3,
                    "sequence_number": 1,
                    "values": [1.5],
                    "selected": True,
                    "empty": False,
                }
            ],
            "series": [
                {
                    "path": "value",
                    "label": "Value",
                    "unit": "px/frame",
                    "points": [
                        {
                            "timeline_frame_index": 3,
                            "sequence_number": 1,
                            "value": 1.5,
                            "selected": True,
                        }
                    ],
                }
            ],
            "trajectory_points": [],
            "issue_codes": [],
        },
    )
    return store, request


def test_typed_evidence_handoff_is_bounded_verified_and_deterministic(
    tmp_path,
):
    store, request = _evidence_store(tmp_path)
    service = TemporalArtifactExportService(store.query_service())

    first = service.export_evidence_handoff(
        request,
        tmp_path / "first.evidence.json",
    )
    second = service.export_evidence_handoff(
        request,
        tmp_path / "second.evidence.json",
    )

    payload = json.loads(first.path.read_text(encoding="utf-8"))
    assert payload["json_role"] == TEMPORAL_EVIDENCE_HANDOFF_JSON_ROLE
    assert payload["qualification_status"] == "not_evaluated"
    assert payload["selection"]["source_entries"][1][
        "timeline_placement"
    ]["timeline_frame_index"] == 3
    assert payload["evidence"]["typed_presentation"]["series"][0][
        "points"
    ][0]["value"] == 1.5
    assert payload["evidence"]["raw_payloads_included"] is False
    assert "payload" not in payload["evidence"]
    assert first.observation_count == 1
    assert first.selected_frame_count == 2
    assert first.content_digest == second.content_digest
    assert first.file_sha256 == second.file_sha256

    mismatched = replace(
        request,
        coordinate_space="plausible_but_wrong_space",
    )
    with np.testing.assert_raises(TemporalEvidenceHandoffError):
        service.export_evidence_handoff(
            mismatched,
            tmp_path / "must-not-exist.json",
        )
    assert not (tmp_path / "must-not-exist.json").exists()


def test_plan40_owner_intakes_typed_evidence_without_inventing_verdict(
    tmp_path,
):
    store, request = _evidence_store(tmp_path)
    receipt = TemporalArtifactExportService(
        store.query_service()
    ).export_evidence_handoff(
        request,
        tmp_path / "quality-input.evidence.json",
    )

    evidence = read_temporal_evidence_bytes(receipt.path.read_bytes())
    record = build_not_evaluated_temporal_record(
        evidence,
        capability_key="cv.temporal.pair_metric",
        created_at_utc="2026-07-29T12:00:00Z",
        valid_from_utc="2026-07-29T12:00:00Z",
        executor_ref="plan40.temporal_evidence_intake.v1",
    )
    restored = decode_quality_record_bytes(
        canonical_quality_record_bytes(record)
    )
    quality_receipt = publish_quality_record(
        restored,
        tmp_path / "qualification.json",
    )
    persisted = read_quality_record_path(
        quality_receipt.path,
        expected_ref=record.record_ref,
    )

    assert evidence.content_digest == (
        "sha256:" + receipt.content_digest
    )
    assert evidence.run_id == request.run_id
    assert evidence.output_schema_digest == (
        "sha256:" + request.output_schema_digest
    )
    assert restored == record
    assert restored.assessment.evaluation_state is (
        CVQualityEvaluationState.NOT_EVALUATED
    )
    assert restored.assessment.decision is (
        CVQualityDecision.NOT_EVALUATED
    )
    assert not restored.assessment.metric_observations
    assert persisted.status is CVQualityRecordReadStatus.AVAILABLE
    assert persisted.record == record


@pytest.mark.parametrize(
    "mismatch",
    ("unit", "coordinate_space", "clock_domain", "persisted_schema"),
)
def test_plan40_temporal_intake_rejects_rehashed_schema_mismatch(
    tmp_path,
    mismatch,
):
    store, request = _evidence_store(tmp_path)
    receipt = TemporalArtifactExportService(
        store.query_service()
    ).export_evidence_handoff(
        request,
        tmp_path / f"mismatch-{mismatch}.evidence.json",
    )
    payload = json.loads(receipt.path.read_text(encoding="utf-8"))

    if mismatch == "unit":
        payload["output_contract"]["schema"]["fields"][0]["unit"] = "m/s"
        payload["output_contract"]["schema_digest"] = hashlib.sha256(
            json.dumps(
                payload["output_contract"]["schema"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    elif mismatch != "persisted_schema":
        payload["evidence"]["typed_presentation"][mismatch] = (
            "plausible_but_wrong"
        )
        payload["evidence"]["typed_presentation_digest"] = hashlib.sha256(
            json.dumps(
                payload["evidence"]["typed_presentation"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    else:
        payload["output_contract"]["schema"]["coordinate_space"] = (
            "plausible_but_wrong_space"
        )
        payload["evidence"]["typed_presentation"]["coordinate_space"] = (
            "plausible_but_wrong_space"
        )
        payload["output_contract"]["schema_digest"] = hashlib.sha256(
            json.dumps(
                payload["output_contract"]["schema"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        payload["evidence"]["typed_presentation_digest"] = hashlib.sha256(
            json.dumps(
                payload["evidence"]["typed_presentation"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    body = dict(payload)
    body.pop("integrity")
    payload["integrity"]["content_digest"] = hashlib.sha256(
        json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()

    with pytest.raises(TemporalQualityEvidenceError, match="mismatch"):
        read_temporal_evidence_bytes(
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )


def test_sequence_adapter_to_temporal_owner_publishes_exact_typed_pair(
    tmp_path,
):
    store, _request = _evidence_store(tmp_path)
    temporal_query = store.query_service()
    sequence_query = SequenceResultQueryAdapter(
        temporal_query,
        require_output_schema_presentation=True,
    )
    context = SequenceContext(
        project_ref="project.screph",
        project_revision=9,
        timeline_id="timeline",
        timeline_revision=7,
        source_frame_count=4,
        scope=SequenceScope(2, 3, 3),
        source_snapshot_ref="snapshot-evidence",
    )
    reference = SequenceTimelineSampleRef(
        context.digest,
        "timeline",
        7,
        2,
    )
    target = SequenceTimelineSampleRef(
        context.digest,
        "timeline",
        7,
        3,
    )
    pair = SequenceFramePairRef(
        reference,
        target,
        SequenceInputAnchorRole.TARGET,
    )
    selection = SequenceSelection(
        context_digest=context.digest,
        revision=0,
        run_id="evidence-run",
        timeline_frame_index=3,
        input_ref=pair,
    )
    presentation = sequence_query.query_context_presentation(
        context,
        "evidence-run",
        max_points=2,
        viewport=(2, 3),
        selection=selection,
    )
    assert presentation.status.value == "ready"
    detail = sequence_query.get_context_run_detail(
        context,
        "evidence-run",
    )
    adapter = SequenceEvidenceHandoffAdapter(
        sequence_query,
        TemporalArtifactExportService(temporal_query),
    )

    receipt = adapter.export(
        context,
        build_default_sequence_profiles()[0],
        detail,
        selection,
        presentation,
        tmp_path / "adapter.evidence.json",
    )

    payload = json.loads(receipt.path.read_text(encoding="utf-8"))
    assert payload["selection"]["kind"] == "pair"
    assert payload["selection"]["start_frame"] == 2
    assert payload["selection"]["end_frame"] == 3
    assert payload["output_contract"]["view_kind"] == "plot"
    assert payload["evidence"]["typed_presentation"]["output_kind"] == (
        "pair_metric"
    )
    assert payload["evidence"]["raw_payloads_included"] is False
    assert receipt.file_sha256 == hashlib.sha256(
        receipt.path.read_bytes()
    ).hexdigest()
