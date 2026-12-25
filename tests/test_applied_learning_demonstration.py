"""Learning lesson receipts cannot turn a foreign or incomplete inference into success."""
from types import SimpleNamespace
from dataclasses import replace

import pytest

from application_test_lab.applied_learning_demo.content import SCENES
from application_test_lab.applied_learning_demo.runtime import CandidateRuntime
from runtime.ml.model_target import MODEL_CLASSIFICATION_CHANNEL
from runtime.sources.contracts import CoordinateSpace, SourceKind, SourceSpec
from runtime.inspection.contracts import RuntimeChannelSample, FrameReference
from runtime.control.contracts import RuntimeSessionRef, RuntimeStateSnapshot
from tests.demo_photos import load_photo


def receipt(*, metadata=None, terminal=True, frames=1, predictions=None):
    candidate = SimpleNamespace(run_id="run:one", checkpoint_digest="checkpoint:one",
                                candidate_manifest_digest="manifest:one")
    photo = load_photo("coins")
    digest = "sha256:" + photo.provenance["sha256"]
    source = SourceSpec(source_id="photo:one", kind=SourceKind.CURRENT_IMAGE,
        source_ref=str(photo.path), source_revision=digest,
        coordinate_space=CoordinateSpace(coordinate_space_id="photo:pixels",
            revision="pixels:one", width=1600, height=1000))
    prediction = RuntimeChannelSample(channel_id=MODEL_CLASSIFICATION_CHANNEL,
        session_id="session:one", sequence=1,
        frame_ref=FrameReference(source_id="photo:one", session_id="session:one",
            frame_id="frame:one", sequence=0, coordinate_space_revision="pixels:one"),
        inline_payload={"predictions": [{"class_id": "class:flowers-daisy", "score": 0.2}]
                        if predictions is None else predictions})
    state = SimpleNamespace(
        control_snapshot=RuntimeStateSnapshot(state_schema_version="model:1",
            session=RuntimeSessionRef(target_instance_id="instance:one", session_id="session:one",
                state_revision=1, backend_contract_version="1.0"),
            state={"terminal_receipt": terminal, "frames_processed": frames,
                   "source_id": source.source_id, "source_revision": source.source_revision}),
        inspection_snapshot=SimpleNamespace(latest_samples=[prediction]),
        active_descriptor=SimpleNamespace(target_id="target:one", metadata=metadata or {
            "model_kind": "candidate", "model_id": candidate.run_id,
            "model_manifest_digest": candidate.candidate_manifest_digest}))
    runtime = object.__new__(CandidateRuntime)
    runtime.source = source
    runtime.expected_path = photo.path.resolve()
    runtime.expected_digest = digest
    runtime.window = SimpleNamespace(controller=SimpleNamespace(refresh_state=lambda: state))
    return runtime, candidate


@pytest.mark.parametrize("mismatch", ["frame_source", "state_source", "state_revision",
    "coordinate_revision", "session", "source_path", "source_digest", "source_kind", "missing_source"])
def test_foreign_or_stale_photo_prediction_is_rejected(mismatch):
    runtime, candidate = receipt()
    state = runtime.window.controller.refresh_state()
    prediction = state.inspection_snapshot.latest_samples[0]
    if mismatch.startswith("state_"):
        field = "source_id" if mismatch == "state_source" else "source_revision"
        state.control_snapshot = replace(state.control_snapshot,
            state={**state.control_snapshot.state, field: "foreign:photo"})
    elif mismatch == "session":
        state.control_snapshot = replace(state.control_snapshot,
            session=replace(state.control_snapshot.session, session_id="session:old"))
    elif mismatch in {"frame_source", "coordinate_revision"}:
        field = "source_id" if mismatch == "frame_source" else "coordinate_space_revision"
        state.inspection_snapshot.latest_samples[0] = replace(prediction,
            frame_ref=replace(prediction.frame_ref, **{field: "foreign:photo"}))
    elif mismatch == "missing_source":
        runtime.source = None
    else:
        change = {"source_path": {"source_ref": str(runtime.expected_path.with_name("other.png"))},
                  "source_digest": {"source_revision": "sha256:" + "0" * 64},
                  "source_kind": {"kind": SourceKind.VIDEO}}[mismatch]
        runtime.source = replace(runtime.source, **change)
    with pytest.raises(RuntimeError, match="photograph"):
        runtime.evidence(candidate)


