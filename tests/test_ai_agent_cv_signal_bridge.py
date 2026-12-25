from __future__ import annotations

import logging
from types import SimpleNamespace

from ai_agent.integrations.cv_signal_bridge import install_cv_signal_bridge


class _FakeSignal:
    def __init__(self) -> None:
        self.handlers = []

    def connect(self, handler) -> None:
        self.handlers.append(handler)

    def disconnect(self, handler) -> None:
        self.handlers.remove(handler)

    def emit(self, *args) -> None:
        for handler in tuple(self.handlers):
            handler(*args)


class _FakeCombo:
    def __init__(self, data: str) -> None:
        self.currentIndexChanged = _FakeSignal()
        self._data = data

    def currentData(self, _role=None):
        return self._data

    def currentText(self) -> str:
        return self._data


class _Runtime:
    def __init__(self) -> None:
        self.events = []

    def publish_event(self, **kwargs):
        self.events.append(kwargs)
        return kwargs


def _panel():
    linear_spec = SimpleNamespace(
        steps=[
            SimpleNamespace(type="blur", enabled=True),
            SimpleNamespace(type="ocr", enabled=False),
        ]
    )
    graph_spec = SimpleNamespace(
        nodes=[
            SimpleNamespace(type="source"),
            SimpleNamespace(type="ocr"),
        ],
        edges=[SimpleNamespace(id="edge-1")],
    )
    return SimpleNamespace(
        result_ready=_FakeSignal(),
        destroyed=_FakeSignal(),
        mode_box=_FakeCombo("single_method"),
        single_method_box=_FakeCombo("canny"),
        method_params_editor=SimpleNamespace(params_changed=_FakeSignal()),
        pipeline_editor=SimpleNamespace(
            get_runtime_mode_key=lambda: "pipeline_graph"
        ),
        pipeline_linear_editor=SimpleNamespace(
            changed=_FakeSignal(),
            get_spec=lambda: linear_spec,
        ),
        pipeline_graph_editor=SimpleNamespace(
            changed=_FakeSignal(),
            get_graph_spec=lambda: graph_spec,
        ),
    )


def _industrial_plan_and_run():
    from screen_selector.cv.industrial.domain.actions import (
        IndustrialAction,
        IndustrialActionStep,
    )
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
    from screen_selector.cv.industrial.domain.runs import IndustrialCvRun

    plan = IndustrialCvPlan(
        plan_id="industrial-plan-bridge",
        metadata={"plan_ref": "plans/industrial-plan-bridge.json"},
        actions=(
            IndustrialAction(
                action_id="ia-bridge",
                action_type="measure_single_part",
                source_ref="frame",
                steps=(IndustrialActionStep(id="emit", step_type="emit_result"),),
            ),
        ),
    )
    run = IndustrialCvRun(
        run_id="industrial-run-bridge",
        plan_id=plan.plan_id,
        status="completed",
    )
    return plan, run


def test_install_is_idempotent_and_disconnects_only_owned_handlers():
    panel = _panel()
    runtime = _Runtime()

    def foreign_handler(*_args):
        return None

    panel.result_ready.connect(foreign_handler)

    first = install_cv_signal_bridge(panel, runtime)
    second = install_cv_signal_bridge(panel, runtime)

    assert first is second
    assert panel.ai_agent_cv_signal_bridge is first
    assert len(panel.result_ready.handlers) == 2

    first.disconnect()

    assert panel.result_ready.handlers == [foreign_handler]
    assert first.connected is False


