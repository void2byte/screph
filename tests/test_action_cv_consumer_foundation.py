from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDockWidget, QTabWidget, QWidget

from llm.core.contracts import LLMInvokeResponse, LLMUsage
from llm.core.profiles import LLMProfileService
from vision.auto_tune.config import CV_VLM_TRANSPORT_TIMEOUT_SECONDS
from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.cv.action_consumer.domain import (
    CAPTURE_FRAME_PX,
    ROI_PX,
    SCREEN_PX,
    ActionBundle,
    ActionCvArtifactLayout,
    ActionCvDiagnostic,
    ActionCvPlan,
    ActionCvRun,
    ActionCvSessionManifest,
    ActionEvent,
    ActionImageRef,
    ActionTargetCandidate,
    CoordinateTransform,
    Point,
    Rect,
    ReviewDecision,
    screen_to_capture_transform,
)
from screen_selector.cv.action_consumer.cli import main as action_cv_cli_main
from screen_selector.cv.action_consumer.deterministic import (
    ActionDeterministicCandidateRunner,
)
from screen_selector.cv.action_consumer.ingestion import (
    ActionBundleReader,
    ActionCvInputBuilder,
)
from screen_selector.cv.action_consumer.exports import (
    ActionCvAcceptedCandidateExporter,
    ActionCvExportValidationError,
    ActionCvProjectGraphImporter,
)
from screen_selector.cv.action_consumer.llm import (
    ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE,
    IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED,
    ActionCvLiteLlmClient,
    ActionLlmImageRef,
    ActionLlmClientResponse,
    ActionLlmLabelingRequest,
    ActionLlmPlanningQueue,
    ActionLlmPlanResponseParser,
    ActionLlmRequestBuilder,
    build_visual_attachment,
    build_action_cv_method_catalog,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.action_consumer.review import ActionCvReviewStore
from screen_selector.cv.action_consumer.runtime import ActionCvPlanRunner
from screen_selector.cv.action_consumer.service import (
    ActionCvConsumerRunConfig,
    reset_action_cv_artifacts,
    run_action_cv_consumer_session,
)
from screen_selector.cv.action_consumer import service as action_cv_service
from screen_selector.cv.action_consumer.ui import (
    ActionCvReviewPanel,
    build_action_cv_status,
)
from screen_selector.cv.action_consumer.ui.debug_adapter import (
    build_action_cv_llm_debug_payload,
)
from screen_selector.cv.action_consumer.ui import debug_adapter as action_cv_debug_adapter
from screen_selector.cv.llm_debug import LlmCvDecisionDebugView
from screen_selector.cv.methods.core import registry as cv_method_registry
from screen_selector.cv.methods.core.nodes import PromptSegmentationMethod
from screen_selector.cv.methods.core.types import CVResult

pytestmark = pytest.mark.usefixtures("qapp")


def test_coordinate_transform_maps_screen_point_to_capture_frame():
    transform = CoordinateTransform(
        "screen_to_frame",
        SCREEN_PX,
        CAPTURE_FRAME_PX,
        offset_x=-100,
        offset_y=-50,
    )

    point = transform.map_point(Point(125, 70, SCREEN_PX))
    assert point == Point(25, 20, CAPTURE_FRAME_PX)
    assert transform.inverse().map_point(point) == Point(125, 70, SCREEN_PX)

    rect = transform.map_rect(Rect(100, 50, 20, 10, SCREEN_PX))
    assert rect == Rect(0, 0, 20, 10, CAPTURE_FRAME_PX)

    with pytest.raises(ValueError):
        transform.map_point(Point(1, 2, ROI_PX))


def test_action_bundle_serialization_roundtrip_maps_target_point():
    frame = ActionImageRef.from_dict(
        {
            "phase": "action",
            "frame_index": 0,
            "frame_id": "frm_000001",
            "event_id": "evt_000001",
            "event_type": "mouse_button_down",
            "time_ms": 15,
            "storage_mode": "disk_images",
            "path": "series/frame.png",
            "region": {"x": 100, "y": 50, "width": 200, "height": 100},
        }
    )
    bundle = ActionBundle(
        action_id="act_000001",
        event=ActionEvent.from_dict(
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 15,
                "x": 130,
                "y": 90,
            }
        ),
        frames=(frame,),
        transforms=(screen_to_capture_transform(frame.region),),
        diagnostics=(
            ActionCvDiagnostic(
                code="example",
                message="example diagnostic",
                severity="info",
            ),
        ),
    )

    restored = ActionBundle.from_dict(bundle.to_dict())

    assert restored.json_role == "action_cv_bundle"
    assert restored.durable_image_count == 1
    assert restored.frames[0].frame_index == 0
    assert restored.target_point(CAPTURE_FRAME_PX) == Point(30, 40, CAPTURE_FRAME_PX)


def test_action_cv_artifact_layout_and_manifest_roundtrip(tmp_path):
    layout = ActionCvArtifactLayout.for_recording(tmp_path)
    layout.ensure()

    assert layout.manifest_path.parent == tmp_path / "action_cv"
    assert layout.llm_requests_dir.exists()
    assert layout.review_dir.exists()

    manifest = ActionCvSessionManifest.empty(
        "session_001",
        source_recording_dir=str(tmp_path),
    )
    restored = ActionCvSessionManifest.from_dict(manifest.to_dict())

    assert restored.session_id == "session_001"
    assert restored.json_role == "action_cv_session_manifest"
    assert restored.source_recording_dir == str(tmp_path)


def test_reader_reads_top_level_sidecars_and_resolves_disk_frames(tmp_path):
    image_path = tmp_path / "series" / "frame.png"
    image_path.parent.mkdir()
    image_path.write_bytes(b"not-a-real-png-but-present")
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 110,
                "y": 60,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            _frame_row("before", 0, image_path),
            _frame_row("action", 1, image_path),
            _frame_row("after", 2, image_path),
        ],
    )

    result = ActionBundleReader(
        tmp_path,
        allow_legacy_automation_context=True,
    ).read()

    assert result.action_count == 1
    assert result.source_paths["action_events"] == "action_events.jsonl"
    bundle = result.bundles[0]
    assert [frame.phase for frame in bundle.frames] == ["before", "action", "after"]
    assert bundle.durable_image_count == 3
    assert bundle.target_point(CAPTURE_FRAME_PX) == Point(10, 10, CAPTURE_FRAME_PX)
    assert not _codes(bundle.diagnostics)


def test_reader_reports_ram_frames_without_durable_paths(tmp_path):
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 100,
                "x": 10,
                "y": 20,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                "frame_index": 0,
                "frame_id": "frm_000001",
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "mouse_button_down",
                "time_ms": 100,
                "capture_elapsed_ms": 105,
                "capture_latency_ms": 5,
                "storage_mode": "ram_images",
                "region": {"x": 0, "y": 0, "width": 100, "height": 100},
            }
        ],
    )

    bundle = ActionBundleReader(tmp_path).read().bundles[0]

    assert bundle.durable_image_count == 0
    assert "frame_not_materialized" in _codes(bundle.diagnostics)


def test_reader_reads_automation_context_when_top_level_sidecars_are_absent(tmp_path):
    image_path = tmp_path / "automation_context" / "frames" / "frame.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"present")
    raw_dir = tmp_path / "automation_context" / "raw"
    raw_dir.mkdir()
    _write_json(
        tmp_path / "automation_context" / "manifest.json",
        {
            "schema_version": 1,
            "artifacts": {
                "raw_events": "raw/events_000001.jsonl",
                "frame_index": "frames/frame_index.jsonl",
            },
        },
    )
    _write_jsonl(
        raw_dir / "events_000001.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "A",
                "time_ms": 42,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "automation_context" / "frames" / "frame_index.jsonl",
        [_frame_row("action", 0, image_path, event_type="key_down")],
    )

    result = ActionBundleReader(
        tmp_path,
        allow_legacy_automation_context=True,
    ).read()

    assert result.action_count == 1
    assert (
        result.source_paths["automation_manifest"] == "automation_context/manifest.json"
    )
    assert result.source_paths["action_events"] == (
        "automation_context/raw/events_000001.jsonl"
    )
    assert result.bundles[0].event.key == "A"


def test_reader_reconstructs_events_from_task_trace_when_raw_events_disabled(tmp_path):
    frames_dir = tmp_path / "automation_context" / "frames"
    derived_dir = tmp_path / "automation_context" / "derived"
    frames_dir.mkdir(parents=True)
    derived_dir.mkdir()
    _write_json(
        tmp_path / "automation_context" / "manifest.json",
        {
            "schema_version": 1,
            "raw_events_exported": False,
            "artifacts": {
                "frame_index": "frames/frame_index.jsonl",
                "task_trace": "derived/task_trace.json",
            },
        },
    )
    _write_json(
        derived_dir / "task_trace.json",
        {
            "schema_version": 1,
            "steps": [
                {
                    "step_id": "step_000001",
                    "kind": "pointer",
                    "action_id": "act_000001",
                    "source_event_ids": ["evt_000001"],
                    "time_range_ms": [200, 200],
                    "event": {
                        "type": "mouse_button_up",
                        "button": "left",
                        "x": 20,
                        "y": 25,
                    },
                }
            ],
        },
    )
    _write_jsonl(
        frames_dir / "frame_index.jsonl",
        [_frame_row("action", 0, "", storage_mode="ram_images")],
    )

    result = ActionBundleReader(
        tmp_path,
        allow_legacy_automation_context=True,
    ).read()

    assert result.bundles[0].event.event_id == "evt_000001"
    assert result.bundles[0].event.time_ms == 200
    assert "action_events_reconstructed_from_task_trace" in _codes(result.diagnostics)


def test_reader_requires_current_top_level_sidecars_by_default(tmp_path):
    raw_dir = tmp_path / "automation_context" / "raw"
    frames_dir = tmp_path / "automation_context" / "frames"
    raw_dir.mkdir(parents=True)
    frames_dir.mkdir(parents=True)
    _write_json(
        tmp_path / "automation_context" / "manifest.json",
        {
            "schema_version": 1,
            "artifacts": {
                "raw_events": "raw/events_000001.jsonl",
                "frame_index": "frames/frame_index.jsonl",
            },
        },
    )
    _write_jsonl(raw_dir / "events_000001.jsonl", [])
    _write_jsonl(frames_dir / "frame_index.jsonl", [])

    result = ActionBundleReader(tmp_path).read()

    assert result.action_count == 0
    assert "action_events_missing" in _codes(result.diagnostics)
    assert "action_frame_index_missing" in _codes(result.diagnostics)


