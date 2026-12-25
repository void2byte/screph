from __future__ import annotations

import time
import sys
from pathlib import Path

import pytest

from project_core import ArtifactStore
from runtime.inspection import FrameReference
from runtime.sources import (
    CoordinateSpace,
    SourceFrame,
    SourceKind,
    SourceSpec,
)
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
    WorkbenchTargetUnavailableError,
)
from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT
from training_experiments.candidate_runtime import CANDIDATE_FORMAT
from runtime.ml.model_target import (
    MODEL_BASE_FRAME_CHANNEL,
    MODEL_CLASSIFICATION_CHANNEL,
    MODEL_DETECTIONS_CHANNEL,
    MODEL_MASKS_CHANNEL,
    MODEL_RUNTIME_TARGET_ID,
    MODEL_TELEMETRY_CHANNEL,
    ImageModelRuntimeTargetProvider,
    build_image_model_runtime_ref,
    image_model_runtime_configuration,
    persistent_inference_session_factory,
)
from runtime.ml.streaming_inference import ImageModelRuntimeConfig, ModelFramePrediction


class _FiniteSourceSession:
    def __init__(self, spec, session_id, frame_count):
        self.spec = spec
        self._session_id = session_id
        self._remaining = frame_count
        self._sequence = 0
        self.closed = False
        self.cleanup_complete = False
        self.stop_requested = False

    def request_stop(self, reason):
        del reason
        self.stop_requested = True

    def read_next(self, timeout=None):
        del timeout
        if self.closed or self.stop_requested or self._remaining <= 0:
            return None
        sequence = self._sequence
        self._sequence += 1
        self._remaining -= 1
        return SourceFrame(
            frame_ref=FrameReference(
                session_id=self._session_id,
                source_id=self.spec.source_id,
                frame_id=f"{self.spec.source_id}:{sequence}",
                sequence=sequence,
                coordinate_space_revision=self.spec.coordinate_space.revision,
                captured_at_ns=100 + sequence,
                media_timestamp_ns=sequence * 40_000_000,
            ),
            width=self.spec.coordinate_space.width,
            height=self.spec.coordinate_space.height,
            stride=self.spec.coordinate_space.width * 4,
            pixel_format="bgra8",
            pixels=bytes(
                [10 + sequence, 20, 30, 255]
                * self.spec.coordinate_space.width
                * self.spec.coordinate_space.height
            ),
            metadata={},
        )

    def close(self, reason):
        del reason
        self.closed = True
        self.cleanup_complete = True


class _FiniteSourceProvider:
    provider_id = "test.exact-sources"

    def __init__(self, frame_count):
        self._frame_count = frame_count
        self.sessions = []

    def supported_kinds(self):
        return (
            SourceKind.CURRENT_IMAGE,
            SourceKind.VIDEO,
            SourceKind.REGION,
        )

    def open_source(self, spec, *, session_id):
        session = _FiniteSourceSession(spec, session_id, self._frame_count)
        self.sessions.append(session)
        return session


class _FakeModelSession:
    def __init__(self, config, *, task_ref, model_id, frame_capacity):
        self.config = config
        self.task_ref = task_ref
        self.model_id = model_id
        self.device = config.device
        self.frame_capacity = frame_capacity
        self.frames = []
        self.closed = False
        self.terminal_receipt = False
        self.cleanup_complete = False
        self.error_code = None
        self.cleanup_error_code = None
        self.stop_requested = False
        self.opened = False

    def open(self):
        self.opened = True

    def request_stop(self, reason):
        del reason
        self.stop_requested = True

    def infer(self, frame):
        self.frames.append(frame.frame_ref)
        if self.task_ref == "classification.single_label.v1":
            predictions = (
                {
                    "rank": 1,
                    "class_id": "screen",
                    "class_name": "Screen",
                    "confidence": 0.95,
                    "visible": True,
                },
            )
        else:
            prediction = {
                "class_id": "button",
                "class_name": "Button",
                "confidence": 0.91,
                "bbox": {"x": 1.0, "y": 1.0, "w": 2.0, "h": 2.0},
            }
            if self.task_ref == "segmentation.instance_masks.v1":
                prediction["mask"] = {
                    "format": "screph.binary-instance-mask.v1",
                    "encoding": "zlib+base64",
                    "origin_x": 1,
                    "origin_y": 1,
                    "data": "eJxjYGBgYAJiZiBmAWIAAGAABQ==",
                }
            predictions = (prediction,)
        return ModelFramePrediction(
            frame_ref=frame.frame_ref,
            model_id=self.model_id,
            model_manifest_digest=self.config.model_manifest_digest,
            task_ref=self.task_ref,
            device=self.device,
            latency_ms=2.5,
            predictions=predictions,
            metadata={"preview_only": True},
        )

    def close(self, reason):
        del reason
        self.closed = True
        self.cleanup_complete = True
        self.terminal_receipt = not self.stop_requested