def test_result_ready_publishes_compact_finished_and_failed_events():
    panel = _panel()
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)
    opaque_mask = object()
    opaque_frame = object()

    panel.result_ready.emit(
        {
            "mask": opaque_mask,
            "contours": [object(), object()],
            "detections": [object()],
            "elements": [object(), object(), object()],
            "text": "hello",
            "metrics": {
                "status": "ok",
                "method": "canny",
                "runtime": "advanced_method_flow",
                "duration_ms": 7.5,
            },
            "frame": opaque_frame,
            "preview_qimg": object(),
        }
    )
    panel.result_ready.emit(
        {
            "metrics": {
                "status": "runtime_error",
                "error": "invalid threshold",
                "error_code": "cv.threshold",
            }
        }
    )

    finished, failed = runtime.events
    assert finished["kind"] == "agent.cv.run_finished"
    assert finished["payload"] == {
        "status": "ok",
        "error": "",
        "error_code": "",
        "method": "canny",
        "runtime": "advanced_method_flow",
        "duration_ms": 7.5,
        "mask_available": True,
        "contour_count": 2,
        "detection_count": 1,
        "element_count": 3,
        "text_length": 5,
    }
    assert opaque_mask not in finished["payload"].values()
    assert opaque_frame not in finished["payload"].values()
    assert failed["kind"] == "agent.cv.run_failed"
    assert failed["payload"]["error_code"] == "cv.threshold"


def test_industrial_context_enriches_cv_events_with_mode_revision_and_refs():
    panel = _panel()
    plan, run = _industrial_plan_and_run()
    panel.industrial_cv_plan = plan
    panel.industrial_cv_run = run
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)

    panel.result_ready.emit({"metrics": {"status": "ok", "method": "industrial"}})
    panel.mode_box.currentIndexChanged.emit(1)
    panel.method_params_editor.params_changed.emit("industrial", {})
    panel.pipeline_linear_editor.changed.emit()
    panel.pipeline_graph_editor.changed.emit()

    assert len(runtime.events) == 5
    for event in runtime.events:
        payload = event["payload"]
        assert payload["cv_mode"] == "industrial"
        assert payload["context_revision"].startswith("sha256:")
        assert payload["plan_ref"] == "plans/industrial-plan-bridge.json"
        assert payload["run_ref"] == "run:industrial-run-bridge"
        assert payload["summary"]["action_count"] == 1
        assert payload["summary"]["action_types"] == ["measure_single_part"]


def test_ground_robotics_context_enriches_cv_events_with_redacted_summary():
    panel = _panel()
    raw_marker = object()
    panel.ground_robotics_cv_run = {
        "cv_mode": "ground_robotics",
        "run_id": "ground-run-bridge",
        "status": "needs_review",
        "source_id": "ground-source",
        "artifact_refs": {
            "obstacles": "artifacts/obstacles.jsonl",
            "map": "artifacts/map.json",
        },
        "diagnostics": [{"code": "tf_stale"}],
        "outputs": {
            "obstacles": [{"obstacle_id": "obs_1"}],
            "tracks": [{"track_id": "track_1"}],
            "traversability": [{"cell_id": "cell_1", "class": "unknown"}],
            "localization_state": "tracking",
            "map_state": "ready",
        },
    }
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            }
        ],
        "time_contract": {
            "clock_domains": ["robot_clock"],
            "sync_status": "ok",
        },
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map", "camera_front"],
            "missing_edges": [],
            "stale_edges": ["odom->base_link"],
        },
        "calibration_status": "valid",
        "raw_images": [raw_marker],
    }
    panel.ground_robotics_cv_plan = {
        "schema_version": "ground-robot-cv-plan.v1",
        "cv_mode": "ground_robotics",
        "plan_id": "ground-plan-bridge",
        "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
        "control_policy": "no_direct_control",
        "actions": [
            {
                "action_id": "bridge-traversability",
                "action_type": "analyze_traversability",
                "steps": [
                    {"step_id": "gray", "step_type": "preprocess_grayscale"},
                    {"step_id": "morph", "step_type": "morph"},
                ],
            }
        ],
    }
    panel.ground_robotics_cv_export_draft = {
        "schema_version": "ground-robotics-cv-export-manifest.v1",
        "export_ref": "exports/ground/export_manifest.json",
        "session_id": "ground-session-bridge",
        "run_id": "ground-run-bridge",
        "run_ref": "runs/ground-run-bridge/run.json",
        "plan_ref": "plans/ground-plan-bridge.json",
        "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
        "artifacts": [
            {
                "artifact_key": "mcap_replay",
                "artifact_ref": "exports/ground/replay.mcap",
            }
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#ground-review-bridge"],
        "type_catalog_id": "ground_robotics",
        "publishes_control": False,
        "metadata": {
            "projection_manifest_ref": "exports/ground/projection_manifest.json"
        },
    }
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)

    panel.result_ready.emit({"metrics": {"status": "ok", "method": "ground_robotics"}})

    payload = runtime.events[0]["payload"]
    assert payload["cv_mode"] == "ground_robotics"
    assert payload["context_revision"].startswith("sha256:")
    assert payload["plan_ref"] == "plan:ground-plan-bridge"
    assert payload["run_ref"] == "run:ground-run-bridge"
    assert payload["export_ref"] == "exports/ground/export_manifest.json"
    assert payload["sensor_bundle_ref"] == "sources/ground/sensor_bundle.json"
    assert payload["summary"] == {
        "plan_id": "ground-plan-bridge",
        "plan_action_count": 1,
        "plan_step_count": 2,
        "plan_validation_codes": [],
        "export_artifact_count": 1,
        "export_review_ref_count": 1,
        "export_projection_ref": "exports/ground/projection_manifest.json",
        "export_publishes_control": False,
        "runtime_state": "needs_review",
        "source_id": "ground-source",
        "artifact_count": 2,
        "diagnostic_count": 1,
        "obstacle_count": 1,
        "track_count": 1,
        "traversability_count": 1,
        "localization_state": "tracking",
        "map_state": "ready",
        "stream_count": 1,
        "sync_status": "ok",
        "clock_domain_count": 1,
        "missing_tf_edges": 0,
        "stale_tf_edges": 1,
        "calibration_status": "valid",
        "markup_candidate_count": 0,
        "review_state": "not_reviewed",
    }
    assert raw_marker not in _walk_values(payload)
    assert "raw_images" not in str(payload)