def test_reader_reports_jsonl_line_number_for_invalid_sidecar(tmp_path):
    (tmp_path / "action_events.jsonl").write_text("{bad json}\n", encoding="utf-8")
    (tmp_path / "action_frame_index.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="line 1"):
        ActionBundleReader(tmp_path).read()


def test_input_builder_writes_materialized_inputs_manifest_bundles_and_jobs(tmp_path):
    image_path = _session_with_single_action(tmp_path)

    result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)

    assert result.dry_run is False
    assert result.materializations[0].status == "copied"
    assert image_path.read_bytes() == b"source-frame"
    materialized_path = (
        tmp_path / "action_cv" / result.materializations[0].materialized_path
    )
    assert materialized_path.exists()
    assert materialized_path.read_bytes() == b"source-frame"

    manifest = json.loads(
        (tmp_path / "action_cv" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["stats"]["actions_total"] == 1
    assert manifest["stats"]["durable_frames_total"] == 1
    assert manifest["artifacts"]["input"] == "input/"

    bundle_payload = json.loads(
        (tmp_path / "action_cv" / "bundles" / "act_000001.json").read_text(
            encoding="utf-8"
        )
    )
    assert bundle_payload["frames"][0]["path"].startswith("input/act_000001/")
    assert bundle_payload["frames"][0]["original_path"] == "series/frame.png"

    jobs = (tmp_path / "action_cv" / "jobs" / "jobs_000001.jsonl").read_text(
        encoding="utf-8"
    )
    assert '"action_id": "act_000001"' in jobs


def test_input_builder_dry_run_reports_planned_copy_without_writing(tmp_path):
    _session_with_single_action(tmp_path)

    result = ActionCvInputBuilder(tmp_path).build()

    assert result.dry_run is True
    assert result.materializations[0].status == "would_copy"
    assert result.bundles[0].frames[0].path.startswith("input/act_000001/")
    assert not (tmp_path / "action_cv").exists()


def test_input_builder_saves_ram_frame_from_live_provider(tmp_path):
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 100,
                "x": 10,
                "y": 20,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                "frame_index": 0,
                "frame_id": "frm_000001",
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "mouse_button_down",
                "time_ms": 100,
                "capture_elapsed_ms": 105,
                "capture_latency_ms": 5,
                "storage_mode": "ram_images",
            }
        ],
    )

    result = ActionCvInputBuilder(
        tmp_path,
        frame_provider=_FakeFrameProvider(),
    ).build(write_artifacts=True)

    assert result.materializations[0].status == "saved_live_frame"
    materialized_path = (
        tmp_path / "action_cv" / result.materializations[0].materialized_path
    )
    assert materialized_path.read_bytes() == b"live-frame"


def test_input_builder_reports_missing_live_provider_for_ram_frame(tmp_path):
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 100,
                "x": 10,
                "y": 20,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                "frame_index": 0,
                "frame_id": "frm_000001",
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "mouse_button_down",
                "time_ms": 100,
                "capture_elapsed_ms": 105,
                "capture_latency_ms": 5,
                "storage_mode": "ram_images",
            }
        ],
    )

    result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)

    assert result.has_errors is True
    assert result.materializations[0].status == "requires_live_frame"
    assert "frame_materialization_requires_live_frame" in _codes(result.diagnostics)


def test_cli_json_dry_run_outputs_summary_without_writing(tmp_path, capsys):
    _session_with_single_action(tmp_path)

    exit_code = action_cv_cli_main([str(tmp_path), "--json"])
    output = capsys.readouterr().out
    payload = json.loads(output)

    assert exit_code == 0
    assert payload["dry_run"] is True
    assert payload["stats"]["actions_total"] == 1
    assert payload["materializations"][0]["status"] == "would_copy"
    assert not (tmp_path / "action_cv").exists()


@pytest.mark.parametrize(
    "legacy_flag",
    ["--import-legacy-automation-context", "--legacy-input"],
)
def test_cli_accepts_explicit_legacy_automation_import_aliases(
    tmp_path,
    capsys,
    legacy_flag,
):
    image_path = tmp_path / "automation_context" / "frames" / "frame.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"legacy-frame")
    raw_dir = tmp_path / "automation_context" / "raw"
    raw_dir.mkdir()
    _write_json(
        tmp_path / "automation_context" / "manifest.json",
        {
            "schema_version": 1,
            "artifacts": {
                "raw_events": "raw/events_000001.jsonl",
                "frame_index": "frames/frame_index.jsonl",
            },
        },
    )
    _write_jsonl(
        raw_dir / "events_000001.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "A",
                "time_ms": 42,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "automation_context" / "frames" / "frame_index.jsonl",
        [_frame_row("action", 0, image_path, event_type="key_down")],
    )

    exit_code = action_cv_cli_main([str(tmp_path), legacy_flag, "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["stats"]["actions_total"] == 1
    assert payload["source_paths"]["automation_manifest"] == (
        "automation_context/manifest.json"
    )
    diagnostic_codes = {item["code"] for item in payload["diagnostics"]}
    if legacy_flag == "--legacy-input":
        assert "deprecated_cli_alias_used" in diagnostic_codes
        diagnostic = next(
            item
            for item in payload["diagnostics"]
            if item["code"] == "deprecated_cli_alias_used"
        )
        assert diagnostic["details"]["canonical"] == (
            "--import-legacy-automation-context"
        )
        assert diagnostic["details"]["remove_after_schema_version"] == "0.2.0"
    else:
        assert "deprecated_cli_alias_used" not in diagnostic_codes


def test_deterministic_runner_writes_candidates_overlay_and_run_artifacts(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)

    results = ActionDeterministicCandidateRunner(
        tmp_path,
        build_result.layout,
    ).run_bundles(build_result.bundles, write_artifacts=True)

    assert len(results) == 1
    run = results[0].run
    assert run.status == "needs_review"
    assert run.candidates
    top = run.candidates[0]
    assert top.bbox is not None
    assert top.score > 0.2
    assert top.bbox.contains(Point(100, 75, CAPTURE_FRAME_PX))

    run_dir = tmp_path / "action_cv" / "runs" / "act_000001"
    assert (run_dir / "run-000001.json").exists()
    assert (run_dir / "candidates.jsonl").exists()
    assert (run_dir / "overlay.png").exists()
    assert (run_dir / "candidate_bbox_mask.png").exists()
    assert (run_dir / "method_trace.json").exists()
    diagnostics = json.loads(
        (
            tmp_path / "action_cv" / "diagnostics" / "deterministic_candidates.json"
        ).read_text(encoding="utf-8")
    )
    assert diagnostics["runs"][0]["run"]["action_id"] == "act_000001"


def test_deterministic_runner_reports_keyboard_action_without_point(tmp_path):
    image_path = tmp_path / "series" / "frame.png"
    image_path.parent.mkdir()
    _write_png_with_rectangle(image_path)
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "A",
                "time_ms": 100,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [_frame_row("action", 0, "series/frame.png", event_type="key_down")],
    )
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)

    result = ActionDeterministicCandidateRunner(
        tmp_path,
        build_result.layout,
    ).run_bundle(build_result.bundles[0])

    assert result.run.status == "failed_retryable"
    assert "action_point_missing" in _codes(result.diagnostics)


