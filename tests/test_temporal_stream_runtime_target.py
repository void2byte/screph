from __future__ import annotations

import subprocess
import sys
import threading
import time
from types import SimpleNamespace

from runtime.inspection import ArtifactPayloadRef, FrameReference
from runtime.sources import (
    CoordinateSpace,
    SourceFrame,
    SourceGap,
    SourceKind,
    SourceSpec,
)
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
)
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal.contracts import (
    TemporalExecutionCapability,
    TemporalObservation,
    TemporalProjectBinding,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.temporal.runtime_target import (
    MAX_TEMPORAL_INLINE_BYTES,
    TEMPORAL_STREAM_BASE_FRAME_CHANNEL,
    TEMPORAL_STREAM_EVIDENCE_CHANNEL,
    TEMPORAL_STREAM_ISSUES_CHANNEL,
    TEMPORAL_STREAM_TARGET_ID,
    TEMPORAL_STREAM_TELEMETRY_CHANNEL,
    TemporalStreamRuntimeTargetProvider,
)
from screen_selector.cv.temporal.service import TemporalRunService


_OUTPUT_KIND = "test.regions"


class _Capability:
    ready = True
    supported_scopes = ("live",)
    required_seed_kinds = ()
    supported_gap_policies = ("reset", "explicit_gap", "fail")

    def validate_request(self, *, params, gap_policy, direction, scope):
        assert params == {}
        if gap_policy not in self.supported_gap_policies:
            raise ValueError("unsupported gap policy")
        if direction != "forward" or scope != "live":
            raise ValueError("unsupported execution shape")

    def to_dict(self):
        return {
            "method_id": "test_regions",
            "execution_capability": "stateless_frame",
            "supported_gap_policies": list(self.supported_gap_policies),
            "supported_directions": ["forward"],
            "supported_scopes": ["live"],
            "ready": True,
        }


_SCHEMA = TemporalOutputSchema(
    output_kind=_OUTPUT_KIND,
    schema_version="tests.temporal-regions.v1",
    alignment=TemporalOutputAlignment.FRAME,
    presentation_kinds=(TemporalPresentationKind.CANVAS,),
    preferred_presentation=TemporalPresentationKind.CANVAS,
    coordinate_space="source_image_px",
    clock_domain="source_frame",
    fields=(
        TemporalOutputField(
            "value",
            "Value",
            TemporalValueKind.FLOAT,
        ),
    ),
)


class _Processor:
    processor_id = "tests.temporal.processor"
    temporal_capability = TemporalExecutionCapability.STATELESS_FRAME

    def __init__(self):
        self.closed_reason = ""
        self.execution_provenance = {
            "implementation_id": "tests.temporal.processor.v1",
            "output_schemas": [_SCHEMA.to_dict()],
        }

    def open(self, context):
        self.context = context

    def process(self, packet):
        value = float(packet.image[0, 0, 0])
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            _OUTPUT_KIND,
            {
                "value": value,
                "bbox": [1.0, 1.0, 2.0, 2.0],
                "regions": [{"bbox": [1.0, 1.0, 2.0, 2.0]}],
            },
        )

    def flush(self):
        return ()

    def reset(self, reason):
        self.reset_reason = reason

    def close(self, reason):
        self.closed_reason = reason


class _HugeFailureProcessor(_Processor):
    def process(self, packet):
        del packet
        raise RuntimeError("oversized-owner-issue:" + "x" * MAX_TEMPORAL_INLINE_BYTES)


class _HugeObservationProcessor(_Processor):
    def process(self, packet):
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            _OUTPUT_KIND,
            {"blob": "x" * MAX_TEMPORAL_INLINE_BYTES},
        )


class _Registry:
    def __init__(self, processor_type=_Processor):
        self.created = []
        self._processor_type = processor_type
        self._descriptor = SimpleNamespace(
            provider_id=_Processor.processor_id,
            display_name="Test temporal processor",
            capability=_Capability(),
            output_schemas=(_SCHEMA,),
        )

    def descriptors(self):
        return (self._descriptor,)

    def create(self, processor_id):
        assert processor_id == _Processor.processor_id
        processor = self._processor_type()
        self.created.append(processor)
        return processor