def test_photo_oracle_accepts_actual_capture_file_resolver_hash():
    from runtime.sources.contracts import SourceTimingMode
    from screen_selector.capture.application.source_resolver import CaptureSourceResolver
    runtime, _candidate = receipt()
    runtime.source = CaptureSourceResolver().resolve_file(
        str(runtime.expected_path), timing=SourceTimingMode.NATIVE)
    assert runtime.validate_source() is True
    assert runtime.source.source_revision == runtime.expected_digest


def test_prediction_without_frame_identity_is_rejected():
    runtime, candidate = receipt()
    state = runtime.window.controller.refresh_state()
    prediction = state.inspection_snapshot.latest_samples[0]
    state.inspection_snapshot.latest_samples[0] = replace(prediction, frame_ref=None)
    with pytest.raises(RuntimeError, match="photograph"):
        runtime.evidence(candidate)


def test_runtime_evidence_serializes_through_real_scenario_result():
    import json
    from application_test_lab.contracts import ScenarioResult
    runtime, candidate = receipt(predictions=[{
        "class_id": "class:daisy", "metadata": {"scores": [0.2, 0.3]}}])
    evidence = runtime.evidence(candidate)
    result = ScenarioResult(scenario_id="demo.applied-learning", status="passed",
        started_at="start", completed_at="end", duration_ms=1, summary="Learning",
        evidence={"learning_runtime": evidence})
    document = json.loads(json.dumps(result.to_document()))
    assert document["evidence"]["learning_runtime"]["predictions"] == [
        {"class_id": "class:daisy", "metadata": {"scores": [0.2, 0.3]}}]


def test_exact_candidate_inference_retains_actual_prediction():
    runtime, candidate = receipt()
    evidence = runtime.evidence(candidate)
    assert evidence["run_id"] == candidate.run_id
    assert evidence["predictions"] == [{"class_id": "class:flowers-daisy", "score": 0.2}]
    assert evidence["terminal_receipt"] is True


@pytest.mark.parametrize("kwargs", [
    {"terminal": False}, {"frames": 0}, {"frames": 2}, {"predictions": []},
    {"metadata": {"model_kind": "promoted", "model_id": "run:one", "model_manifest_digest": "manifest:one"}},
    {"metadata": {"model_kind": "candidate", "model_id": "run:other", "model_manifest_digest": "manifest:one"}},
    {"metadata": {"model_kind": "candidate", "model_id": "run:one", "model_manifest_digest": "manifest:other"}},
])
def test_incomplete_or_foreign_candidate_inference_is_rejected(kwargs):
    runtime, candidate = receipt(**kwargs)
    with pytest.raises(RuntimeError, match="identity or terminal"):
        runtime.evidence(candidate)


def test_learning_scene_has_recorded_explanation_and_current_execution():
    assert [scene.surface.rsplit(".", 1)[1] for scene in SCENES] == [
        "flowers", "label", "agent", "recipe", "preview", "candidate", "runtime"]
    assert all(scene.narration and scene.speech_text for scene in SCENES)
    assert "записанный" in SCENES[2].speech_text
    assert "настоящего запуска" in SCENES[4].narration


def test_missing_learning_environment_preserves_cause_without_downstream_gestures():
    from application_test_lab.applied_learning_demo.navigation import AppliedLearningNavigation
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    navigation = object.__new__(AppliedLearningNavigation)
    navigation.scene_failure = None
    original = PrerequisiteUnavailable("ML environment: missing lap")
    navigation.recover_scene(original)
    navigation.recover_scene(RuntimeError("secondary failure"))
    for scene in ("preview", "candidate", "runtime"):
        with pytest.raises(PrerequisiteUnavailable) as caught:
            list(navigation.present("applied-learning." + scene))
        assert caught.value is original