def test_cli_write_and_run_deterministic_outputs_candidates(tmp_path, capsys):
    _session_with_clickable_rectangle(tmp_path)

    exit_code = action_cv_cli_main(
        [str(tmp_path), "--write", "--run-deterministic", "--json"]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["dry_run"] is False
    assert payload["deterministic_runs"][0]["run"]["candidates"]
    assert (
        tmp_path / "action_cv" / "runs" / "act_000001" / "candidates.jsonl"
    ).exists()


def test_headless_plan_runner_executes_pipeline_and_writes_run_artifacts(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    plan = _contours_plan()

    result = ActionCvPlanRunner(
        tmp_path,
        build_result.layout,
    ).run_plan(build_result.bundles[0], plan, write_artifacts=True)

    assert result.run.status == "needs_review"
    assert result.candidates
    assert result.candidates[0].bbox is not None
    assert result.candidates[0].bbox.contains(Point(100, 75, CAPTURE_FRAME_PX))

    run_dir = tmp_path / "action_cv" / "runs" / "act_000001"
    assert (tmp_path / "action_cv" / "plans" / "plan_000001.json").exists()
    assert (run_dir / "plan_plan_000001_000001.json").exists()
    assert (run_dir / "candidates.plan_plan_000001_000001.jsonl").exists()
    assert (run_dir / "overlay.plan_plan_000001_000001.png").exists()
    assert (run_dir / "candidate_bbox_mask.plan_plan_000001_000001.png").exists()
    trace_payload = json.loads(
        (run_dir / "method_trace.plan_plan_000001_000001.json").read_text(
            encoding="utf-8"
        )
    )
    assert trace_payload[0]["type"] == "contours_detect"
    assert "qimg" not in trace_payload[0]
    summary = json.loads(
        (tmp_path / "action_cv" / "diagnostics" / "plan_runs.json").read_text(
            encoding="utf-8"
        )
    )
    assert summary["runs"][0]["plan_id"] == "plan_000001"


def test_headless_plan_runner_compacts_long_artifact_names(
    tmp_path,
):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    base_plan = _contours_plan()
    long_plan_id = "plan_" + ("descriptive_pipeline_" * 5)
    plan = ActionCvPlan(
        plan_id=long_plan_id,
        action_id=base_plan.action_id,
        planner=base_plan.planner,
        roi=base_plan.roi,
        steps=base_plan.steps,
    )

    result = ActionCvPlanRunner(
        tmp_path,
        build_result.layout,
    ).run_plan(build_result.bundles[0], plan, write_artifacts=True)

    action_cv_root = tmp_path / "action_cv"
    assert result.run.run_id.endswith("_000001")
    assert all(
        len(path.name) <= 48
        for path in action_cv_root.rglob("*")
    )
    run_dir = next(path for path in (action_cv_root / "runs").iterdir() if path.is_dir())
    run_path = next(
        path
        for path in run_dir.glob("*.json")
        if isinstance(
            payload := json.loads(path.read_text(encoding="utf-8")),
            dict,
        )
        and payload.get("run_id") == result.run.run_id
    )

    payload = build_action_cv_llm_debug_payload(
        tmp_path,
        result.run.action_id,
        latest_plan_id=long_plan_id,
        latest_run_id=result.run.run_id,
    )

    assert payload["plan"]["payload"]["plan_id"] == long_plan_id
    assert payload["runtime_trace"]["payload"]
    assert payload["candidates"]["payload"]


def test_action_cv_debug_adapter_falls_back_to_legacy_run_name(
    tmp_path,
    monkeypatch,
):
    layout = ActionCvArtifactLayout.for_recording(tmp_path)
    action_id = "act_legacy"
    run_id = "plan_" + ("legacy_" * 10) + "000001"
    legacy_name = f"{run_id}.json"
    inspected_names: list[str] = []

    def fake_read_json(path):
        inspected_names.append(path.name)
        return {"run_id": run_id} if path.name == legacy_name else None

    monkeypatch.setattr(action_cv_debug_adapter, "_read_json", fake_read_json)

    payload = action_cv_debug_adapter._run_payload(
        layout,
        action_id,
        latest_run_id=run_id,
    )

    assert payload == {"run_id": run_id}
    assert inspected_names[-1] == legacy_name


def test_headless_plan_runner_rejects_unknown_step_type(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    plan = ActionCvPlan(
        plan_id="bad_plan",
        action_id="act_000001",
        roi=Rect(40, 20, 120, 100, CAPTURE_FRAME_PX),
        steps=({"step_id": "missing", "step_type": "not_a_step", "params": {}},),
    )

    result = ActionCvPlanRunner(tmp_path, build_result.layout).run_plan(
        build_result.bundles[0],
        plan,
    )

    assert result.run.status == "failed_retryable"
    assert "plan_step_type_unknown" in _codes(result.diagnostics)
    assert "plan_has_no_executable_steps" in _codes(result.diagnostics)


def test_headless_plan_runner_uses_plan_cv_mode_for_mode_scoped_steps(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    steps = (
        {
            "step_id": "threshold",
            "step_type": "threshold_mask",
            "params": {"method": "fixed", "threshold": 200, "invert": True},
        },
        {"step_id": "contours", "step_type": "find_contours", "params": {}},
    )
    plan = ActionCvPlan(
        plan_id="industrial_plan",
        action_id="act_000001",
        roi=Rect(40, 20, 120, 100, CAPTURE_FRAME_PX),
        steps=steps,
        parameters={"cv_mode": "industrial"},
    )

    result = ActionCvPlanRunner(tmp_path, build_result.layout).run_plan(
        build_result.bundles[0],
        plan,
    )

    assert "plan_step_type_unknown" not in _codes(result.diagnostics)
    assert "plan_pipeline_execution_failed" not in _codes(result.diagnostics)

    # The general mode offers the compatible steps of the subject modes; another subject mode does not.
    uav_plan = ActionCvPlan(
        plan_id="uav_plan",
        action_id="act_000001",
        roi=Rect(40, 20, 120, 100, CAPTURE_FRAME_PX),
        steps=steps,
        parameters={"cv_mode": "uav"},
    )
    uav_result = ActionCvPlanRunner(tmp_path, build_result.layout).run_plan(
        build_result.bundles[0],
        uav_plan,
    )

    assert "plan_step_type_unknown" in _codes(uav_result.diagnostics)


def test_headless_plan_runner_executes_point_prompt_step_with_direct_mode(
    tmp_path,
    monkeypatch,
):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    method = _ActionCvPointPromptTestMethod()
    active_registry = cv_method_registry.active_method_registry()
    monkeypatch.setitem(active_registry._by_name[AppMode.GENERAL], method.name, method)
    monkeypatch.setitem(
        active_registry._by_step_type[AppMode.GENERAL],
        method.step_type,
        method,
    )
    plan = ActionCvPlan(
        plan_id="point_prompt_plan",
        action_id="act_000001",
        roi=Rect(40, 20, 120, 100, CAPTURE_FRAME_PX),
        steps=(
            {
                "step_id": "point",
                "step_type": method.step_type,
                "params": {"padding": 8},
            },
        ),
    )

    result = ActionCvPlanRunner(tmp_path, build_result.layout).run_plan(
        build_result.bundles[0],
        plan,
        write_artifacts=True,
    )

    assert result.run.status == "needs_review"
    assert result.candidates
    assert result.candidates[0].bbox is not None
    assert result.candidates[0].bbox.contains(Point(100, 75, CAPTURE_FRAME_PX))
    assert result.candidates[0].labels["source"] == "headless_point_prompt"
    assert result.candidates[0].evidence["contains_action_point"] is True

    trace_payload = json.loads(
        (
            tmp_path
            / "action_cv"
            / "runs"
            / "act_000001"
            / "method_trace.plan_point_prompt_plan_000001.json"
        ).read_text(encoding="utf-8")
    )
    assert trace_payload[0]["type"] == method.step_type
    assert trace_payload[0]["execution_mode"] == "point_prompt"
    assert trace_payload[0]["point_prompt"] == [60, 55]


def test_cli_write_and_run_plan_outputs_plan_candidates(tmp_path, capsys):
    _session_with_clickable_rectangle(tmp_path)
    plan_path = tmp_path / "plan.json"
    _write_json(plan_path, _contours_plan().to_dict())

    exit_code = action_cv_cli_main(
        [str(tmp_path), "--write", "--run-plan", str(plan_path), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["plan_run"]["run"]["status"] == "needs_review"
    assert payload["plan_run"]["run"]["candidates"]
    assert (
        tmp_path
        / "action_cv"
        / "runs"
        / "act_000001"
        / "candidates.plan_plan_000001_000001.jsonl"
    ).exists()


def test_llm_method_catalog_exposes_pipeline_step_types():
    catalog = build_action_cv_method_catalog()

    assert "contours_detect" in catalog.step_types
    assert "canny" in catalog.step_types
    assert "fast_sam" not in catalog.step_types
    assert not any(entry.supports_point_prompt for entry in catalog.entries)
    entry = catalog.get("contours_detect")
    assert entry is not None
    assert any(param["name"] == "threshold1" for param in entry.params)
    assert catalog.profile == "safe_local"
    assert catalog.version.startswith("action-cv-methods.v2.safe_local+sha256:")


def test_llm_method_catalog_and_parser_use_requested_cv_mode():
    catalog = build_action_cv_method_catalog(
        cv_mode=AppMode.INDUSTRIAL,
        profile=ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE,
    )

    assert catalog.cv_mode == "industrial"
    assert "threshold_mask" in catalog.step_types
    assert "omniparser" not in catalog.step_types

    response = {
        "plan_id": "industrial_llm_plan",
        "action_id": "act_000001",
        "steps": [
            {
                "step_id": "threshold",
                "step_type": "threshold_mask",
                "params": {
                    "method": "adaptive_gaussian",
                    "threshold": 512,
                    "block_size": 13,
                    "ignored": "not in schema",
                },
            }
        ],
    }
    result = ActionLlmPlanResponseParser(
        catalog=catalog,
        cv_mode=AppMode.INDUSTRIAL,
    ).parse(response, action_id="act_000001")

    assert result.ok is False
    assert "llm_response_step_params_unknown" in _codes(result.diagnostics)

    clean_response = dict(response)
    clean_response["steps"] = [
        {
            "step_id": "threshold",
            "step_type": "threshold_mask",
            "params": {
                "method": "adaptive_gaussian",
                "threshold": 512,
                "block_size": 13,
            },
        }
    ]
    clean = ActionLlmPlanResponseParser(
        catalog=catalog,
        cv_mode=AppMode.INDUSTRIAL,
    ).parse(clean_response, action_id="act_000001")

    assert clean.ok is True
    assert clean.plan is not None
    assert clean.plan.steps[0]["step_type"] == "threshold_mask"
    assert clean.plan.steps[0]["params"]["threshold"] == 255


def test_llm_request_builder_writes_request_with_catalog_and_image_refs(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)

    path = ActionLlmRequestBuilder(
        tmp_path,
        build_result.layout,
    ).write_request(build_result.bundles[0])
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["json_role"] == "action_cv_llm_labeling_request"
    assert payload["action_id"] == "act_000001"
    assert payload["input_hash"].startswith("sha256:")
    assert payload["image_refs"][0]["primary"] is True
    assert payload["image_refs"][0]["redacted"] is True
    assert payload["image_refs"][0]["content_hash"].startswith("sha256:")
    assert payload["image_refs"][0]["source_content_hash"].startswith("sha256:")
    assert payload["image_refs"][0]["path"].startswith("llm/images/")
    assert (tmp_path / "action_cv" / payload["image_refs"][0]["path"]).exists()
    assert payload["privacy"]["mode"] == "roi_only"
    assert payload["privacy"]["remote_llm_allowed"] is True
    assert payload["payload"]["response_contract"] == "object_descriptor"
    assert payload["payload"]["cv_mode"] == "general"
    assert payload["payload"]["instructions"]["return_object_descriptor"] is True
    assert payload["payload"]["action"]["target_point"]["space"] == "capture_frame_px"
    assert payload["payload"]["roi_hint"]["space"] == "capture_frame_px"
    assert any(
        entry["step_type"] == "contours_detect"
        for entry in payload["payload"]["method_catalog"]["entries"]
    )
    assert "Return only valid JSON" in payload["system_prompt"]


def test_llm_request_input_hash_changes_when_visible_image_content_changes(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    builder = ActionLlmRequestBuilder(tmp_path, build_result.layout)

    first = builder.build_request(build_result.bundles[0])
    frame_path = tmp_path / "action_cv" / build_result.bundles[0].frames[0].path
    cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")
    image = cv2.imread(str(frame_path), cv2.IMREAD_COLOR)
    assert image is not None
    image[70:82, 92:108] = np.array([0, 0, 255], dtype=np.uint8)
    cv2.imwrite(str(frame_path), image)

    second = builder.build_request(build_result.bundles[0])

    assert first.input_hash != second.input_hash
    assert first.image_refs[0].content_hash != second.image_refs[0].content_hash


def test_llm_response_parser_validates_and_normalizes_plan_params():
    response = {
        "plan_id": "llm_plan_001",
        "action_id": "act_000001",
        "roi": {
            "space": "capture_frame_px",
            "x": 40,
            "y": 20,
            "width": 120,
            "height": 100,
        },
        "steps": [
            {
                "step_id": "contours",
                "step_type": "contours_detect",
                "params": {"area_min": 12, "threshold1": 20, "threshold2": 80},
            }
        ],
        "confidence": 1.2,
        "risk_flags": ["needs_review"],
        "rationale": "Click is inside a bordered rectangle.",
    }

    result = ActionLlmPlanResponseParser().parse(response, action_id="act_000001")

    assert result.ok is True
    assert result.plan is not None
    assert result.plan.planner == "llm"
    assert result.plan.parameters["confidence"] == 1.0
    assert result.plan.parameters["risk_flags"] == ["needs_review"]
    assert result.plan.steps[0]["step_type"] == "contours_detect"
    assert result.plan.steps[0]["params"]["contour_area_min"] == 12


def test_llm_response_parser_accepts_object_descriptor_contract_without_steps():
    response = {
        "action_id": "act_000001",
        "object": {
            "description": "blue submit button",
            "target_kind": "button",
            "bbox_estimate": {
                "space": "capture_frame_px",
                "x": 88,
                "y": 60,
                "width": 28,
                "height": 24,
            },
            "dimensions_px": {"width": 28, "height": 24},
        },
        "future_search": {
            "recommended_step_type": "contours_detect",
            "params": {"contour_area_min": 10},
            "confidence": 0.71,
            "alternatives": [{"step_type": "mser", "params": {}}],
        },
        "requires_review": True,
    }

    result = ActionLlmPlanResponseParser(response_contract="object_descriptor").parse(
        response, action_id="act_000001"
    )

    assert result.ok is True
    assert result.plan is not None
    assert result.plan.steps == ()
    assert result.plan.parameters["confidence"] == 0.71
    assert result.plan.parameters["object_descriptor"]["target_kind"] == "button"
    assert result.plan.parameters["future_search"]["recommended_step_type"] == (
        "contours_detect"
    )


def test_llm_response_parser_rejects_unknown_params():
    response = {
        "plan_id": "llm_plan_bad_params",
        "action_id": "act_000001",
        "roi": {
            "space": "capture_frame_px",
            "x": 40,
            "y": 20,
            "width": 120,
            "height": 100,
        },
        "steps": [
            {
                "step_id": "contours",
                "step_type": "contours_detect",
                "params": {"definitely_not_a_param": 1},
            }
        ],
    }

    result = ActionLlmPlanResponseParser().parse(response, action_id="act_000001")

    assert result.ok is False
    assert result.plan is None
    assert "llm_response_step_params_unknown" in _codes(result.diagnostics)


def test_llm_response_parser_rejects_unknown_step_type_and_bad_roi_space():
    response = {
        "plan_id": "llm_plan_bad",
        "action_id": "act_000001",
        "roi": {"space": "screen_px", "x": 0, "y": 0, "width": 10, "height": 10},
        "steps": [{"step_id": "bad", "step_type": "made_up", "params": {}}],
    }

    result = ActionLlmPlanResponseParser().parse(response, action_id="act_000001")

    assert result.ok is False
    assert result.plan is None
    assert "llm_response_roi_space_invalid" in _codes(result.diagnostics)
    assert "llm_response_step_type_unknown" in _codes(result.diagnostics)


def test_cli_write_and_build_llm_requests_outputs_request_artifact(tmp_path, capsys):
    _session_with_clickable_rectangle(tmp_path)

    exit_code = action_cv_cli_main(
        [str(tmp_path), "--write", "--build-llm-requests", "--json"]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert len(payload["llm_requests"]) == 1
    request_path = Path(payload["llm_requests"][0])
    assert request_path.exists()
    request_payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert request_payload["action_id"] == "act_000001"


def test_action_cv_consumer_service_builds_input_and_llm_requests(tmp_path):
    _session_with_clickable_rectangle(tmp_path)

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            build_llm_requests=True,
            method_catalog_profile="safe_local",
            image_privacy_mode="roi_only",
            max_images_per_action=1,
        ),
    )

    assert result.stats["actions_total"] == 1
    assert result.stats["llm_requests_total"] == 1
    assert result.llm_request_paths[0].exists()
    request_payload = json.loads(
        result.llm_request_paths[0].read_text(encoding="utf-8")
    )
    assert request_payload["payload"]["method_catalog"]["profile"] == "safe_local"
    assert len(request_payload["image_refs"]) == 1


def test_action_cv_consumer_overwrite_input_resets_previous_artifacts(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    layout = ActionCvArtifactLayout.for_recording(tmp_path)
    layout.ensure()
    stale_response = layout.llm_responses_dir / "stale.response.json"
    stale_plan = layout.plans_dir / "stale_plan.json"
    stale_trace = layout.runs_dir / "act_old" / "method_trace_stale.json"
    stale_trace.parent.mkdir(parents=True, exist_ok=True)
    _write_json(stale_response, {"action_id": "act_old", "status": "parsed"})
    _write_json(stale_plan, {"action_id": "act_old"})
    _write_json(stale_trace, {"action_id": "act_old", "event": "stale"})

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            overwrite_input=True,
            build_llm_requests=True,
            method_catalog_profile="safe_local",
            image_privacy_mode="roi_only",
            max_images_per_action=1,
        ),
    )

    assert result.stats["actions_total"] == 1
    assert result.stats["llm_requests_total"] == 1
    assert result.llm_request_paths[0].exists()
    assert not stale_response.exists()
    assert not stale_plan.exists()
    assert not stale_trace.exists()
    assert layout.root.exists()
    assert layout.llm_requests_dir.exists()


def test_action_cv_consumer_service_materializes_live_ram_frames_for_llm_requests(
    tmp_path,
):
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 100,
                "y": 75,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                **_frame_row("action", 0, "", storage_mode="ram_images"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            }
        ],
    )

    class _LiveFrame:
        def save(self, path: str, image_format: str) -> bool:
            assert image_format == "PNG"
            _write_png_with_rectangle(Path(path))
            return True

    class _Provider:
        def get_frame(self, frame_index: int):
            assert frame_index == 0
            return _LiveFrame()

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            build_llm_requests=True,
            method_catalog_profile="safe_local",
            image_privacy_mode="roi_only",
            max_images_per_action=1,
        ),
        frame_provider=_Provider(),
    )

    assert result.stats["durable_frames_total"] == 1
    assert result.input_result.materializations[0].status == "saved_live_frame"
    assert result.input_result.stats["diagnostics_by_severity"] == {}
    assert all(
        diagnostic.code != "frame_not_materialized"
        for diagnostic in result.input_result.diagnostics
    )
    assert result.stats["llm_requests_total"] == 1
    request_payload = json.loads(
        result.llm_request_paths[0].read_text(encoding="utf-8")
    )
    assert len(request_payload["image_refs"]) == 1


def test_action_cv_consumer_service_can_filter_to_requested_action(tmp_path):
    _session_with_two_actions(tmp_path)
    progress_events: list[dict] = []

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            build_llm_requests=True,
            method_catalog_profile="safe_local",
            image_privacy_mode="roi_only",
            action_ids=("act_000002",),
        ),
        progress_callback=progress_events.append,
    )

    assert result.stats["actions_total"] == 2
    assert result.stats["llm_requests_total"] == 1
    request_payload = json.loads(
        result.llm_request_paths[0].read_text(encoding="utf-8")
    )
    assert request_payload["action_id"] == "act_000002"
    input_ready = next(
        event for event in progress_events if event["event"] == "input_ready"
    )
    assert input_ready["actions_total"] == 1
    assert input_ready["source_actions_total"] == 2
    assert input_ready["target_action_ids"] == ["act_000002"]