def _source_spec(kind=SourceKind.VIDEO):
    return SourceSpec(
        source_id=f"temporal-{kind.value}",
        kind=kind,
        source_ref=f"exact:{kind.value}",
        source_revision=f"revision:{kind.value}:1",
        coordinate_space=CoordinateSpace(
            coordinate_space_id=f"{kind.value}.pixels",
            revision=f"{kind.value}.space.v1",
            width=4,
            height=3,
        ),
        color_space="BGRA",
        details=(
            {"timestamp_quality": "derived_cfr"}
            if kind is SourceKind.VIDEO
            else {}
        ),
    )


class _FiniteSession:
    def __init__(self, spec, session_id, frame_count):
        self.spec = spec
        self.session_id = session_id
        self.frame_count = frame_count
        self.sequence = 0
        self.closed = False
        self.stop_requested = False

    @property
    def cleanup_complete(self):
        return self.closed

    def request_stop(self, reason):
        self.stop_requested = True

    def read_next(self, timeout=None):
        del timeout
        if self.closed or self.stop_requested or self.sequence >= self.frame_count:
            return None
        sequence = self.sequence
        self.sequence += 1
        return _frame(self.spec, self.session_id, sequence)

    def close(self, reason):
        self.request_stop(reason)
        self.closed = True
        self.close_reason = reason


class _BlockingSession(_FiniteSession):
    def __init__(self, spec, session_id):
        super().__init__(spec, session_id, 0)
        self.entered = threading.Event()
        self.released = threading.Event()

    def read_next(self, timeout=None):
        del timeout
        self.entered.set()
        self.released.wait(5.0)
        return None

    def close(self, reason):
        super().close(reason)
        self.released.set()

    def request_stop(self, reason):
        super().request_stop(reason)
        self.released.set()


class _GapSession(_FiniteSession):
    def __init__(self, spec, session_id):
        super().__init__(spec, session_id, 3)

    def read_next(self, timeout=None):
        del timeout
        if self.closed or self.sequence >= self.frame_count:
            return None
        sequence = self.sequence
        self.sequence += 1
        if sequence == 1:
            return SourceGap(
                session_id=self.session_id,
                source_id=self.spec.source_id,
                sequence=sequence,
                reason="capture_drop",
                detail="one exact test gap",
            )
        return _frame(self.spec, self.session_id, sequence)


class _SourceProvider:
    provider_id = "tests.temporal.sources"

    def __init__(self, *, frame_count=2, blocking=False):
        self.frame_count = frame_count
        self.blocking = blocking
        self.sessions = []

    def supported_kinds(self):
        return (
            SourceKind.VIDEO,
            SourceKind.MONITOR,
            SourceKind.REGION,
            SourceKind.WINDOW,
        )

    def open_source(self, spec, *, session_id):
        session = (
            _BlockingSession(spec, session_id)
            if self.blocking
            else _FiniteSession(spec, session_id, self.frame_count)
        )
        self.sessions.append(session)
        return session


class _GapSourceProvider(_SourceProvider):
    def open_source(self, spec, *, session_id):
        session = _GapSession(spec, session_id)
        self.sessions.append(session)
        return session


def _frame(spec, session_id, sequence):
    return SourceFrame(
        frame_ref=FrameReference(
            session_id=session_id,
            source_id=spec.source_id,
            frame_id=f"{spec.source_id}:{sequence}",
            sequence=sequence,
            coordinate_space_revision=spec.coordinate_space.revision,
            captured_at_ns=100 + sequence,
            media_timestamp_ns=sequence * 40_000_000,
        ),
        width=4,
        height=3,
        stride=16,
        pixel_format="bgra8",
        pixels=bytes([10 + sequence, 20, 30, 255] * 12),
        metadata={},
    )


def _configuration(*, processing_scale=1.0):
    return {
        "processor_id": _Processor.processor_id,
        "gap_policy": "reset",
        "processing_scale": processing_scale,
        "parameter_revision": 7,
    }