def test_classification_package_scope_keeps_torchvision_and_excludes_tracking():
    from application_test_lab.applied_learning_demo.navigation import select_classification_packages
    from runtime.dependencies.manifest import default_runtime_dependency_manifest
    selected = {}
    def change(component, package, enabled):
        assert component == "ml.runtime"
        selected[package] = enabled
    service = SimpleNamespace(manifest=default_runtime_dependency_manifest(),
                              set_component_package_enabled=change)
    select_classification_packages(service)
    assert {key for key,value in selected.items() if value} == {"torch","torchvision"}
    assert not selected["lap"] and not selected["ultralytics"]


def test_classification_package_scope_rejects_incomplete_manifest_before_mutation():
    from application_test_lab.applied_learning_demo.navigation import select_classification_packages
    service = SimpleNamespace(
        manifest=SimpleNamespace(component=lambda _identity:SimpleNamespace(
            packages=(SimpleNamespace(id="torch"),))),
        set_component_package_enabled=lambda *_args:pytest.fail("Incomplete manifest was changed"))
    with pytest.raises(RuntimeError,match="classification framework"):
        select_classification_packages(service)


def test_learning_releases_sample_before_shared_canvas_restore():
    from application_test_lab.applied_learning_demo.navigation import AppliedLearningNavigation
    navigation = object.__new__(AppliedLearningNavigation)
    calls = []
    navigation.prepared = True
    navigation.busy = lambda: False
    navigation.co = SimpleNamespace(deactivate=lambda: calls.append("sample released"))
    navigation.release_canvas()
    calls.append("shared scene restored")
    assert calls == ["sample released", "shared scene restored"]


def test_learning_does_not_release_busy_or_unowned_canvas():
    from application_test_lab.applied_learning_demo.navigation import AppliedLearningNavigation
    navigation = object.__new__(AppliedLearningNavigation)
    calls = []
    navigation.co = SimpleNamespace(deactivate=lambda: calls.append("released"))
    navigation.prepared = False
    navigation.busy = lambda: True
    navigation.release_canvas()
    navigation.prepared = True
    with pytest.raises(RuntimeError, match="workers are active"):
        navigation.release_canvas()
    assert calls == []


def test_background_probe_checkpoint_reads_only_cancellation():
    from concurrent.futures import ThreadPoolExecutor
    from application_test_lab.applied_learning_demo.navigation import AppliedLearningNavigation
    navigation = object.__new__(AppliedLearningNavigation)
    navigation.stop_requested = False
    navigation.ex = SimpleNamespace(cancel_requested=False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(navigation.probe_checkpoint).result() is None
        navigation.stop_requested = True
        with pytest.raises(RuntimeError,match="cancelled"):
            pool.submit(navigation.probe_checkpoint).result()


def test_sample_canvas_oracle_rejects_previous_sample_and_foreign_pixels():
    from PySide6.QtGui import QImage
    from application_test_lab.applied_learning_demo.navigation import sample_canvas_matches
    from application_test_lab.guided_tour.recording import image_digest
    image = QImage(str(load_photo("coins").path))
    expected = image_digest(image)
    sample = SimpleNamespace(sample_id="selected:daisy", artifact_ref="artifacts/daisy.png")
    source = SimpleNamespace(source_ref=sample.artifact_ref, image=image)
    adapter = SimpleNamespace(current_sample_id="old:tulip",
        _canvas_controller=SimpleNamespace(image_source=source))
    co = SimpleNamespace(canvas_adapter=adapter)
    assert sample_canvas_matches(co, sample, expected) is False
    adapter.current_sample_id = sample.sample_id
    assert sample_canvas_matches(co, sample, expected) is True
    source.source_ref = "artifacts/tulip.png"
    assert sample_canvas_matches(co, sample, expected) is False
    source.source_ref = sample.artifact_ref
    source.image = QImage(str(load_photo("color").path))
    assert sample_canvas_matches(co, sample, expected) is False