def test_action_cv_consumer_service_runs_llm_plans_and_executes_them(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    progress_events: list[dict] = []

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
            method_catalog_profile="safe_local",
            image_privacy_mode="roi_only",
            max_images_per_action=1,
        ),
        llm_client=client,
        progress_callback=progress_events.append,
    )

    assert client.calls == 1
    assert result.llm_planning is not None
    assert result.llm_planning.stats["plans_total"] == 1
    assert result.stats["llm_plan_runs_total"] == 1
    assert result.llm_plan_runs[0].run.status == "needs_review"
    assert result.llm_plan_runs[0].candidates
    assert (tmp_path / "action_cv" / "diagnostics" / "llm_planning_queue.json").exists()
    assert (tmp_path / "action_cv" / "diagnostics" / "plan_runs.json").exists()
    assert (tmp_path / "action_cv" / "diagnostics" / "status_projection.json").exists()
    progress_names = [event["event"] for event in progress_events]
    assert "indexing" in progress_names
    assert "input_ready" in progress_names
    assert "llm_item_started" in progress_names
    assert "llm_item_finished" in progress_names
    assert "plan_run_started" in progress_names
    assert "plan_run_finished" in progress_names
    assert progress_names[-1] == "status_projection"
    assert progress_events[-1]["status_projection"]["status"] == "needs_review"


def test_action_cv_llm_debug_adapter_collects_request_response_plan_trace_and_candidates(
    tmp_path,
):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )

    status = build_action_cv_status(tmp_path)
    item = status.items[0]
    payload = build_action_cv_llm_debug_payload(
        tmp_path,
        item.action_id,
        latest_plan_id=item.latest_plan_id,
        latest_run_id=item.latest_run_id,
    )

    assert payload["request"]["payload"]["action_id"] == "act_000001"
    assert payload["response"]["payload"]["status"] == "parsed"
    assert payload["plan"]["payload"]["plan_id"] == "llm_plan_001"
    assert payload["runtime_trace"]["path"].endswith(".json")
    assert payload["candidates"]["payload"][0]["action_id"] == "act_000001"

    view = LlmCvDecisionDebugView()
    view.set_payload(payload)
    assert "fake-model" in view.section_text("response")
    assert "llm_plan_001" in view.section_text("plan")
    assert "act_000001" in view.section_text("candidates")
    view.deleteLater()


def test_action_cv_status_projection_reports_review_and_decisions(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )

    status = build_action_cv_status(tmp_path, write_projection=True)

    assert result.stats["llm_plan_runs_total"] == 1
    assert status.status == "needs_review"
    assert status.actions_total == 1
    assert status.review_total == 1
    assert status.candidate_total > 0
    assert status.items[0].primary_candidate_id
    assert status.items[0].metadata["llm_status"] == "parsed"
    refs = status.items[0].metadata["latest_run_artifact_refs"]
    assert refs["overlay"].startswith("runs/act_000001/overlay.")
    assert status.items[0].metadata["primary_candidate_bbox"]

    decision_path = tmp_path / "action_cv" / "review" / "decisions.jsonl"
    decision_path.parent.mkdir(parents=True, exist_ok=True)
    decision = ReviewDecision(
        decision_id="review_000001",
        action_id="act_000001",
        candidate_id=status.items[0].primary_candidate_id,
        status="accepted",
        reviewer="human",
    )
    _write_jsonl(decision_path, [decision.to_dict()])

    accepted = build_action_cv_status(tmp_path)

    assert accepted.status == "accepted"
    assert accepted.accepted_total == 1
    assert accepted.items[0].status == "accepted"
    assert accepted.items[0].accepted_total == 1
    assert accepted.items[0].exported_total == 0


def test_action_cv_status_projection_uses_latest_review_decision(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)
    candidate_id = status.items[0].primary_candidate_id
    store = ActionCvReviewStore.for_recording(tmp_path)
    store.accept(action_id="act_000001", candidate_id=candidate_id)
    store.reject(action_id="act_000001", candidate_id=candidate_id)

    rejected = build_action_cv_status(tmp_path)

    assert rejected.status == "needs_review"
    assert rejected.accepted_total == 0
    assert rejected.items[0].accepted_total == 0
    assert rejected.items[0].rejected_total == 1


def test_action_cv_review_store_appends_accept_and_reject_decisions(tmp_path):
    store = ActionCvReviewStore.for_recording(tmp_path)

    accepted = store.accept(
        action_id="act_000001",
        candidate_id="cand_000001",
        notes="looks correct",
    )
    rejected = store.reject(
        action_id="act_000001",
        candidate_id="cand_000002",
        notes="wrong target",
    )

    decisions = store.list_decisions()
    latest = store.latest_by_candidate()

    assert store.decisions_path.exists()
    assert [decision.status for decision in decisions] == ["accepted", "rejected"]
    assert accepted.created_at
    assert rejected.created_at
    assert latest["cand_000001"].status == "accepted"
    assert latest["cand_000002"].notes == "wrong target"
    assert len(store.decisions_for_action("act_000001")) == 2


def test_action_cv_exporter_writes_accepted_screen_elements(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)
    candidate_id = status.items[0].primary_candidate_id
    automation_derived_dir = tmp_path / "automation_context" / "derived"
    automation_agent_dir = tmp_path / "automation_context" / "agent"
    automation_derived_dir.mkdir(parents=True, exist_ok=True)
    automation_agent_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        tmp_path / "automation_context" / "manifest.json",
        {
            "schema_version": 1,
            "profile": "event_frames",
            "artifacts": {
                "task_trace": "derived/task_trace.json",
                "agent_context": "agent/context.json",
            },
        },
    )
    _write_json(
        automation_derived_dir / "task_trace.json",
        {
            "schema_version": 1,
            "steps": [
                {
                    "step_id": "step_000001",
                    "action_id": "act_000001",
                    "kind": "pointer",
                }
            ],
        },
    )
    _write_json(
        automation_agent_dir / "context.json",
        {
            "schema_version": 1,
            "steps": [
                {
                    "step_id": "step_000001",
                    "action_id": "act_000001",
                    "kind": "pointer",
                }
            ],
        },
    )
    store = ActionCvReviewStore.for_recording(tmp_path)
    store.accept(action_id="act_000001", candidate_id=candidate_id, notes="export me")

    result = ActionCvAcceptedCandidateExporter.for_recording(tmp_path).export()

    assert result.accepted_total == 1
    screen_elements = _read_jsonl(result.screen_elements_path)
    targets = _read_jsonl(result.targets_path)
    assert len(screen_elements) == 1
    assert screen_elements[0]["id"] == f"action_cv_{candidate_id}"
    assert screen_elements[0]["properties"]["action_id"] == "act_000001"
    assert screen_elements[0]["properties"]["review"]["status"] == "accepted"
    assert targets[0]["screen_element"]["properties"]["candidate_id"] == candidate_id
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["accepted_total"] == 1
    assert manifest["artifacts"]["project_graph_patch"] == "project_graph_patch.json"
    project_graph_patch = json.loads(
        result.project_graph_patch_path.read_text(encoding="utf-8")
    )
    assert project_graph_patch["mode"] == "upsert_by_action_cv_candidate"
    assert (
        project_graph_patch["gui_elements"][0]["properties"]["candidate_id"]
        == candidate_id
    )
    graph_manager = GraphManager()
    import_result = ActionCvProjectGraphImporter.for_recording(
        tmp_path
    ).import_into_graph_manager(graph_manager)
    assert import_result.added_total == 1
    assert import_result.updated_total == 0
    assert len(graph_manager.elements) == 1
    imported_element = next(iter(graph_manager.elements.values()))
    assert imported_element.properties["candidate_id"] == candidate_id
    imported_element.x1 = -1
    second_import = ActionCvProjectGraphImporter.for_recording(
        tmp_path
    ).import_into_graph_manager(graph_manager)
    assert second_import.added_total == 0
    assert second_import.updated_total == 1
    assert len(graph_manager.elements) == 1
    assert next(iter(graph_manager.elements.values())).x1 >= 0
    exported_status = build_action_cv_status(tmp_path)
    assert exported_status.status == "accepted"
    assert exported_status.items[0].status == "exported"
    assert exported_status.items[0].accepted_total == 1
    assert exported_status.items[0].exported_total == 1
    assert exported_status.items[0].metadata["exported_candidate_ids"] == [candidate_id]
    assert len(result.automation_context_enriched_paths) == 3
    task_trace = json.loads(
        (automation_derived_dir / "task_trace.json").read_text(encoding="utf-8")
    )
    task_target = task_trace["steps"][0]["action_cv"]["targets"][0]
    assert task_target["candidate_id"] == candidate_id
    assert task_target["screen_element"]["properties"]["action_id"] == "act_000001"
    agent_context = json.loads(
        (automation_agent_dir / "context.json").read_text(encoding="utf-8")
    )
    agent_target = agent_context["steps"][0]["action_cv"]["targets"][0]
    assert agent_target["candidate_id"] == candidate_id
    assert agent_target["screen_element_id"] == f"action_cv_{candidate_id}"
    assert "screen_element" not in agent_target
    automation_manifest = json.loads(
        (tmp_path / "automation_context" / "manifest.json").read_text(encoding="utf-8")
    )
    assert (
        automation_manifest["artifacts"]["action_cv_targets"]
        == "../action_cv/exports/action_cv_targets.jsonl"
    )

    store.reject(action_id="act_000001", candidate_id=candidate_id)
    rejected = ActionCvAcceptedCandidateExporter.for_recording(tmp_path).export()

    assert rejected.accepted_total == 0
    assert _read_jsonl(rejected.screen_elements_path) == []
    rejected_patch = json.loads(
        rejected.project_graph_patch_path.read_text(encoding="utf-8")
    )
    assert rejected_patch["accepted_total"] == 0
    assert rejected_patch["gui_elements"] == []
    rejected_status = build_action_cv_status(tmp_path)
    assert rejected_status.status == "needs_review"
    assert rejected_status.items[0].exported_total == 0
    task_trace_after_reject = json.loads(
        (automation_derived_dir / "task_trace.json").read_text(encoding="utf-8")
    )
    assert "action_cv" not in task_trace_after_reject["steps"][0]
    assert task_trace_after_reject["action_cv_enrichment"]["accepted_total"] == 0