def _controller(
    tmp_path,
    *,
    source_provider,
    source_kind=SourceKind.VIDEO,
    registry=None,
    configuration=None,
    run_service=None,
):
    registry = registry if registry is not None else _Registry()
    source = _source_spec(source_kind)
    provider = TemporalStreamRuntimeTargetProvider(
        source_provider=source_provider,
        processor_registry=registry,
        run_service=(
            run_service if run_service is not None
            else TemporalRunService(TemporalRunStoreService(tmp_path))
        ),
        project_binding=TemporalProjectBinding("project:test", 4),
    )
    resolved_configuration = configuration or _configuration()
    context = RuntimeCatalogContext(
        program_mode="general",
        project_id="project:test",
        project_revision="revision:4",
        source=source,
        target_configurations={
            TEMPORAL_STREAM_TARGET_ID: resolved_configuration
        },
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        context,
    )
    controller.open_selected(configuration=resolved_configuration)
    return controller, registry, source


def _wait_terminal(controller, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = controller.refresh_state()
        if state.control_snapshot.state["state"] in {
            "finished",
            "stopped",
            "error",
        }:
            return state
        time.sleep(0.01)
    raise AssertionError("Temporal Runtime target did not reach a terminal state")


def test_temporal_video_runtime_aligns_observation_and_publishes_owner_ref(tmp_path):
    source_provider = _SourceProvider(frame_count=2)
    controller, registry, source = _controller(
        tmp_path,
        source_provider=source_provider,
    )

    controller.submit_action("start")
    state = _wait_terminal(controller)

    control = state.control_snapshot.state
    assert control["state"] == "finished"
    assert control["outcome_status"] == "completed"
    assert control["frames_published"] == 2
    assert control["observations_published"] == 2
    assert control["terminal_receipt"] is True
    assert control["evidence_revision"].startswith("sha256:")
    assert len(registry.created) == 1
    assert registry.created[0].closed_reason == "completed"
    assert source_provider.sessions[0].closed is True

    snapshot = state.inspection_snapshot
    by_channel = {
        sample.channel_id: sample for sample in snapshot.latest_samples
    }
    base = by_channel[TEMPORAL_STREAM_BASE_FRAME_CHANNEL]
    output = next(
        sample
        for sample in snapshot.latest_samples
        if sample.inline_payload.get("output_kind") == _OUTPUT_KIND
    )
    assert output.frame_ref == base.frame_ref
    assert output.inline_payload["payload"]["bbox_coordinate_contract"] == {
        "space": "source_image_px",
        "units": "px",
        "origin": "top_left",
        "image_size_px": {"width": 4, "height": 3},
    }
    evidence = by_channel[TEMPORAL_STREAM_EVIDENCE_CHANNEL]
    assert isinstance(evidence.payload_ref, ArtifactPayloadRef)
    assert evidence.payload_ref.artifact_id == control["run_id"]
    assert evidence.payload_ref.artifact_revision == control["evidence_revision"]
    record = TemporalRunStoreService(tmp_path).query_service().get_run(
        control["run_id"]
    )
    assert record.status is StoredRunStatus.COMPLETED
    assert record.coverage.visited_count == 2
    assert record.coverage.succeeded_count == 2
    assert base.frame_ref.source_id == source.source_id

    controller.close()


def test_temporal_overlay_is_drawn_only_on_its_exact_runtime_frame(
    tmp_path,
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    source_provider = _SourceProvider(frame_count=1)
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=source_provider,
    )
    controller.submit_action("start")
    state = _wait_terminal(controller)
    assert state.control_snapshot.state["state"] == "finished"

    window = RunInspectionWindow(controller)
    qtbot.addWidget(window)
    qt_application.processEvents()

    rendered = window.viewport_title._image
    assert not rendered.isNull()
    assert rendered.pixelColor(1, 1).getRgb() != (30, 20, 10, 255)
    assert "overlays" in window.viewport_title.toolTip()
    output = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.inline_payload.get("output_kind") == _OUTPUT_KIND
    )
    window.compare_checkbox.setChecked(True)
    window._render_selected_channel(state, output.channel_id)
    qt_application.processEvents()

    assert window.compare_panel.isVisibleTo(window)
    assert not window.compare_viewport._image.isNull()
    assert window.viewport_title._image.pixelColor(1, 1).getRgb() != (
        30,
        20,
        10,
        255,
    )
    assert window.compare_viewport._image.pixelColor(1, 1).getRgb() == (
        30,
        20,
        10,
        255,
    )
    assert output.frame_ref.frame_id in window.compare_caption.text()
    assert output.frame_ref.frame_id in window.viewport_caption.text()
    assert _OUTPUT_KIND in window.viewport_caption.text()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)