def _source(kind=SourceKind.VIDEO):
    return SourceSpec(
        source_id=f"source-{kind.value}",
        kind=kind,
        source_ref=f"exact:{kind.value}",
        source_revision=f"revision:{kind.value}:1",
        coordinate_space=CoordinateSpace(
            coordinate_space_id=f"{kind.value}.pixels",
            revision=f"{kind.value}.space.v1",
            width=4,
            height=4,
        ),
        color_space="BGRA",
    )


def _model_configuration(tmp_path, task_ref):
    artifacts = ArtifactStore(tmp_path.resolve())
    record = artifacts.write_json(
        "models/promoted/exact/manifest.json",
        {
            "format": PROMOTED_MODEL_FORMAT,
            "model_id": "model:exact",
            "task_ref": task_ref,
        },
        producer="test.promoted_model_runtime",
    )
    return {
        "artifact_root": str(tmp_path.resolve()),
        "model_manifest_ref": record.artifact_ref,
        "model_manifest_digest": record.content_sha256,
        "device": "cpu",
        "confidence_threshold": 0.5,
    }


def _bound_model(tmp_path, task_ref):
    configuration = _model_configuration(tmp_path, task_ref)
    runtime_ref = build_image_model_runtime_ref(
        artifact_root=configuration["artifact_root"],
        model_manifest_ref=configuration["model_manifest_ref"],
        model_manifest_digest=configuration["model_manifest_digest"],
        model_id="model:exact",
        task_ref=task_ref,
        project_id="project:model-runtime",
        project_revision="generation:8",
    )
    return runtime_ref, image_model_runtime_configuration(
        runtime_ref,
        device="cpu",
        confidence_threshold=0.5,
    )


def test_training_candidate_is_a_first_class_project_bound_runtime_subject(tmp_path):
    task_ref = "classification.single_label.v1"
    artifacts = ArtifactStore(tmp_path.resolve())
    candidate = artifacts.write_json(
        "training/runs/run-exact/candidate.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": "run:exact",
            "task_ref": task_ref,
        },
        producer="test.image_model_runtime",
    )

    runtime_ref = build_image_model_runtime_ref(
        artifact_root=tmp_path,
        model_manifest_ref=candidate.artifact_ref,
        model_manifest_digest=candidate.content_sha256,
        model_id="run:exact",
        task_ref=task_ref,
        project_id="project:model-runtime",
        project_revision="generation:9",
    )
    configuration = image_model_runtime_configuration(
        runtime_ref,
        device="cpu",
        confidence_threshold=0.4,
    )
    provider = ImageModelRuntimeTargetProvider(
        runtime_ref=runtime_ref,
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    descriptor = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id=runtime_ref.project_id,
            project_revision=runtime_ref.project_revision,
            source=_source(SourceKind.CURRENT_IMAGE),
            target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
        )
    )[0]

    assert runtime_ref.model_kind == "candidate"
    assert descriptor.ready is True
    assert descriptor.metadata["model_kind"] == "candidate"
    assert descriptor.metadata["model_id"] == "run:exact"


def test_persistent_model_worker_uses_the_explicit_ml_runtime(
    tmp_path,
    monkeypatch,
):
    from runtime.ml.streaming_inference import session as session_module

    captured = {}

    class FakePersistentSession:
        def __init__(self, config, *, frame_capacity, python_executable):
            captured.update(
                config=config,
                frame_capacity=frame_capacity,
                python_executable=python_executable,
            )

    monkeypatch.setattr(
        session_module,
        "PersistentStreamingInferenceSession",
        FakePersistentSession,
    )
    configuration = _model_configuration(
        tmp_path,
        "classification.single_label.v1",
    )
    config = ImageModelRuntimeConfig(**configuration)
    factory = persistent_inference_session_factory(sys.executable)

    created = factory(config, frame_capacity=4096)

    assert isinstance(created, FakePersistentSession)
    assert captured["config"] is config
    assert captured["frame_capacity"] == 4096
    assert captured["python_executable"] == Path(sys.executable).resolve()