def test_action_cv_import_rejects_patch_after_review_revision_changes(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)
    candidate_id = status.items[0].primary_candidate_id
    store = ActionCvReviewStore.for_recording(tmp_path)
    store.accept(action_id="act_000001", candidate_id=candidate_id)
    ActionCvAcceptedCandidateExporter.for_recording(tmp_path).export()
    store.reject(action_id="act_000001", candidate_id=candidate_id)
    graph_manager = GraphManager()

    with pytest.raises(ActionCvExportValidationError, match="stale"):
        ActionCvProjectGraphImporter.for_recording(
            tmp_path
        ).import_into_graph_manager(graph_manager)

    assert graph_manager.elements == {}


def test_action_cv_reset_clears_downstream_context_transactionally(
    tmp_path,
    monkeypatch,
):
    action_cv_root = tmp_path / "action_cv"
    action_cv_root.mkdir()
    (action_cv_root / "marker.txt").write_text("current", encoding="utf-8")
    task_trace_path = tmp_path / "automation_context/derived/task_trace.json"
    agent_context_path = tmp_path / "automation_context/agent/context.json"
    manifest_path = tmp_path / "automation_context/manifest.json"
    task_trace_path.parent.mkdir(parents=True, exist_ok=True)
    agent_context_path.parent.mkdir(parents=True, exist_ok=True)
    context_payload = {
        "steps": [
            {
                "action_id": "act_000001",
                "action_cv": {"targets": [{"candidate_id": "cand_1"}]},
            }
        ],
        "action_cv_enrichment": {"status": "applied", "accepted_total": 1},
    }
    _write_json(task_trace_path, context_payload)
    _write_json(agent_context_path, context_payload)
    _write_json(
        manifest_path,
        {
            "artifacts": {
                "task_trace": "derived/task_trace.json",
                "action_cv_targets": "../action_cv/exports/action_cv_targets.jsonl",
                "action_cv_export_manifest": "../action_cv/exports/export_manifest.json",
            },
            "action_cv_enrichment": {"status": "applied", "accepted_total": 1},
        },
    )

    assert reset_action_cv_artifacts(tmp_path) is True
    assert not action_cv_root.exists()
    for path in (task_trace_path, agent_context_path):
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert "action_cv" not in payload["steps"][0]
        assert payload["action_cv_enrichment"]["status"] == "reset"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "action_cv_targets" not in manifest["artifacts"]
    assert "action_cv_export_manifest" not in manifest["artifacts"]

    action_cv_root.mkdir()
    (action_cv_root / "marker.txt").write_text("restore me", encoding="utf-8")
    def fail_remove(_path):
        raise OSError("simulated delete failure")

    monkeypatch.setattr(action_cv_service.shutil, "rmtree", fail_remove)
    with pytest.raises(RuntimeError, match="automation_context was cleared"):
        reset_action_cv_artifacts(tmp_path)

    assert not action_cv_root.exists()
    tombstones = list(tmp_path.glob(".action_cv.reset-*"))
    assert len(tombstones) == 1
    assert (tombstones[0] / "marker.txt").read_text(encoding="utf-8") == "restore me"
    for path in (task_trace_path, agent_context_path):
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["action_cv_enrichment"]["status"] == "reset"


def test_action_cv_review_panel_accepts_and_rejects_current_candidate(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    panel = ActionCvReviewPanel()
    decisions: list[dict] = []
    retries: list[dict] = []
    cancels: list[dict] = []
    imports: list[dict] = []
    statuses: list[dict] = []
    panel.decision_recorded.connect(decisions.append)
    panel.retry_requested.connect(retries.append)
    panel.cancel_requested.connect(cancels.append)
    panel.project_import_requested.connect(imports.append)
    panel.status_changed.connect(statuses.append)

    panel.set_recording_dir(tmp_path)

    assert panel.actions_list.count() == 1
    assert panel.selected_action_id() == "act_000001"
    assert panel.accept_button.isEnabled()
    assert panel.retry_button.isEnabled()
    assert panel.cancel_button.isEnabled()
    panel.retry_button.click()
    panel.cancel_button.click()
    assert retries[-1]["recording_dir"] == str(tmp_path)
    assert retries[-1]["action_id"] == "act_000001"
    assert cancels[-1]["recording_dir"] == str(tmp_path)
    preview_path = panel.current_preview_path()
    assert preview_path is not None
    assert preview_path.exists()
    assert preview_path.name.startswith("overlay.")
    preview_pixmap = panel.preview_label.pixmap()
    assert preview_pixmap is not None
    assert not preview_pixmap.isNull()
    details_text = panel.details_label.text()
    assert "План: llm_plan_001" in details_text
    assert "Методы: contours_detect" in details_text
    assert "pipeline_contours" in details_text
    assert "Уверенность:" in details_text
    assert "BBox: x=" in details_text
    assert "Фаза кадра: action" in details_text
    assert "Риски:" in details_text
    assert "llm_plan_001" in panel.decision_debug_view.section_text("plan")
    assert "fake-model" in panel.decision_debug_view.section_text("response")
    assert "act_000001" in panel.decision_debug_view.section_text("candidates")
    assert panel.bbox_x_spin.isEnabled()
    panel.bbox_x_spin.setValue(88)
    panel.bbox_y_spin.setValue(60)
    panel.bbox_w_spin.setValue(28)
    panel.bbox_h_spin.setValue(24)
    panel.notes_edit.setText("looks correct")

    panel.accept_button.click()

    accepted = build_action_cv_status(tmp_path)
    assert decisions[-1]["status"] == "accepted"
    assert decisions[-1]["notes"] == "looks correct"
    assert decisions[-1]["bbox"] == {
        "x": 88.0,
        "y": 60.0,
        "width": 28.0,
        "height": 24.0,
        "space": "capture_frame_px",
    }
    assert accepted.status == "accepted"
    assert accepted.items[0].status == "exported"
    assert statuses[-1]["status"] == "accepted"
    assert statuses[-1]["items"][0]["status"] == "exported"
    assert statuses[-1]["items"][0]["exported_total"] == 1
    exported_elements = _read_jsonl(
        tmp_path / "action_cv" / "exports" / "screen_elements.jsonl"
    )
    assert len(exported_elements) == 1
    assert exported_elements[0]["bounding_box"] == {
        "x1": 88,
        "y1": 60,
        "width": 28,
        "height": 24,
    }
    assert panel.import_project_button.isEnabled()

    panel.import_project_button.click()

    assert imports[-1]["recording_dir"] == str(tmp_path)
    assert (tmp_path / "action_cv" / "exports" / "project_graph_patch.json").exists()

    panel.reject_button.click()

    rejected = build_action_cv_status(tmp_path)
    assert decisions[-1]["status"] == "rejected"
    assert rejected.status == "needs_review"
    assert rejected.items[0].rejected_total == 1
    exported_after_reject = _read_jsonl(
        tmp_path / "action_cv" / "exports" / "screen_elements.jsonl"
    )
    assert exported_after_reject == []
    assert not panel.import_project_button.isEnabled()
    assert panel.set_action_payload({"action_id": "act_000001"}) is True
    panel.deleteLater()


def test_action_cv_review_panel_does_not_emit_import_when_export_refresh_fails(
    tmp_path,
    monkeypatch,
):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)
    candidate_id = status.items[0].primary_candidate_id
    ActionCvReviewStore.for_recording(tmp_path).accept(
        action_id="act_000001",
        candidate_id=candidate_id,
    )
    ActionCvAcceptedCandidateExporter.for_recording(tmp_path).export()
    panel = ActionCvReviewPanel()
    emitted: list[dict] = []
    panel.project_import_requested.connect(emitted.append)
    panel.set_recording_dir(tmp_path)

    class _BrokenExporter:
        def export(self):
            raise OSError("simulated export failure")

    monkeypatch.setattr(
        ActionCvAcceptedCandidateExporter,
        "for_recording",
        classmethod(lambda cls, _recording_dir: _BrokenExporter()),
    )

    assert panel.request_project_import() is False
    assert emitted == []
    assert "simulated export failure" in panel.summary_label.text()
    panel.deleteLater()


def test_action_cv_review_panel_requests_llm_capture_settings():
    panel = ActionCvReviewPanel()
    requests: list[dict] = []
    panel.settings_requested.connect(requests.append)

    panel.open_llm_settings_button.click()

    assert requests == [{"target": "capture_action_cv_llm"}]
    panel.deleteLater()