def test_ground_robotics_dedicated_events_publish_redacted_payloads():
    panel = _panel()
    raw_marker = object()
    panel.ground_robotics_cv_diagnostic_raised = _FakeSignal()
    panel.ground_robotics_cv_artifact_ready = _FakeSignal()
    panel.ground_robotics_cv_review_required = _FakeSignal()
    panel.ground_robotics_cv_run = {
        "cv_mode": "ground_robotics",
        "run_id": "ground-run-events",
        "status": "needs_review",
        "source_id": "ground-source-events",
        "diagnostics": [{"code": "tf_stale"}],
        "outputs": {"obstacles": [{"obstacle_id": "obs_1"}]},
    }
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
        "raw_images": [raw_marker],
    }
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)

    panel.ground_robotics_cv_diagnostic_raised.emit(
        {
            "run_id": "ground-run-events",
            "source_id": "ground-source-events",
            "artifact_ref": "artifacts/diagnostics.jsonl",
            "code": "tf_stale",
            "severity": "warning",
            "message": "TF edge is stale",
            "validity_state": "invalid",
            "raw_payload": raw_marker,
            "requires_review": True,
        }
    )
    panel.ground_robotics_cv_artifact_ready.emit(
        {
            "run_id": "ground-run-events",
            "source_id": "ground-source-events",
            "artifact_key": "tum_trajectory",
            "artifact_ref": "runs/ground-run-events/exports/trajectory.tum",
            "artifact_role": "pose_trajectory",
            "format": "tum",
            "frame_id": "map",
            "raw_payload": raw_marker,
            "review_required": True,
        }
    )
    panel.ground_robotics_cv_review_required.emit(
        {
            "run_id": "ground-run-events",
            "source_id": "ground-source-events",
            "reason": "artifact_requires_review",
            "artifact_refs": ["artifacts/obstacles.jsonl"],
            "markup_candidate_ref": "ground_robotics:ground-source-events:obstacle:obs_1",
            "raw_payload": raw_marker,
        }
    )

    diagnostic, artifact, review = runtime.events
    assert diagnostic["kind"] == "agent.cv.diagnostic_raised"
    assert diagnostic["payload"]["cv_mode"] == "ground_robotics"
    assert diagnostic["payload"]["code"] == "tf_stale"
    assert diagnostic["payload"]["requires_review"] is True
    assert artifact["kind"] == "agent.cv.artifact_ready"
    assert artifact["payload"]["artifact_key"] == "tum_trajectory"
    assert artifact["payload"]["publishes_control"] is False
    assert review["kind"] == "agent.cv.review_required"
    assert review["payload"]["artifact_count"] == 1
    assert review["payload"]["markup_candidate_count"] == 1
    for event in runtime.events:
        assert event["payload"]["context_revision"].startswith("sha256:")
        assert raw_marker not in _walk_values(event["payload"])
        assert "raw_payload" not in str(event["payload"])