def _run_target(tmp_path, *, task_ref, source_kind, frame_count=2):
    configuration = _model_configuration(tmp_path, task_ref)
    source_provider = _FiniteSourceProvider(frame_count)
    model_sessions = []

    def model_factory(config, *, frame_capacity):
        session = _FakeModelSession(
            config,
            task_ref=task_ref,
            model_id="model:exact",
            frame_capacity=frame_capacity,
        )
        model_sessions.append(session)
        return session

    provider = ImageModelRuntimeTargetProvider(
        source_provider=source_provider,
        inference_session_factory=model_factory,
    )
    source = _source(source_kind)
    context = RuntimeCatalogContext(
        program_mode="general",
        source=source,
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), context)
    assert controller.state.selected_target_id == MODEL_RUNTIME_TARGET_ID
    controller.open_selected(configuration=configuration)
    controller.submit_action("start")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        state = controller.refresh_state()
        if state.control_snapshot.state["state"] in {"finished", "error"}:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("model Preview did not finish")
    return controller, state, source_provider, model_sessions


@pytest.mark.parametrize(
    ("task_ref", "channel_id"),
    [
        ("classification.single_label.v1", MODEL_CLASSIFICATION_CHANNEL),
        ("detection.axis_aligned_boxes.v1", MODEL_DETECTIONS_CHANNEL),
        ("segmentation.instance_masks.v1", MODEL_MASKS_CHANNEL),
    ],
)
def test_promoted_model_video_preview_loads_once_and_aligns_predictions(
    tmp_path,
    task_ref,
    channel_id,
):
    controller, state, source_provider, model_sessions = _run_target(
        tmp_path,
        task_ref=task_ref,
        source_kind=SourceKind.VIDEO,
    )

    assert state.control_snapshot.state["state"] == "finished"
    assert state.control_snapshot.state["preview_only"] is True
    assert state.control_snapshot.state["frames_processed"] == 2
    assert state.control_snapshot.state["terminal_receipt"] is True
    assert len(model_sessions) == 1
    assert len(model_sessions[0].frames) == 2
    assert model_sessions[0].frame_capacity == 4 * 4 * 4
    samples = {
        sample.channel_id: sample
        for sample in state.inspection_snapshot.latest_samples
    }
    assert set(samples) == {
        MODEL_BASE_FRAME_CHANNEL,
        channel_id,
        MODEL_TELEMETRY_CHANNEL,
    }
    assert samples[channel_id].frame_ref == samples[MODEL_BASE_FRAME_CHANNEL].frame_ref
    assert samples[channel_id].inline_payload["preview_only"] is True
    assert samples[MODEL_TELEMETRY_CHANNEL].inline_payload["queue_depth"] == 0
    controller.close()
    assert source_provider.sessions[0].closed is True
    assert model_sessions[0].closed is True


def test_promoted_model_live_region_uses_same_exact_frame_contract(tmp_path):
    controller, state, _source_provider, model_sessions = _run_target(
        tmp_path,
        task_ref="detection.axis_aligned_boxes.v1",
        source_kind=SourceKind.REGION,
        frame_count=1,
    )

    assert state.control_snapshot.state["frames_processed"] == 1
    samples = {
        sample.channel_id: sample
        for sample in state.inspection_snapshot.latest_samples
    }
    assert samples[MODEL_DETECTIONS_CHANNEL].frame_ref.source_id == "source-region"
    assert model_sessions[0].frames[0] == samples[MODEL_DETECTIONS_CHANNEL].frame_ref
    controller.close()


def test_promoted_model_digest_mismatch_blocks_catalog_readiness(tmp_path):
    configuration = _model_configuration(
        tmp_path,
        "classification.single_label.v1",
    )
    configuration["model_manifest_digest"] = "sha256:" + "0" * 64
    provider = ImageModelRuntimeTargetProvider(
        source_provider=_FiniteSourceProvider(1),
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    context = RuntimeCatalogContext(
        program_mode="general",
        source=_source(),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    descriptor = provider.descriptors(context)[0]

    assert descriptor.available is True
    assert descriptor.ready is False
    assert "digest changed" in descriptor.blocking_reason
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), context)
    with pytest.raises(WorkbenchTargetUnavailableError, match="digest changed"):
        controller.open_selected(configuration=configuration)