def test_action_cv_review_panel_can_accept_alternative_candidate(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    run_path = next(
        (tmp_path / "action_cv" / "runs" / "act_000001").glob("plan_*.json")
    )
    run = ActionCvRun.from_dict(json.loads(run_path.read_text(encoding="utf-8")))
    assert run.candidates
    alternative = ActionTargetCandidate(
        candidate_id="cand_act_000001_alt_002",
        action_id="act_000001",
        frame_phase="action",
        bbox=Rect(12, 16, 30, 22, CAPTURE_FRAME_PX),
        score=0.99,
        method="alt_method",
        evidence={"contains_action_point": False},
        labels={"source": "test", "target_kind": "button"},
    )
    run = ActionCvRun(
        run_id=run.run_id,
        action_id=run.action_id,
        plan_id=run.plan_id,
        status=run.status,
        candidates=(run.candidates[0], alternative),
        artifact_refs=run.artifact_refs,
        diagnostics=run.diagnostics,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )
    run_path.write_text(
        json.dumps(run.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    panel = ActionCvReviewPanel()
    decisions: list[dict] = []
    panel.decision_recorded.connect(decisions.append)
    panel.set_recording_dir(tmp_path)

    assert panel.candidate_combo.count() == 2
    panel.candidate_combo.setCurrentIndex(1)
    assert panel.selected_candidate_id() == "cand_act_000001_alt_002"
    assert "alt_method" in panel.details_label.text()
    assert panel.bbox_x_spin.value() == 12
    assert panel.bbox_y_spin.value() == 16

    panel.accept_button.click()

    assert decisions[-1]["candidate_id"] == "cand_act_000001_alt_002"
    exported_elements = _read_jsonl(
        tmp_path / "action_cv" / "exports" / "screen_elements.jsonl"
    )
    assert exported_elements[0]["id"] == "action_cv_cand_act_000001_alt_002"
    assert exported_elements[0]["bounding_box"] == {
        "x1": 12,
        "y1": 16,
        "width": 30,
        "height": 22,
    }
    panel.deleteLater()


def test_action_cv_review_panel_retries_failed_actions(tmp_path):
    _session_with_two_actions(tmp_path)
    ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    diagnostics_dir = tmp_path / "action_cv" / "diagnostics"
    diagnostics_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        diagnostics_dir / "llm_planning_queue.json",
        {"schema_version": 1, "cancelled": True, "items": []},
    )
    panel = ActionCvReviewPanel()
    retries: list[dict] = []
    panel.retry_requested.connect(retries.append)
    panel.set_recording_dir(tmp_path)

    assert panel.retry_failed_button.isEnabled()
    panel.retry_failed_button.click()

    assert retries[-1]["recording_dir"] == str(tmp_path)
    assert retries[-1]["scope"] == "failed"
    assert retries[-1]["action_ids"] == ["act_000001", "act_000002"]
    panel.deleteLater()


def test_action_cv_review_panel_filters_and_navigates_action_list(tmp_path):
    _session_with_two_actions(tmp_path)
    ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    panel = ActionCvReviewPanel()
    panel.set_recording_dir(tmp_path)

    assert panel.actions_list.count() == 2
    assert panel.selected_action_id() == "act_000001"
    assert not panel.previous_action_button.isEnabled()
    assert panel.next_action_button.isEnabled()

    panel.next_action_button.click()

    assert panel.selected_action_id() == "act_000002"
    assert panel.previous_action_button.isEnabled()
    assert not panel.next_action_button.isEnabled()

    failed_index = panel.action_filter_combo.findData("failed")
    panel.action_filter_combo.setCurrentIndex(failed_index)

    assert panel.actions_list.count() == 0
    assert "фильтре" in panel.details_label.text()

    diagnostics_dir = tmp_path / "action_cv" / "diagnostics"
    diagnostics_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        diagnostics_dir / "llm_planning_queue.json",
        {"schema_version": 1, "cancelled": True, "items": []},
    )
    panel.reload()

    assert panel.actions_list.count() == 2
    assert panel.selected_action_id() == "act_000001"
    assert panel.actions_footer_label.text() == "Показано 2 из 2"
    panel.deleteLater()


def test_action_cv_review_panel_shows_phase_evidence_tabs(tmp_path):
    _session_with_clickable_rectangle_phases(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    panel = ActionCvReviewPanel()

    panel.set_recording_dir(tmp_path)

    assert panel.current_preview_key() == "overlay"
    assert panel.current_preview_path() is not None
    assert panel.current_preview_path().name.startswith("overlay.")
    assert panel.select_preview_tab("before") is True
    assert panel.current_preview_path() is not None
    assert panel.current_preview_path().name.startswith("before_")
    assert panel.select_preview_tab("action") is True
    assert panel.current_preview_path() is not None
    assert panel.current_preview_path().name.startswith("action_")
    assert panel.preview_fit_enabled() is True
    panel.zoom_in_button.click()
    assert panel.preview_fit_enabled() is False
    assert panel.preview_zoom_factor() > 1.0
    assert panel.current_preview_path().name.startswith("action_")
    panel.zoom_fit_button.click()
    assert panel.preview_fit_enabled() is True
    assert panel.select_preview_tab("after") is True
    assert panel.current_preview_path() is not None
    assert panel.current_preview_path().name.startswith("after_")
    assert panel.select_preview_tab("mask") is True
    assert panel.current_preview_path() is not None
    assert panel.current_preview_path().name.startswith("candidate_bbox_mask.")
    panel.deleteLater()


def test_capture_bridge_opens_action_cv_review_window_for_timeline_payload(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    tabs = QTabWidget()
    capture_tab = QWidget()
    panel = ActionCvReviewPanel()
    review_dock = QDockWidget()
    review_dock.setWidget(panel)
    tabs.addTab(capture_tab, "Захват")
    mw = SimpleNamespace(
        screen_capture_widget=_FakeCaptureWidget(tmp_path),
        action_cv_review_widget=panel,
        action_cv_review_dock=review_dock,
        capture_tabs=tabs,
        capture_dock=None,
    )
    bridge = CaptureBridge(mw)

    bridge.on_timeline_track_item_clicked(
        "builtin.action_sequence",
        {"kind": "action_cv", "action_id": "act_000001"},
    )

    assert review_dock.isVisible()
    assert tabs.currentWidget() is capture_tab
    assert panel.selected_action_id() == "act_000001"
    assert panel.current_preview_path() is not None
    review_dock.deleteLater()
    tabs.deleteLater()


def test_capture_bridge_draws_action_cv_candidate_overlay_from_timeline_payload(monkeypatch):
    view = _FakeCanvasViewForActionCvOverlay()
    placement = {
        "timeline_id": "timeline", "timeline_revision": 0, "clip_id": "clip",
        "timeline_frame_index": 0,
        "source_frame_ref": {"asset_id": "asset", "asset_revision_id": "revision", "source_frame_ordinal": 0},
    }
    mw = SimpleNamespace(
        screen_capture_widget=_FakeCaptureWidget("recording"),
        action_cv_review_widget=None,
        canvas_view=view,
        canvas_controller=SimpleNamespace(image_source=SimpleNamespace(
            context=SimpleNamespace(metadata={"capture_timeline_placement": placement})
        )),
    )
    bridge = CaptureBridge(mw)
    monkeypatch.setattr(bridge, "_timeline_placement_for_frame", lambda _frame: placement)
    payload = {
        "kind": "action_cv",
        "frame_index": 0,
        "action_id": "act_000001",
        "candidate_id": "cand_000001",
        "primary_candidate_bbox": {
            "x": 10,
            "y": 20,
            "width": 30,
            "height": 40,
            "space": "capture_frame_px",
        },
    }

    bridge.on_timeline_track_item_clicked("builtin.action_sequence", payload)

    assert view.overlay["candidate_id"] == "cand_000001"
    assert view.overlay["primary_candidate_bbox"]["width"] == 30


def test_capture_bridge_opens_capture_frame_in_cv_tab():
    capture_widget = _FakeCaptureWidget("recording")
    canvas_controller = _FakeCanvasControllerForCvHandoff()
    capture_dock = _FakeDockForCvHandoff()
    cv_panel = QWidget()
    roi_page = object()
    capture_tabs = _FakeCaptureTabsForCvHandoff(roi_page)
    mw = SimpleNamespace(
        screen_capture_widget=capture_widget,
        canvas_controller=canvas_controller,
        canvas_view=_FakeCanvasViewForActionCvOverlay(),
        capture_tabs=capture_tabs,
        capture_dock=capture_dock,
        cv_panel_widget=cv_panel,
        cv_panel_scroll=roi_page,
    )
    bridge = CaptureBridge(mw)

    opened = bridge.open_frame_in_cv(3)

    assert opened is True
    assert capture_widget.requested_frames == [3]
    assert canvas_controller.base_image is not None
    assert capture_tabs.indices == [3]
    assert capture_dock.visible_calls == [True]


def test_capture_bridge_forwards_action_cv_review_status_to_timeline():
    capture_widget = _FakeCaptureWidget("recording")
    mw = SimpleNamespace(screen_capture_widget=capture_widget)
    bridge = CaptureBridge(mw)
    payload = {
        "status": "accepted",
        "items": [
            {
                "action_id": "act_000001",
                "status": "exported",
                "exported_total": 1,
            }
        ],
    }

    bridge.on_action_cv_review_status_changed(payload)

    assert capture_widget.action_cv_status_projection == payload


def test_capture_bridge_forwards_action_cv_retry_and_cancel_requests(tmp_path):
    capture_widget = _FakeCaptureWidget(tmp_path)
    panel = _FakeConsumerCommandPanel()
    mw = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_widget=panel,
    )
    bridge = CaptureBridge(mw)

    bridge.on_action_cv_retry_requested(
        {"recording_dir": str(tmp_path), "action_id": "act_000001"}
    )
    bridge.on_action_cv_retry_requested(
        {
            "recording_dir": str(tmp_path),
            "action_ids": ["act_000001", "act_000002"],
            "scope": "failed",
        }
    )
    bridge.on_action_cv_cancel_requested({"recording_dir": str(tmp_path)})

    assert capture_widget.retry_recording_dirs == [str(tmp_path), str(tmp_path)]
    assert capture_widget.retry_action_ids == [
        ("act_000001",),
        ("act_000001", "act_000002"),
    ]
    assert capture_widget.cancel_calls == 1
    assert panel.consumer_command_results[0] == {
        "command": "retry",
        "started": True,
        "action_id": "act_000001",
        "action_ids": ["act_000001"],
        "scope": "",
    }
    assert panel.consumer_command_results[1] == {
        "command": "retry",
        "started": True,
        "action_id": "",
        "action_ids": ["act_000001", "act_000002"],
        "scope": "failed",
    }
    assert panel.consumer_command_results[2] == {
        "command": "cancel",
        "cancelled": True,
    }


def test_capture_bridge_opens_action_cv_llm_capture_settings():
    capture_widget = _FakeCaptureWidget("recording")
    mw = SimpleNamespace(screen_capture_widget=capture_widget)
    bridge = CaptureBridge(mw)

    opened = bridge.on_action_cv_review_settings_requested(
        {"target": "capture_action_cv_llm"}
    )

    assert opened is True
    assert capture_widget.settings_pages == ["action_cv_llm"]


def test_capture_bridge_imports_action_cv_targets_into_project_graph(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)
    candidate_id = status.items[0].primary_candidate_id
    ActionCvReviewStore.for_recording(tmp_path).accept(
        action_id="act_000001",
        candidate_id=candidate_id,
    )
    ActionCvAcceptedCandidateExporter.for_recording(tmp_path).export()
    graph_manager = GraphManager()
    canvas_controller = _FakeCanvasControllerForProjectImport(graph_manager)
    panel = _FakeProjectImportPanel()
    mw = SimpleNamespace(
        screen_capture_widget=_FakeCaptureWidget(tmp_path),
        canvas_controller=canvas_controller,
        action_cv_review_widget=panel,
    )
    bridge = CaptureBridge(mw)

    bridge.on_action_cv_project_import_requested({"recording_dir": str(tmp_path)})

    assert len(graph_manager.elements) == 1
    imported = next(iter(graph_manager.elements.values()))
    assert imported.properties["candidate_id"] == candidate_id
    assert canvas_controller.refresh_count == 1
    assert panel.last_project_import_result["added_total"] == 1


def test_action_cv_status_projection_reports_privacy_block(tmp_path):
    _session_with_clickable_rectangle(tmp_path)

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            run_llm_planning=True,
            image_privacy_mode=IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=_FakeActionLlmClient(_llm_plan_response_text()),
    )
    status = build_action_cv_status(tmp_path)

    assert result.llm_planning is not None
    assert result.llm_planning.items[0].response.status == "blocked_privacy"
    assert status.status == "failed_retryable"
    assert status.items[0].status == "blocked_privacy"
    assert status.failed_total == 1


def test_action_cv_status_projection_ignores_stale_actions_when_jobs_are_current(
    tmp_path,
):
    layout = ActionCvArtifactLayout.for_recording(tmp_path)
    layout.ensure()
    _write_jsonl(
        layout.jobs_dir / "jobs_000001.jsonl",
        [
            {
                "job_id": "job_000001",
                "action_id": "act_current",
                "bundle_ref": "bundles/act_current.json",
                "status": "pending",
            }
        ],
    )
    _write_json(
        layout.bundles_dir / "act_old.json",
        {"action_id": "act_old"},
    )
    _write_json(
        layout.llm_responses_dir / "llm_req_act_old.response.json",
        {"action_id": "act_old", "status": "parsed"},
    )

    status = build_action_cv_status(tmp_path)

    assert status.actions_total == 1
    assert [item.action_id for item in status.items] == ["act_current"]
    assert status.items[0].status == "ready"


def test_action_cv_status_projection_prefers_current_queue_over_stale_response_files(
    tmp_path,
):
    layout = ActionCvArtifactLayout.for_recording(tmp_path)
    layout.ensure()
    _write_jsonl(
        layout.jobs_dir / "jobs_000001.jsonl",
        [
            {
                "job_id": "job_000001",
                "action_id": "act_000001",
                "bundle_ref": "bundles/act_000001.json",
                "status": "pending",
            }
        ],
    )
    _write_json(
        layout.llm_responses_dir / "llm_req_act_000001_old.response.json",
        {"action_id": "act_000001", "status": "blocked_privacy"},
    )
    _write_json(
        layout.diagnostics_dir / "llm_planning_queue.json",
        {"schema_version": 1, "cancelled": False, "items": [], "diagnostics": []},
    )

    status = build_action_cv_status(tmp_path)

    assert status.actions_total == 1
    assert status.items[0].action_id == "act_000001"
    assert status.items[0].metadata["llm_status"] == ""
    assert status.items[0].status == "ready"


def test_action_litellm_client_invokes_cv_role_with_privacy_prepared_image(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    request = ActionLlmRequestBuilder(
        tmp_path,
        build_result.layout,
    ).build_request(build_result.bundles[0])
    runtime = _FakeActionRuntime(_llm_plan_response_text())
    llm_settings = SimpleNamespace(
        use_global_generation_params=True,
        temperature=0.25,
        max_tokens=512,
        timeout=12,
        retry_count=1,
        custom_prompt="Prefer UI targets.",
    )
    settings_manager = _FakeLlmSettingsManager()
    _set_llm_profile(
        settings_manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5.4",
    )
    settings_manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    settings_manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5.4")

    progress_events: list[dict] = []

    def _cancel_requested() -> bool:
        return False

    response = ActionCvLiteLlmClient(
        layout_root=build_result.layout.root,
        runtime=runtime,
        profile_service=LLMProfileService(settings_manager=settings_manager),
        llm_settings=llm_settings,
    ).invoke_action_labeling(
        request,
        cancel_requested=_cancel_requested,
        progress_callback=lambda payload: progress_events.append(dict(payload)),
    )

    assert response.text
    assert response.model == "fake-cv-model"
    assert runtime.request is not None
    assert runtime.request.feature == "cv"
    assert runtime.request.profile_id == "cv-main"
    assert runtime.request.model_id == "openai/gpt-5.4"
    assert runtime.request.temperature == 0.25
    assert runtime.request.max_tokens == 512
    assert runtime.request.timeout_seconds == CV_VLM_TRANSPORT_TIMEOUT_SECONDS
    assert runtime.request.retry_count == 1
    assert runtime.request.cancel_requested is _cancel_requested
    assert runtime.request.client_request_id.startswith(
        f"screph-action-cv-{request.request_id}-"
    )
    assert runtime.request.image_path
    assert "Prefer UI targets." in runtime.request.system_prompt
    assert runtime.image_existed_during_invoke is True
    assert progress_events[0]["event"] == "llm_transport_starting"
    assert progress_events[0]["transport_timeout_minutes"] == 120
    assert progress_events[-1]["event"] == "llm_transport_finished"


def test_action_litellm_visual_attachment_builds_contact_sheet(tmp_path):
    first = tmp_path / "action_cv" / "llm" / "images" / "first.png"
    second = tmp_path / "action_cv" / "llm" / "images" / "second.png"
    first.parent.mkdir(parents=True)
    _write_png_with_rectangle(first)
    _write_png_with_rectangle(second)
    request = ActionLlmLabelingRequest(
        request_id="req",
        action_id="act_000001",
        bundle_ref="bundles/act_000001.json",
        prompt_version="test",
        method_catalog_version="test",
        system_prompt="system",
        user_prompt="user",
        image_refs=(
            ActionLlmImageRef(
                phase="action",
                frame_id="frm_000001",
                path="llm/images/first.png",
                primary=True,
            ),
            ActionLlmImageRef(
                phase="after",
                frame_id="frm_000002",
                path="llm/images/second.png",
            ),
        ),
    )

    attachment = build_visual_attachment(
        request,
        layout_root=tmp_path / "action_cv",
    )

    try:
        assert attachment.image_count == 2
        assert attachment.cleanup is True
        assert attachment.path is not None
        assert attachment.path.exists()
    finally:
        if attachment.path is not None:
            attachment.path.unlink(missing_ok=True)


def test_llm_planning_queue_writes_response_and_plan_artifacts(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    queue_path = tmp_path / "action_cv" / "diagnostics" / "llm_planning_queue.json"
    progress_summaries: list[dict] = []
    finished_progress: list[dict] = []

    def _capture_progress(payload: dict) -> None:
        if payload.get("event") == "llm_item_finished":
            finished_progress.append(dict(payload))
            progress_summaries.append(
                json.loads(queue_path.read_text(encoding="utf-8"))
            )

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        client_id="fake-model",
    ).run(build_result.bundles, progress_callback=_capture_progress)

    assert result.stats["plans_total"] == 1
    assert result.items[0].response.status == "parsed"
    assert result.items[0].plan is not None
    assert result.items[0].plan.plan_id == "llm_plan_001"
    assert client.calls == 1
    assert result.items[0].request_path.exists()
    assert result.items[0].response_path is not None
    assert result.items[0].response_path.exists()
    assert (tmp_path / "action_cv" / "diagnostics" / "llm_planning_queue.json").exists()
    assert finished_progress[0]["actions_done"] == 1
    assert finished_progress[0]["actions_total"] == 1
    assert progress_summaries[0]["items"][0]["action_id"] == "act_000001"
    assert progress_summaries[0]["items"][0]["status"] == "parsed"


def test_llm_planning_queue_blocks_unredacted_image_policy(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    builder = ActionLlmRequestBuilder(
        tmp_path,
        build_result.layout,
        image_privacy_mode=IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED,
    )

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        request_builder=builder,
        client_id="fake-model",
        use_cache=False,
    ).run(build_result.bundles)

    assert client.calls == 0
    assert result.items[0].response.status == "blocked_privacy"
    assert "llm_privacy_unredacted_images_blocked" in _codes(result.diagnostics)


def test_llm_planning_queue_uses_disk_cache_on_second_run(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    first_client = _FakeActionLlmClient(_llm_plan_response_text())
    queue = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        first_client,
        client_id="fake-model",
    )

    first = queue.run(build_result.bundles)
    second_client = _FakeActionLlmClient(RuntimeError("should not call"))
    second = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        second_client,
        client_id="fake-model",
    ).run(build_result.bundles)

    assert first.items[0].response.status == "parsed"
    assert second.items[0].response.status == "cache_hit"
    assert second.items[0].response.cache_hit is True
    assert second.items[0].plan is not None
    assert second_client.calls == 0


def test_llm_planning_queue_retries_transient_client_failure(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(
        RuntimeError("temporary"),
        _llm_plan_response_text(plan_id="llm_plan_retry"),
    )

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        client_id="fake-retry",
        retry_count=1,
        use_cache=False,
    ).run(build_result.bundles)

    assert client.calls == 2
    assert result.items[0].plan is not None
    assert result.items[0].plan.plan_id == "llm_plan_retry"
    assert "llm_client_invoke_failed" in _codes(result.diagnostics)


def test_llm_planning_queue_passes_cancel_and_progress_into_client(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    progress_events: list[dict] = []

    def _cancel_requested() -> bool:
        return False

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        client_id="fake-cancellable",
        use_cache=False,
    ).run(
        build_result.bundles,
        cancel_requested=_cancel_requested,
        progress_callback=lambda payload: progress_events.append(dict(payload)),
    )

    assert result.items[0].response.status == "parsed"
    assert client.cancel_requested_values == [_cancel_requested]
    assert client.progress_callbacks[0] is not None
    client.progress_callbacks[0](
        {
            "event": "llm_transport_starting",
            "action_id": "act_000001",
            "request_id": "req",
        }
    )
    assert any(
        event.get("event") == "llm_transport_starting" for event in progress_events
    )


def test_llm_planning_queue_cancel_stops_before_next_action(tmp_path):
    _session_with_two_actions(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    checks = {"count": 0}

    def _cancel_after_first_check() -> bool:
        checks["count"] += 1
        return checks["count"] > 1

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        client_id="fake-cancel",
        use_cache=False,
    ).run(build_result.bundles, cancel_requested=_cancel_after_first_check)

    assert result.cancelled is True
    assert len(result.items) == 1
    assert client.calls == 1
    assert "llm_planning_cancelled" in _codes(result.diagnostics)


def test_llm_planning_queue_cancel_during_client_stops_retries(tmp_path):
    _session_with_clickable_rectangle(tmp_path)
    build_result = ActionCvInputBuilder(tmp_path).build(write_artifacts=True)
    client = _FakeActionLlmClient(RuntimeError("cancelled by runtime"))
    checks = {"count": 0}

    def _cancel_during_client() -> bool:
        checks["count"] += 1
        return checks["count"] > 1

    result = ActionLlmPlanningQueue(
        tmp_path,
        build_result.layout,
        client,
        client_id="fake-cancel-during-client",
        retry_count=3,
        use_cache=False,
    ).run(build_result.bundles, cancel_requested=_cancel_during_client)

    assert result.cancelled is True
    assert client.calls == 1
    assert "llm_planning_cancelled" in _codes(result.diagnostics)
    assert "llm_client_invoke_failed" not in _codes(result.diagnostics)


def test_action_cv_service_cancel_stops_llm_queue_between_actions(tmp_path):
    _session_with_two_actions(tmp_path)
    client = _FakeActionLlmClient(_llm_plan_response_text())
    checks = {"count": 0}

    def _cancel_after_first_check() -> bool:
        checks["count"] += 1
        return checks["count"] > 1

    result = run_action_cv_consumer_session(
        tmp_path,
        config=ActionCvConsumerRunConfig(
            write_artifacts=True,
            build_llm_requests=True,
            run_llm_planning=True,
            execute_llm_plans=True,
            cache_llm_responses_on_disk=False,
        ),
        llm_client=client,
        cancel_requested=_cancel_after_first_check,
    )

    assert result.llm_planning is not None
    assert result.llm_planning.cancelled is True
    assert len(result.llm_planning.items) == 1
    assert len(result.llm_plan_runs) == 0
    assert client.calls == 1
    status = build_action_cv_status(tmp_path)
    assert status.status == "failed_retryable"
    assert all(item.status == "failed_retryable" for item in status.items)
    assert status.items[0].metadata["llm_queue_cancelled"] is True


def test_reader_rejects_duplicate_action_id_to_avoid_artifact_overwrite(tmp_path):
    image_path = tmp_path / "series" / "frame.png"
    image_path.parent.mkdir()
    image_path.write_bytes(b"present")
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 100,
                "x": 10,
                "y": 20,
            },
            {
                "event_id": "evt_000002",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "time_ms": 200,
                "x": 30,
                "y": 40,
            },
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [_frame_row("action", 0, image_path)],
    )

    result = ActionBundleReader(tmp_path).read()

    assert result.action_count == 1
    assert "duplicate_action_event" in _codes(result.diagnostics)
    assert any(
        diagnostic.code == "duplicate_action_event" and diagnostic.severity == "error"
        for diagnostic in result.diagnostics
    )