def test_temporal_live_runtime_stop_cancels_reader_and_commits_cancelled_run(
    tmp_path,
):
    source_provider = _SourceProvider(blocking=True)
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=source_provider,
        source_kind=SourceKind.REGION,
    )
    controller.submit_action("start")
    deadline = time.monotonic() + 5.0
    while not source_provider.sessions:
        if time.monotonic() >= deadline:
            raise AssertionError("Temporal source session was not opened")
        time.sleep(0.01)
    session = source_provider.sessions[0]
    assert session.entered.wait(2.0)

    controller.submit_action("stop")
    state = _wait_terminal(controller)

    assert state.control_snapshot.state["state"] == "stopped"
    assert state.control_snapshot.state["outcome_status"] == "cancelled"
    assert state.control_snapshot.state["terminal_receipt"] is True
    assert session.closed is True
    evidence = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == TEMPORAL_STREAM_EVIDENCE_CHANNEL
    )
    record = TemporalRunStoreService(tmp_path).query_service().get_run(
        evidence.payload_ref.artifact_id
    )
    assert record.status is StoredRunStatus.CANCELLED
    controller.close()


def test_temporal_stream_projects_gap_telemetry_and_keeps_frame_alignment(
    tmp_path,
):
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=_GapSourceProvider(),
    )

    controller.submit_action("start")
    state = _wait_terminal(controller)

    control = state.control_snapshot.state
    assert control["state"] == "finished"
    assert control["source_gaps"] == 1
    assert control["frames_published"] == 2
    assert control["observations_published"] == 2
    assert control["issue_count"] == 1
    telemetry = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == TEMPORAL_STREAM_TELEMETRY_CHANNEL
    )
    assert telemetry.inline_payload["source_gaps"] == 1
    output = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.inline_payload.get("output_kind") == _OUTPUT_KIND
    )
    assert output.frame_ref.sequence == 2

    controller.close()


def test_temporal_stream_projects_scaled_output_in_source_coordinates(tmp_path):
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=_SourceProvider(frame_count=1),
        configuration=_configuration(processing_scale=0.5),
    )

    controller.submit_action("start")
    state = _wait_terminal(controller)

    output = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.inline_payload.get("output_kind") == _OUTPUT_KIND
    )
    payload = output.inline_payload["payload"]
    assert payload["bbox"] == (2.0, 2.0, 4.0, 4.0)
    assert payload["regions"][0]["bbox"] == (2.0, 2.0, 4.0, 4.0)
    assert payload["processing_scale"] == 0.5
    assert payload["bbox_coordinate_contract"]["space"] == "source_image_px"

    controller.close()


def test_temporal_stream_provider_requires_exact_source_and_configuration(tmp_path):
    registry = _Registry()
    provider = TemporalStreamRuntimeTargetProvider(
        source_provider=_SourceProvider(),
        processor_registry=registry,
        run_service=TemporalRunService(TemporalRunStoreService(tmp_path)),
        project_binding=TemporalProjectBinding("project:test", 1),
    )

    no_source = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            target_configurations={TEMPORAL_STREAM_TARGET_ID: _configuration()},
        )
    )[0]
    no_configuration = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            source=_source_spec(),
        )
    )[0]

    assert not no_source.ready
    assert "exact video or live" in no_source.blocking_reason
    assert not no_configuration.ready
    assert "exact Temporal processor" in no_configuration.blocking_reason