def test_project_bound_promoted_model_rejects_context_or_identity_drift(
    tmp_path,
):
    runtime_ref, configuration = _bound_model(
        tmp_path,
        "classification.single_label.v1",
    )
    provider = ImageModelRuntimeTargetProvider(
        runtime_ref=runtime_ref,
        source_provider=_FiniteSourceProvider(1),
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    exact_context = RuntimeCatalogContext(
        program_mode="general",
        project_id=runtime_ref.project_id,
        project_revision=runtime_ref.project_revision,
        source=_source(),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    assert provider.descriptors(exact_context)[0].ready

    stale_project = RuntimeCatalogContext(
        program_mode="general",
        project_id=runtime_ref.project_id,
        project_revision="generation:9",
        source=_source(),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    stale_descriptor = provider.descriptors(stale_project)[0]
    assert not stale_descriptor.ready
    assert "project binding" in stale_descriptor.blocking_reason


    changed_identity = dict(configuration)
    changed_identity["model_manifest_ref"] = (
        "models/promoted/another/manifest.json"
    )
    drifted_context = exact_context.with_target_configuration(
        MODEL_RUNTIME_TARGET_ID,
        changed_identity,
    )
    drifted_descriptor = provider.descriptors(drifted_context)[0]
    assert not drifted_descriptor.ready
    assert "selected exact model" in drifted_descriptor.blocking_reason

    with pytest.raises(ValueError, match="exact runtime device"):
        image_model_runtime_configuration(
            runtime_ref,
            device="auto",
            confidence_threshold=0.5,
        )


def test_model_configuration_form_supports_directory_number_and_exact_device(
    tmp_path,
    qt_application,
):
    from runtime.workbench.ui.configuration_form import RuntimeConfigurationForm

    configuration = _model_configuration(
        tmp_path,
        "classification.single_label.v1",
    )
    provider = ImageModelRuntimeTargetProvider(
        source_provider=_FiniteSourceProvider(1),
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    context = RuntimeCatalogContext(
        program_mode="general",
        source=_source(),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    descriptor = provider.descriptors(context)[0]
    form = RuntimeConfigurationForm()

    form.set_descriptor(descriptor, configuration)

    assert form.values() == configuration
    form.deleteLater()
    qt_application.processEvents()


def test_project_bound_model_form_locks_identity_but_keeps_preview_options(
    tmp_path,
    qt_application,
):
    from runtime.workbench.ui.configuration_form import RuntimeConfigurationForm

    runtime_ref, configuration = _bound_model(
        tmp_path,
        "classification.single_label.v1",
    )
    provider = ImageModelRuntimeTargetProvider(
        runtime_ref=runtime_ref,
        source_provider=_FiniteSourceProvider(1),
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    descriptor = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id=runtime_ref.project_id,
            project_revision=runtime_ref.project_revision,
            source=_source(),
            target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
        )
    )[0]
    form = RuntimeConfigurationForm()
    form.set_descriptor(descriptor, configuration)

    assert not form._editors["artifact_root"].isEnabled()
    assert not form._editors["model_manifest_ref"].isEnabled()
    assert not form._editors["model_manifest_digest"].isEnabled()
    assert form._editors["device"].isEnabled()
    assert form._editors["confidence_threshold"].isEnabled()
    assert form.values() == configuration
    form.deleteLater()
    qt_application.processEvents()


def test_detection_prediction_is_visible_on_the_exact_workbench_frame(
    tmp_path,
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    task_ref = "detection.axis_aligned_boxes.v1"
    configuration = _model_configuration(tmp_path, task_ref)
    source_provider = _FiniteSourceProvider(1)

    def model_factory(config, *, frame_capacity):
        return _FakeModelSession(
            config,
            task_ref=task_ref,
            model_id="model:exact",
            frame_capacity=frame_capacity,
        )

    provider = ImageModelRuntimeTargetProvider(
        source_provider=source_provider,
        inference_session_factory=model_factory,
    )
    context = RuntimeCatalogContext(
        program_mode="general",
        source=_source(SourceKind.VIDEO),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), context)
    window = RunInspectionWindow(controller)
    qtbot.addWidget(window)
    window.attach_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)
    window.start_button.click()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        qt_application.processEvents()
        state = controller.refresh_state()
        if state.control_snapshot.state["state"] == "finished":
            break
        time.sleep(0.01)
    else:
        raise AssertionError("model overlay Preview did not finish")
    qt_application.processEvents()

    rendered = window.viewport_title._image
    assert not rendered.isNull()
    assert rendered.pixelColor(1, 1).getRgb() != (30, 20, 10, 255)
    assert "overlays" in window.viewport_title.toolTip()
    window.close()
    qtbot.waitUntil(lambda: window.controller.state.lifecycle is WorkbenchLifecycle.CLOSED)


def test_learning_launcher_opens_selected_model_before_source_resolution(
    tmp_path,
    qt_application,
    qtbot,
):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMainWindow

    from learning_workspace.model_runtime_launcher import (
        open_image_model_run_inspection,
    )

    runtime_ref, configuration = _bound_model(
        tmp_path,
        "classification.single_label.v1",
    )
    main_window = QMainWindow()
    main_window.program_mode_transition_service = SimpleNamespace(
        last_result=SimpleNamespace(effective_mode="general")
    )
    source = _source(SourceKind.WINDOW)
    source_provider = _FiniteSourceProvider(1)
    source_provider.supported_kinds = lambda: (SourceKind.WINDOW,)
    main_window.screen_capture_widget = SimpleNamespace(
        source_provider=lambda: source_provider,
        source_snapshot=lambda: source,
    )
    window = open_image_model_run_inspection(
        runtime_ref=runtime_ref,
        configuration=configuration,
        python_executable=sys.executable,
        main_window=main_window,
        parent=main_window,
    )

    assert window is not None
    state = window.controller.state
    assert state.selected_target_id == MODEL_RUNTIME_TARGET_ID
    descriptor = next(
        item
        for item in state.targets
        if item.target_id == MODEL_RUNTIME_TARGET_ID
    )
    assert not descriptor.ready
    assert "SourceSpec" in descriptor.blocking_reason
    assert dict(
        state.context.configuration_for(MODEL_RUNTIME_TARGET_ID)
    ) == configuration
    assert window.source_selector.file_button.isEnabled()
    assert window.source_selector.current_button.isEnabled()
    assert not window.configuration_form._editors[
        "model_manifest_ref"
    ].isEnabled()
    # Learning must bind the exact Capture port too; an unbound default rejects WINDOW.
    window.source_selector.current_button.click()
    bound_state = window.controller.state
    descriptor = next(item for item in bound_state.targets if item.target_id == MODEL_RUNTIME_TARGET_ID)
    assert bound_state.context.source is source
    assert descriptor.ready, descriptor.blocking_reason
    assert descriptor.source_kinds == (SourceKind.WINDOW,)
    assert not source_provider.sessions
    window.close()
    qtbot.waitUntil(lambda: window.controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    main_window.deleteLater()
    qt_application.processEvents()


@pytest.mark.parametrize("mode,task_ref,ready,reason", [
    ("industrial", "classification.single_label.v1", True, ""),
    ("uav", "detection.axis_aligned_boxes.v1", True, ""),
    ("uav", "classification.single_label.v1", False, "mission_classification_contract_missing"),
    ("ground_robotics", "classification.single_label.v1", False, "unavailable"),
    ("unknown", "classification.single_label.v1", False, "unavailable"),
])
def test_model_preview_uses_shared_task_policy(tmp_path, mode, task_ref, ready, reason):
    runtime_ref, configuration = _bound_model(tmp_path, task_ref)
    provider = ImageModelRuntimeTargetProvider(
        runtime_ref=runtime_ref, source_provider=_FiniteSourceProvider(1),
        inference_session_factory=lambda *_args, **_kwargs: None,
    )
    context = RuntimeCatalogContext(
        program_mode=mode, project_id=runtime_ref.project_id,
        project_revision=runtime_ref.project_revision, source=_source(),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    descriptor = provider.descriptors(context)[0]
    assert descriptor.ready is ready
    if reason:
        assert reason in descriptor.blocking_reason