def _frame_row(
    phase: str,
    index: int,
    path,
    *,
    event_type: str = "mouse_button_down",
    storage_mode: str = "disk_images",
) -> dict:
    payload = {
        "frame_index": index,
        "frame_id": f"frm_{index + 1:06d}",
        "action_id": "act_000001",
        "event_id": "evt_000001",
        "phase": phase,
        "event_type": event_type,
        "time_ms": 100,
        "capture_elapsed_ms": 100 + index,
        "capture_latency_ms": index,
        "storage_mode": storage_mode,
        "region": {"x": 100, "y": 50, "width": 200, "height": 100},
    }
    if path:
        payload["path"] = str(path)
    return payload


def _llm_plan_response_text(*, plan_id: str = "llm_plan_001") -> str:
    return json.dumps(
        {
            "plan_id": plan_id,
            "action_id": "act_000001",
            "roi": {
                "space": "capture_frame_px",
                "x": 40,
                "y": 20,
                "width": 120,
                "height": 100,
            },
            "steps": [
                {
                    "step_id": "contours",
                    "step_type": "contours_detect",
                    "params": {
                        "threshold1": 20,
                        "threshold2": 80,
                        "contour_area_min": 10,
                    },
                }
            ],
            "confidence": 0.82,
            "rationale": "The click point is inside a rectangular UI target.",
        },
        ensure_ascii=False,
    )


class _FakeActionLlmClient:
    def __init__(self, *responses):
        self._responses = list(responses)
        self.calls = 0
        self.cancel_requested_values = []
        self.progress_callbacks = []

    def invoke_action_labeling(
        self,
        request,
        *,
        cancel_requested=None,
        progress_callback=None,
    ):
        self.calls += 1
        self.cancel_requested_values.append(cancel_requested)
        self.progress_callbacks.append(progress_callback)
        response = (
            self._responses.pop(0) if self._responses else _llm_plan_response_text()
        )
        if isinstance(response, Exception):
            raise response
        return ActionLlmClientResponse(
            text=str(response),
            model="fake-model",
            provider="fake",
            latency_ms=7,
            usage={"total_tokens": 10},
        )


class _FakeLlmSettingsManager:
    def __init__(self):
        self.values: dict[str, object] = {}

    def get_setting(self, key: str, default=None, expected_type=None):
        del expected_type
        return self.values.get(key, default)

    def set_setting(self, key: str, value) -> bool:
        self.values[key] = value
        return True


def _set_llm_profile(
    manager: _FakeLlmSettingsManager,
    *,
    profile_id: str,
    label: str,
    kind: str,
    model: str,
    api_base: str | None = None,
) -> None:
    profiles = manager.values.setdefault("llm.profiles", {})
    assert isinstance(profiles, dict)
    profiles[profile_id] = {
        "label": label,
        "kind": kind,
        "model": model,
        "api_base": api_base,
        "timeout_seconds": 60.0,
        "retry_count": 2,
        "enabled": True,
    }


class _FakeActionRuntime:
    def __init__(self, text: str):
        self.text = text
        self.request = None
        self.image_existed_during_invoke = False

    def invoke(self, request):
        self.request = request
        self.image_existed_during_invoke = (
            bool(request.image_path) and Path(request.image_path).exists()
        )
        return LLMInvokeResponse(
            text=self.text,
            profile_id="fake-profile",
            model="fake-cv-model",
            usage=LLMUsage(prompt_tokens=3, completion_tokens=4, total_tokens=7),
            image_sent=bool(request.image_path),
            latency_ms=13,
        )


class _FakeCaptureWidget:
    def __init__(self, recording_dir):
        self._recording_dir = str(recording_dir)
        self.action_cv_status_projection = None
        self.retry_recording_dirs = []
        self.retry_action_ids = []
        self.cancel_calls = 0
        self.frame_overlays = {}
        self.settings_pages = []
        self.requested_frames = []

    def get_action_cv_recording_dir(self):
        return self._recording_dir

    def get_action_cv_overlay_for_frame(self, frame_index):
        return dict(self.frame_overlays.get(int(frame_index), {}) or {})

    def get_frame(self, frame_index):
        self.requested_frames.append(int(frame_index))
        image = QImage(10, 10, QImage.Format.Format_ARGB32)
        image.fill(0xFF112233)
        return QPixmap.fromImage(image)

    def set_action_cv_status_projection(self, projection):
        self.action_cv_status_projection = projection

    def retry_action_cv_consumer(
        self,
        recording_dir=None,
        *,
        action_id: str = "",
        action_ids=(),
    ):
        self.retry_recording_dirs.append(str(recording_dir or ""))
        ids = tuple(
            str(item or "") for item in tuple(action_ids or ()) if str(item or "")
        )
        if not ids and action_id:
            ids = (str(action_id),)
        self.retry_action_ids.append(ids)
        return True

    def cancel_action_cv_consumer(self):
        self.cancel_calls += 1
        return True

    def show_advanced_settings(self, *, initial_page: str = ""):
        self.settings_pages.append(str(initial_page or ""))


class _FakeCanvasViewForActionCvOverlay:
    def __init__(self):
        self.overlay = {}
        self.cleared = 0

    def set_action_cv_candidate_overlay(self, overlay):
        self.overlay = dict(overlay)

    def clear_action_cv_candidate_overlay(self):
        self.overlay = {}
        self.cleared += 1


class _FakeCanvasControllerForProjectImport:
    def __init__(self, graph_manager):
        self.graph_manager = graph_manager
        self.elements_map = {}
        self.refresh_count = 0

    def refresh_elements_from_graph_manager(self):
        self.refresh_count += 1
        self.elements_map = dict(getattr(self.graph_manager, "elements", {}))


class _FakeCanvasControllerForCvHandoff:
    def __init__(self):
        self.base_image = None
        self.data_manager = SimpleNamespace(
            build_capture_context=lambda **kwargs: {"source_image_hash": "frame-3"},
            set_current_capture_context=self._set_capture_context,
        )

    def _set_capture_context(self, context):
        self.capture_context = context

    def set_base_image(self, pixmap):
        self.base_image = pixmap


class _FakeCaptureTabsForCvHandoff:
    def __init__(self, cv_panel):
        self.cv_panel = cv_panel
        self.indices = []

    def setCurrentIndex(self, index: int):
        self.indices.append(int(index))

    def indexOf(self, widget):
        return 3 if widget is self.cv_panel else -1


class _FakeDockForCvHandoff:
    def __init__(self):
        self.visible_calls = []

    def setVisible(self, visible):
        self.visible_calls.append(bool(visible))


class _FakeProjectImportPanel:
    def __init__(self):
        self.last_project_import_result = None

    def set_project_import_result(self, payload):
        self.last_project_import_result = dict(payload or {})


class _FakeConsumerCommandPanel:
    def __init__(self):
        self.consumer_command_results = []

    def set_consumer_command_result(self, payload):
        self.consumer_command_results.append(dict(payload or {}))


def _session_with_single_action(tmp_path):
    image_path = tmp_path / "series" / "frame.png"
    image_path.parent.mkdir()
    image_path.write_bytes(b"source-frame")
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 110,
                "y": 60,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            _frame_row(
                "action",
                0,
                "series/frame.png",
            )
        ],
    )
    return image_path


def _contours_plan() -> ActionCvPlan:
    return ActionCvPlan(
        plan_id="plan_000001",
        action_id="act_000001",
        planner="test",
        roi=Rect(40, 20, 120, 100, CAPTURE_FRAME_PX),
        steps=(
            {
                "step_id": "contours",
                "step_type": "contours_detect",
                "params": {
                    "threshold1": 20,
                    "threshold2": 80,
                    "blur": 3,
                    "contour_area_min": 10,
                },
            },
        ),
    )


def _session_with_clickable_rectangle(tmp_path):
    image_path = tmp_path / "series" / "frame.png"
    image_path.parent.mkdir()
    _write_png_with_rectangle(image_path)
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 100,
                "y": 75,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                **_frame_row("action", 0, "series/frame.png"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            }
        ],
    )
    return image_path


def _session_with_clickable_rectangle_phases(tmp_path):
    series = tmp_path / "series"
    before = series / "before.png"
    action = series / "action.png"
    after = series / "after.png"
    series.mkdir()
    _write_png_with_rectangle(before)
    _write_png_with_rectangle(action)
    _write_png_with_rectangle(after)
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 100,
                "y": 75,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                **_frame_row("before", 0, "series/before.png"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            },
            {
                **_frame_row("action", 1, "series/action.png"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            },
            {
                **_frame_row("after", 2, "series/after.png"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            },
        ],
    )


def _session_with_two_actions(tmp_path):
    first = tmp_path / "series" / "frame.png"
    second = tmp_path / "series" / "frame2.png"
    first.parent.mkdir()
    _write_png_with_rectangle(first)
    _write_png_with_rectangle(second)
    _write_jsonl(
        tmp_path / "action_events.jsonl",
        [
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 100,
                "time_seconds": 0.1,
                "source": "test",
                "x": 100,
                "y": 75,
            },
            {
                "event_id": "evt_000002",
                "action_id": "act_000002",
                "type": "mouse_button_down",
                "button": "left",
                "time_ms": 200,
                "time_seconds": 0.2,
                "source": "test",
                "x": 100,
                "y": 75,
            },
        ],
    )
    _write_jsonl(
        tmp_path / "action_frame_index.jsonl",
        [
            {
                **_frame_row("action", 0, "series/frame.png"),
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            },
            {
                **_frame_row("action", 1, "series/frame2.png"),
                "action_id": "act_000002",
                "event_id": "evt_000002",
                "event_type": "mouse_button_down",
                "time_ms": 200,
                "region": {"x": 0, "y": 0, "width": 200, "height": 150},
            },
        ],
    )


def _write_png_with_rectangle(path) -> None:
    cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")
    image = np.full((150, 200, 3), 245, dtype=np.uint8)
    cv2.rectangle(image, (70, 50), (130, 95), (30, 30, 30), 2)
    cv2.rectangle(image, (74, 54), (126, 91), (230, 230, 230), -1)
    cv2.imwrite(str(path), image)


class _ActionCvPointPromptTestMethod(PromptSegmentationMethod):
    name = "ActionCvPointPromptTest"
    display_name = "Action CV Point Prompt Test"
    step_type = "action_cv_point_prompt_test"
    category = "test"

    def get_default_params(self, panel):
        return {"padding": 8}

    def run(self, panel, roi_img, params, *, force_save: bool = False):
        return CVResult(mask=None, contours=None, metrics={}, preview_qimg=None)

    def run_with_point(self, panel, full_img, point_xy, params):
        cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")
        height, width = full_img.shape[:2]
        px, py = int(point_xy[0]), int(point_xy[1])
        padding = max(1, int(params.get("padding", 8) or 8))
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.rectangle(
            mask,
            (max(0, px - padding), max(0, py - padding)),
            (min(width - 1, px + padding), min(height - 1, py + padding)),
            255,
            -1,
        )
        contours, _hierarchy = cv2.findContours(
            mask,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE,
        )
        return CVResult(
            mask=mask,
            contours=list(contours),
            metrics={"point_prompt_test": True},
            preview_qimg=None,
        )


class _FakeFrame:
    def save(self, path: str, image_format: str) -> bool:
        assert image_format == "PNG"
        with open(path, "wb") as handle:
            handle.write(b"live-frame")
        return True


class _FakeFrameProvider:
    def get_frame(self, frame_index: int):
        assert frame_index == 0
        return _FakeFrame()


def _write_jsonl(path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _write_json(path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _read_jsonl(path) -> list[dict]:
    if not Path(path).exists():
        return []
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _codes(diagnostics) -> set[str]:
    return {diagnostic.code for diagnostic in diagnostics}