def test_ground_robotics_context_updated_method_publishes_enriched_event():
    panel = _panel()
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "source_id": "ground-source-updated",
        "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            }
        ],
        "time_contract": {"clock_domains": ["robot_clock"], "sync_status": "ok"},
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map"],
            "missing_edges": [],
            "stale_edges": [],
        },
        "calibration_status": "valid",
    }
    runtime = _Runtime()
    bridge = install_cv_signal_bridge(panel, runtime)

    bridge.publish_ground_robotics_context_updated(
        {
            "source_id": "ground-source-updated",
            "sensor_bundle_ref": "sources/ground/sensor_bundle.json",
            "sensor_context_ref": "sources/ground/sensor_bundle.json",
            "update_reason": "sensor_context_evidence_persisted",
            "raw_payload": object(),
        }
    )

    event = runtime.events[0]
    payload = event["payload"]
    assert event["kind"] == "agent.cv.ground_robotics.context_updated"
    assert payload["source_id"] == "ground-source-updated"
    assert payload["sensor_bundle_ref"] == "sources/ground/sensor_bundle.json"
    assert payload["context_ref"] == "sources/ground/sensor_bundle.json"
    assert payload["update_reason"] == "sensor_context_evidence_persisted"
    assert payload["cv_mode"] == "ground_robotics"
    assert payload["context_revision"].startswith("sha256:")
    assert "raw_payload" not in str(payload)


def test_mode_params_and_pipeline_events_use_metadata_only():
    panel = _panel()
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)

    panel.mode_box.currentIndexChanged.emit(1)
    panel.method_params_editor.params_changed.emit(
        "canny",
        {"threshold2": object(), "threshold1": object()},
    )
    panel.pipeline_linear_editor.changed.emit()
    panel.pipeline_graph_editor.changed.emit()

    mode, params, linear, graph = runtime.events
    assert mode["kind"] == "agent.cv.mode_changed"
    assert mode["payload"]["method"] == "canny"
    assert mode["payload"]["runtime_mode"] == "pipeline_graph"
    assert params["kind"] == "agent.cv.method_params_changed"
    assert params["payload"] == {
        "mode": "canny",
        "param_count": 2,
        "param_keys": ["threshold1", "threshold2"],
        "truncated": False,
    }
    assert linear["payload"]["step_count"] == 2
    assert linear["payload"]["enabled_step_count"] == 1
    assert linear["payload"]["step_types"] == ["blur", "ocr"]
    assert graph["payload"]["node_count"] == 2
    assert graph["payload"]["edge_count"] == 1
    assert graph["payload"]["node_types"] == ["source", "ocr"]


def test_destroyed_disconnects_bridge_handlers():
    panel = _panel()
    runtime = _Runtime()
    bridge = install_cv_signal_bridge(panel, runtime)

    panel.destroyed.emit(panel)

    assert bridge.connected is False
    assert panel.result_ready.handlers == []
    assert panel.destroyed.handlers == []


def test_builder_errors_are_logged_and_do_not_escape_signal(caplog):
    panel = _panel()
    runtime = _Runtime()
    install_cv_signal_bridge(panel, runtime)

    with caplog.at_level(logging.ERROR):
        panel.result_ready.emit({"metrics": object()})
        panel.method_params_editor.params_changed.emit("canny", object())

    assert runtime.events == []
    assert "agent.cv.result_ready" in caplog.text
    assert "agent.cv.method_params_changed" in caplog.text


def _walk_values(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk_values(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_values(item)
        return
    yield value