def test_temporal_workbench_commits_visible_schema_defaults(
    tmp_path,
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    source = _source_spec()
    provider = TemporalStreamRuntimeTargetProvider(
        source_provider=_SourceProvider(),
        processor_registry=_Registry(),
        run_service=TemporalRunService(TemporalRunStoreService(tmp_path)),
        project_binding=TemporalProjectBinding("project:test", 1),
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(program_mode="general", source=source),
    )
    assert not controller.state.targets[0].ready
    window = RunInspectionWindow(controller)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: controller.state.targets[0].ready)

    assert dict(
        controller.state.context.configuration_for(TEMPORAL_STREAM_TARGET_ID)
    ) == {
        "processor_id": _Processor.processor_id,
        "gap_policy": "reset",
        "processing_scale": 1.0,
        "parameter_revision": 0,
    }
    qtbot.waitUntil(window.attach_button.isEnabled)
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)


def test_temporal_stream_provider_reports_missing_live_processor_and_store_root(
    tmp_path,
):
    class _EmptyRegistry:
        def descriptors(self):
            return ()

        def create(self, processor_id):
            raise AssertionError(processor_id)

    no_processor = TemporalStreamRuntimeTargetProvider(
        source_provider=_SourceProvider(),
        processor_registry=_EmptyRegistry(),
        run_service=TemporalRunService(TemporalRunStoreService(tmp_path)),
        project_binding=TemporalProjectBinding("project:test", 1),
    ).descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            source=_source_spec(),
            target_configurations={TEMPORAL_STREAM_TARGET_ID: _configuration()},
        )
    )[0]
    invalid_store = TemporalStreamRuntimeTargetProvider(
        source_provider=_SourceProvider(),
        processor_registry=_Registry(),
        run_service=SimpleNamespace(execute=lambda **_kwargs: None, store_root="relative"),
        project_binding=TemporalProjectBinding("project:test", 1),
    ).descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            source=_source_spec(),
            target_configurations={TEMPORAL_STREAM_TARGET_ID: _configuration()},
        )
    )[0]

    assert not no_processor.ready
    assert "No ready seedless" in no_processor.blocking_reason
    assert not invalid_store.ready
    assert "must be absolute" in invalid_store.blocking_reason


def test_oversized_terminal_issue_is_truncated_without_hiding_owner_evidence(
    tmp_path,
):
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=_SourceProvider(frame_count=1),
        registry=_Registry(_HugeFailureProcessor),
    )

    controller.submit_action("start")
    state = _wait_terminal(controller)

    assert state.control_snapshot.state["state"] == "error"
    by_channel = {
        sample.channel_id: sample
        for sample in state.inspection_snapshot.latest_samples
    }
    issues = by_channel[TEMPORAL_STREAM_ISSUES_CHANNEL].inline_payload
    assert issues["issue_count"] == 1
    assert issues["published_issue_count"] == 0
    assert issues["truncated"] is True
    assert issues["issues"] == ()
    evidence = by_channel[TEMPORAL_STREAM_EVIDENCE_CHANNEL]
    assert isinstance(evidence.payload_ref, ArtifactPayloadRef)
    assert evidence.payload_ref.artifact_revision.startswith("sha256:")

    controller.close()


def test_oversized_observation_projection_does_not_fail_owner_run(tmp_path):
    controller, _registry, _source = _controller(
        tmp_path,
        source_provider=_SourceProvider(frame_count=1),
        registry=_Registry(_HugeObservationProcessor),
    )

    controller.submit_action("start")
    state = _wait_terminal(controller)

    control = state.control_snapshot.state
    assert control["state"] == "finished"
    assert control["outcome_status"] == "completed"
    assert control["observation_projections_truncated"] == 1
    output = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.inline_payload.get("output_kind") == _OUTPUT_KIND
    )
    assert output.inline_payload["payload"] == {}
    assert output.inline_payload["projection"]["truncated"] is True
    evidence = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == TEMPORAL_STREAM_EVIDENCE_CHANNEL
    )
    record = TemporalRunStoreService(tmp_path).query_service().get_run(
        evidence.payload_ref.artifact_id
    )
    assert record.status is StoredRunStatus.COMPLETED
    assert record.coverage.succeeded_count == 1

    controller.close()


def test_temporal_stream_target_import_stays_lightweight():
    code = """
import sys
from screen_selector.cv.temporal.runtime_target import TemporalStreamRuntimeTargetProvider

blocked = ("PySide6", "cv2", "numpy", "torch")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected Temporal stream imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout
