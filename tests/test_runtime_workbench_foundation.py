from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

import pytest

from runtime.control import (
    CORE_CONTRACT_VERSION,
    AckStatus,
    CapabilityEffect,
    ControlAck,
    ControlCapabilityDescriptor,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
)
from runtime.control.client import InProcessRuntimeControlClient
from runtime.inspection import (
    BoundedEphemeralPayloadRegistry,
    InProcessRuntimeInspectionHub,
    InspectionContractError,
    InspectionSequenceError,
    PayloadExpiredError,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
    FrameReference,
    RuntimePayloadDurability,
    RuntimeProblemProjection,
)
from runtime.scenarios import (
    RuntimeAssertionOutcome,
    RuntimeAssertionSpec,
    RuntimeAssertionStatus,
    RuntimeScenarioSpec,
    RuntimeSessionReport,
    RuntimeSessionStatus,
    RuntimeSubjectRef,
    ScenarioContractError,
)
from runtime.sources import (
    BackpressurePolicy,
    CoordinateSpace,
    SourceKind,
    SourceResolutionCancelled,
    SourceRect,
    SourceSpec,
    SourceTimingMode,
    SourceContractError,
)
from runtime.workbench import (
    DuplicateRuntimeProviderError,
    DuplicateRuntimeTargetError,
    OwnedRuntimeTargetHandle,
    RuntimeCapabilityRef,
    RuntimeCatalogContext,
    RuntimeRiskClass,
    RuntimeTargetCatalog,
    RunInspectionController,
    RunInspectionTargetDescriptor,
    UnknownRuntimeTargetError,
    WorkbenchLifecycle,
    WorkbenchTargetUnavailableError,
)


def _coordinate_space() -> CoordinateSpace:
    return CoordinateSpace(
        coordinate_space_id="source-pixels",
        revision="space-rev-1",
        width=64,
        height=48,
    )


def _source_spec() -> SourceSpec:
    return SourceSpec(
        source_id="source-1",
        kind=SourceKind.VIDEO,
        source_ref="artifact://video/source-1",
        source_revision="sha256:source",
        coordinate_space=_coordinate_space(),
        color_space="BGR",
        timing=SourceTimingMode.FIXED_FPS,
        fixed_fps=25.0,
        backpressure=BackpressurePolicy.REJECT,
        queue_capacity=4,
    )


def test_exact_source_and_scenario_values_cannot_change_after_creation():
    from dataclasses import replace

    details = {"physical_rect": {"left": 5}, "members": ["first", "second"]}
    source = replace(_source_spec(), details=details)
    expected = {"bounds": {"minimum": [1, 2]}}
    assertion = RuntimeAssertionSpec(
        assertion_id="count", owner_id="test", assertion_type="count", version="1", expected=expected
    )
    details["physical_rect"]["left"] = 500
    details["members"].clear()
    expected["bounds"]["minimum"].append(3)
    assert source.details["physical_rect"]["left"] == 5
    assert source.details["members"] == ("first", "second")
    assert assertion.expected["bounds"]["minimum"] == (1, 2)
    with pytest.raises(TypeError):
        source.details["physical_rect"]["left"] = 600


def test_source_contract_rejects_cyclic_and_nonportable_details():
    from dataclasses import replace

    cyclic = {}
    cyclic["again"] = cyclic
    with pytest.raises(SourceContractError, match="nesting limit"):
        replace(_source_spec(), details=cyclic)
    with pytest.raises(SourceContractError, match="non-finite"):
        replace(_source_spec(), details={"configuration": {"threshold": float("nan")}})


def _frame_ref(sequence: int = 0) -> FrameReference:
    return FrameReference(
        session_id="session-1",
        source_id="source-1",
        frame_id=f"frame-{sequence}",
        sequence=sequence,
        coordinate_space_revision="space-rev-1",
        media_timestamp_ns=sequence * 40_000_000,
    )


def _channel(
    *,
    channel_id: str = "runtime.metrics",
    durability: RuntimePayloadDurability = RuntimePayloadDurability.INLINE,
) -> RuntimeChannelDescriptor:
    return RuntimeChannelDescriptor(
        channel_id=channel_id,
        owner_id="tests.runtime",
        display_name=channel_id,
        kind=(
            RuntimeChannelKind.METRIC_SERIES
            if durability is RuntimePayloadDurability.INLINE
            else RuntimeChannelKind.BASE_FRAME
        ),
        schema_version="1.0",
        durability=durability,
    )


def test_runtime_workbench_shared_imports_have_no_gui_cv_ml_or_owner_side_effects():
    code = """
import sys
import runtime.inspection
import runtime.sources
import runtime.scenarios
import runtime.workbench

blocked = ("PySide6", "cv2", "numpy", "torch", "automation_runtime", "screen_selector")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected shared runtime imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_gui_workbench_provider_catalog_import_is_lightweight():
    code = """
import sys
from automation_runtime.manager_gui.automation_manager.runtime_target import (
    GuiAutomationRuntimeTargetProvider,
)

assert GuiAutomationRuntimeTargetProvider().provider_id == "screph.gui_automation"
blocked = ("PySide6", "cv2", "numpy", "torch")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected GUI provider catalog imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_inspection_contract_forbids_inline_binary_payloads():
    with pytest.raises(InspectionContractError, match="binary"):
        RuntimeChannelSample(
            session_id="session-1",
            channel_id="frame",
            sequence=1,
            inline_payload={"pixels": b"not-allowed"},
        )


def test_inspection_contract_deeply_freezes_portable_payloads():
    issue = {"code": "source.warning", "tags": ["source", "timing"]}
    raw = {"issues": [issue], "projection": {"truncated": False}}

    sample = RuntimeChannelSample(
        session_id="session-1",
        channel_id="runtime.issues",
        sequence=1,
        inline_payload=raw,
    )
    issue["code"] = "changed"
    issue["tags"].append("changed")
    raw["projection"]["truncated"] = True

    frozen_issue = sample.inline_payload["issues"][0]
    assert frozen_issue["code"] == "source.warning"
    assert frozen_issue["tags"] == ("source", "timing")
    assert sample.inline_payload["projection"]["truncated"] is False
    with pytest.raises(TypeError):
        frozen_issue["code"] = "mutated"
    with pytest.raises(InspectionContractError, match="unsupported object"):
        RuntimeChannelSample(
            session_id="session-1",
            channel_id="runtime.issues",
            sequence=1,
            inline_payload={"unsafe": object()},
        )


def test_problem_projection_is_explicit_and_typed():
    projection = RuntimeProblemProjection(
        collection_field="issues",
        default_severity="info",
    )
    channel = RuntimeChannelDescriptor(
        channel_id="runtime.issues",
        owner_id="tests.runtime",
        display_name="Issues",
        kind=RuntimeChannelKind.TABLE,
        schema_version="1.0",
        durability=RuntimePayloadDurability.INLINE,
        problem_projection=projection,
    )

    assert channel.problem_projection is projection
    assert channel.problem_projection.default_severity == "info"
    with pytest.raises(InspectionContractError, match="default_severity"):
        RuntimeProblemProjection(
            collection_field="issues",
            default_severity="unknown",
        )


def test_ephemeral_registry_evicts_oldest_and_rejects_stale_handles():
    registry = BoundedEphemeralPayloadRegistry(
        max_payloads=1,
        max_total_bytes=16,
    )
    first = registry.publish(
        session_id="session-1",
        channel_id="frame",
        payload=b"first",
        media_type="application/octet-stream",
        frame_ref=_frame_ref(0),
    )
    second = registry.publish(
        session_id="session-1",
        channel_id="frame",
        payload=b"second",
        media_type="application/octet-stream",
        frame_ref=_frame_ref(1),
    )

    with pytest.raises(PayloadExpiredError):
        registry.resolve(first)
    assert registry.resolve(second) == b"second"
    assert registry.stats().evicted_count == 1

    registry.release_session("session-1")
    with pytest.raises(PayloadExpiredError):
        registry.resolve(second)


def test_inspection_hub_keeps_latest_sample_and_requires_contiguous_sequence():
    hub = InProcessRuntimeInspectionHub()
    initial = hub.register_session("session-1", (_channel(),))
    observed = []
    subscription = hub.subscribe("session-1", observed.append)

    first = hub.publish(
        RuntimeChannelSample(
            session_id="session-1",
            channel_id="runtime.metrics",
            sequence=1,
            inline_payload={"latency_ms": 12.5},
        )
    )

    assert first.revision == 1
    assert first.latest_samples[0].inline_payload["latency_ms"] == 12.5
    assert observed == [first]
    with pytest.raises(InspectionSequenceError):
        hub.publish(
            RuntimeChannelSample(
                session_id="session-1",
                channel_id="runtime.metrics",
                sequence=3,
                inline_payload={"latency_ms": 10.0},
            )
        )

    subscription.close()
    hub.close_session("session-1")
    assert initial.session_id == "session-1"


def test_source_spec_requires_exact_timing_and_bounded_roi():
    spec = _source_spec()
    assert spec.fixed_fps == 25.0
    assert spec.kind.is_seekable

    with pytest.raises(SourceContractError, match="fixed_fps"):
        SourceSpec(
            source_id="source-1",
            kind=SourceKind.VIDEO,
            source_ref="video.mp4",
            source_revision="sha256:x",
            coordinate_space=_coordinate_space(),
            timing=SourceTimingMode.NATIVE,
            fixed_fps=30.0,
        )

    with pytest.raises(SourceContractError, match="inside"):
        SourceSpec(
            source_id="source-1",
            kind=SourceKind.REGION,
            source_ref="monitor:0",
            source_revision="capture-target-rev-1",
            coordinate_space=_coordinate_space(),
            roi=SourceRect(left=60, top=0, width=8, height=8),
        )


def test_scenario_test_requires_assertions_and_preview_cannot_contain_outcomes():
    subject = RuntimeSubjectRef(
        subject_kind="promoted_model",
        owner_id="training_experiments",
        subject_id="model-1",
        revision="promotion-1",
        digest="sha256:model",
        schema_version="model.v1",
    )
    assertion = RuntimeAssertionSpec(
        assertion_id="expected-class",
        owner_id="training_experiments",
        assertion_type="classification.expected_label",
        version="1.0",
        expected={"label": "cat"},
        channel_id="model.classification",
    )
    scenario = RuntimeScenarioSpec(
        scenario_id="scenario-1",
        project_id="project-1",
        project_revision="project-rev-1",
        target_id="screph.ml.promoted_model",
        target_provider_id="screph.ml",
        target_version="1.0",
        source=_source_spec(),
        subjects=(subject,),
        assertions=(assertion,),
    )
    outcome = RuntimeAssertionOutcome(
        assertion_id=assertion.assertion_id,
        owner_id=assertion.owner_id,
        status=RuntimeAssertionStatus.PASSED,
        reason="expected label is top-1",
    )
    report = RuntimeSessionReport(
        report_id="report-1",
        session_id="session-1",
        target_id=scenario.target_id,
        target_provider_id=scenario.target_provider_id,
        target_version=scenario.target_version,
        status=RuntimeSessionStatus.PASSED,
        started_at=datetime(2026, 8, 26, 12, tzinfo=timezone.utc),
        finished_at=datetime(2026, 8, 26, 12, 0, 1, tzinfo=timezone.utc),
        scenario_id=scenario.scenario_id,
        source_id=scenario.source.source_id,
        subject_refs=scenario.subjects,
        assertion_outcomes=(outcome,),
    )
    assert report.status is RuntimeSessionStatus.PASSED

    with pytest.raises(ScenarioContractError, match="requires at least one assertion"):
        RuntimeScenarioSpec(
            scenario_id="scenario-empty",
            project_id="project-1",
            project_revision="project-rev-1",
            target_id="screph.ml.promoted_model",
            target_provider_id="screph.ml",
            target_version="1.0",
            source=_source_spec(),
            subjects=(subject,),
            assertions=(),
        )

    with pytest.raises(ScenarioContractError, match="preview_only"):
        RuntimeSessionReport(
            report_id="preview-1",
            session_id="session-1",
            target_id=scenario.target_id,
            target_provider_id=scenario.target_provider_id,
            target_version=scenario.target_version,
            status=RuntimeSessionStatus.PREVIEW_ONLY,
            started_at=datetime(2026, 8, 26, 12, tzinfo=timezone.utc),
            finished_at=datetime(2026, 8, 26, 12, 0, 1, tzinfo=timezone.utc),
            assertion_outcomes=(outcome,),
        )


class _Subscription:
    def close(self):
        return None


class _Backend:
    def __init__(self):
        self.revision = 0
        self.state = "idle"
        self.session_id = ""
        self.closed = False

    def describe_target(self):
        return RuntimeTargetDescriptor(
            target_kind="tests.runtime",
            target_instance_id="target-instance-1",
            owner_id="tests.runtime",
            display_name="Test runtime",
            state_schema_version="tests.runtime.state.v1",
            capabilities=(
                ControlCapabilityDescriptor(
                    capability_id="tests.runtime.start",
                    version="1.0",
                    effect=CapabilityEffect.SIDE_EFFECTING,
                ),
            ),
        )

    def attach(self):
        self.session_id = "session-1"
        session = self._session()
        return session, self._snapshot()

    def get_state(self, session):
        assert session.session_id == self.session_id
        return self._snapshot()

    def submit(self, session, command):
        assert session.session_id == self.session_id
        assert command.capability_id == "tests.runtime.start"
        self.state = "running"
        self.revision += 1
        return ControlAck(
            command_id=command.command_id,
            correlation_id=command.correlation_id,
            status=AckStatus.APPLIED,
            resulting_state_revision=self.revision,
        )

    def subscribe(self, session, observer):
        del session, observer
        return _Subscription()

    def detach(self, session):
        assert session.session_id == self.session_id
        self.session_id = ""

    def close(self):
        self.closed = True

    def _session(self):
        return RuntimeSessionRef(
            target_instance_id="target-instance-1",
            session_id=self.session_id,
            state_revision=self.revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _snapshot(self):
        session = self._session()
        return RuntimeStateSnapshot(
            session=session,
            state_schema_version="tests.runtime.state.v1",
            state={"state": self.state},
        )


class _Provider:
    def __init__(
        self,
        provider_id="tests.provider",
        target_id="tests.target",
    ):
        self._provider_id = provider_id
        self._target_id = target_id
        self.last_backend = None

    @property
    def provider_id(self):
        return self._provider_id

    def descriptors(self, context):
        ready = bool(context.configuration_for(self._target_id).get("subject_id"))
        return (
            RunInspectionTargetDescriptor(
                target_id=self._target_id,
                provider_id=self.provider_id,
                target_version="1.0",
                display_name="Test target",
                description="Test target descriptor",
                mode_ids=("general",),
                risk_class=RuntimeRiskClass.COMPUTE,
                actions=(
                    RuntimeCapabilityRef(
                        "start",
                        "tests.runtime.start",
                        "1.0",
                    ),
                ),
                configuration_schema_ref="tests.target.config.v1",
                configuration_schema={"type": "object"},
                ready=ready,
                blocking_reason=None if ready else "subject_id is required",
            ),
        )

    def open_target(self, request, context):
        assert dict(request.configuration) == dict(
            context.configuration_for(self._target_id)
        )
        backend = _Backend()
        self.last_backend = backend
        client = InProcessRuntimeControlClient(backend, close_backend=True)
        return OwnedRuntimeTargetHandle(
            descriptor=self.descriptors(context)[0],
            control_client=client,
            close_callback=client.close,
        )


def test_catalog_rejects_duplicate_provider_target_and_unknown_target():
    context = RuntimeCatalogContext(program_mode="general")
    with pytest.raises(DuplicateRuntimeProviderError):
        RuntimeTargetCatalog((_Provider(), _Provider()))

    first = _Provider("provider-a", "same-target")
    second = _Provider("provider-b", "same-target")
    catalog = RuntimeTargetCatalog((first, second))
    with pytest.raises(DuplicateRuntimeTargetError):
        catalog.descriptors(context)

    catalog = RuntimeTargetCatalog((_Provider(),))
    with pytest.raises(UnknownRuntimeTargetError):
        catalog.descriptor("missing-target", context)


def test_controller_requires_ready_exact_target_and_routes_published_action():
    provider = _Provider()
    catalog = RuntimeTargetCatalog((provider,))
    controller = RunInspectionController(
        catalog,
        RuntimeCatalogContext(program_mode="general"),
    )

    assert controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
    assert not controller.state.targets[0].ready
    with pytest.raises(WorkbenchTargetUnavailableError, match="subject_id"):
        controller.open_selected(configuration={})
    assert controller.state.lifecycle is WorkbenchLifecycle.ERROR

    controller.refresh_catalog(RuntimeCatalogContext(program_mode="general"))
    attached = controller.open_selected(
        configuration={"subject_id": "subject-1"}
    )
    assert attached.lifecycle is WorkbenchLifecycle.ATTACHED
    assert attached.control_snapshot.state["state"] == "idle"

    ack = controller.submit_action("start")
    assert ack.status is AckStatus.APPLIED
    assert controller.state.control_snapshot.state["state"] == "running"

    controller.close()
    assert provider.last_backend.closed
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED


def test_controller_preserves_target_ownership_when_close_fails_then_retries():
    provider = _Provider()
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}},
        ),
    )
    controller.open_selected(configuration={"subject_id": "ready"})
    handle = controller._attachment.handle
    original_close = handle._close_callback
    attempts = 0

    def flaky_close():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("synthetic close failure")
        original_close()

    handle._close_callback = flaky_close

    with pytest.raises(RuntimeError, match="synthetic close failure"):
        controller.close_active()

    assert controller._attachment.handle is handle
    assert controller.state.lifecycle is WorkbenchLifecycle.ERROR
    assert not provider.last_backend.closed

    controller.close_active()
    assert provider.last_backend.closed
    assert controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
    controller.close()


def test_controller_notifies_observers_of_terminal_closed_state():
    controller = RunInspectionController(
        RuntimeTargetCatalog((_Provider(),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    observed = []
    controller.subscribe(lambda state: observed.append(state.lifecycle))

    controller.close()

    assert observed[-1] is WorkbenchLifecycle.CLOSED


def test_close_ignores_terminal_callback_after_backend_has_detached(caplog):
    from runtime.control.contracts import RuntimeControlEvent
    provider = _Provider()
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}}))
    controller.open_selected(configuration={"subject_id": "ready"})
    handle, session = controller._attachment.handle, controller.state.session
    original_close = handle._close_callback
    def close_with_terminal_event():
        original_close()
        controller._on_control_event(controller._attachment, RuntimeControlEvent(
            target_instance_id=session.target_instance_id, session_id=session.session_id,
            sequence=1, event_type="detached"))
    handle._close_callback = close_with_terminal_event
    controller.close_active()
    assert controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
    assert controller.state.error is None
    assert "Failed to refresh Workbench control state" not in caplog.text
    assert controller._attachment is None
    controller.close()


@pytest.mark.parametrize("program_mode", ["general", "gui_automation"])
def test_gui_provider_opens_existing_control_backend_without_starting_script(
    tmp_path,
    qt_application,
    program_mode,
):
    del qt_application
    from automation_runtime.manager_gui.automation_manager.runtime_target import (
        GuiAutomationRuntimeTargetProvider,
    )

    script = tmp_path / "automation.py"
    script.write_text("print('not started')\n", encoding="utf-8")
    provider = GuiAutomationRuntimeTargetProvider(run_output_root=tmp_path / "runs")
    context = RuntimeCatalogContext(
        program_mode=program_mode,
        target_configurations={
            "screph.gui_automation.script": {"script_path": str(script)}
        },
    )
    descriptor = provider.descriptors(context)[0]
    assert descriptor.ready

    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        context,
    )
    attached = controller.open_selected(configuration={"script_path": str(script)})
    assert attached.control_snapshot.state["state"] == "idle"
    assert attached.active_descriptor.target_id == "screph.gui_automation.script"
    controller.close()


@pytest.mark.parametrize("program_mode", ["industrial", "uav", "ground_robotics"])
def test_gui_script_authoring_does_not_claim_domain_execution(tmp_path, program_mode):
    from automation_runtime.manager_gui.automation_manager.runtime_target import (
        GuiAutomationRuntimeTargetProvider,
    )
    script = tmp_path / "automation.py"
    script.write_text("print('not started')\n", encoding="utf-8")
    provider = GuiAutomationRuntimeTargetProvider()
    context = RuntimeCatalogContext(
        program_mode=program_mode,
        target_configurations={"screph.gui_automation.script": {"script_path": str(script)}},
    )
    descriptor = provider.descriptors(context)[0]
    assert not descriptor.available and not descriptor.ready
    assert "Final Code" in descriptor.blocking_reason


def test_runtime_workbench_window_is_responsive_and_capability_driven(
    tmp_path,
    qt_application,
    qtbot,
):
    from automation_runtime.manager_gui.automation_manager.runtime_target import (
        GuiAutomationRuntimeTargetProvider,
    )
    from runtime.workbench.ui import RunInspectionWindow

    script = tmp_path / "automation.py"
    script.write_text("print('not started')\n", encoding="utf-8")
    context = RuntimeCatalogContext(
        program_mode="gui_automation",
        target_configurations={
            "screph.gui_automation.script": {"script_path": str(script)}
        },
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog(
            (
                GuiAutomationRuntimeTargetProvider(
                    run_output_root=tmp_path / "runs"
                ),
            )
        ),
        context,
    )
    window = RunInspectionWindow(controller)

    assert window.minimumWidth() >= 1100
    assert window.minimumHeight() >= 700
    assert not window.main_splitter.childrenCollapsible()
    assert not window.workspace_splitter.childrenCollapsible()
    assert window.attach_button.isEnabled()
    assert not window.start_button.isEnabled()

    window.attach_button.click()
    qt_application.processEvents()
    assert controller.state.lifecycle is WorkbenchLifecycle.ATTACHED
    assert window.detach_button.isEnabled()
    assert not window.start_button.isEnabled()
    assert "readiness" in window.start_button.toolTip().lower()

    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED


def test_runtime_workbench_resolves_file_source_off_ui_thread(
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    caller_thread = threading.get_ident()

    class _Resolver:
        provider_id = "tests.source-resolver"

        def supported_file_extensions(self):
            return (".mp4",)

        def resolve_file(
            self,
            path,
            *,
            timing,
            is_cancelled=None,
            progress=None,
        ):
            assert path == "C:\\exact\\source.mp4"
            assert timing is SourceTimingMode.FASTEST
            assert threading.get_ident() != caller_thread
            assert not is_cancelled()
            progress(5, 10)
            return _source_spec()

        def snapshot_current(self):
            return _source_spec()

    controller = RunInspectionController(
        RuntimeTargetCatalog((_Provider(),)),
        RuntimeCatalogContext(
            program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}},
        ),
    )
    window = RunInspectionWindow(controller, source_resolver=_Resolver())
    window.source_selector.resolve_path(
        "C:\\exact\\source.mp4",
        timing=SourceTimingMode.FASTEST,
    )

    deadline = time.monotonic() + 5.0
    while controller.state.context.source is None:
        if time.monotonic() >= deadline:
            raise AssertionError("Runtime source resolver did not update context")
        qt_application.processEvents()
        time.sleep(0.01)

    assert controller.state.context.source == _source_spec()
    qtbot.waitUntil(lambda: "source-1" in window.source_selector.source_label.text())
    assert "source-1" in window.source_selector.source_label.text()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_runtime_workbench_close_cancels_source_resolution(
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    entered = threading.Event()

    class _BlockingResolver:
        provider_id = "tests.blocking-source-resolver"

        def supported_file_extensions(self):
            return (".mp4",)

        def resolve_file(
            self,
            path,
            *,
            timing,
            is_cancelled=None,
            progress=None,
        ):
            del path, timing, progress
            entered.set()
            while not is_cancelled():
                time.sleep(0.005)
            raise SourceResolutionCancelled("cancelled by close")

        def snapshot_current(self):
            return _source_spec()

    controller = RunInspectionController(
        RuntimeTargetCatalog((_Provider(),)),
        RuntimeCatalogContext(
            program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}},
        ),
    )
    window = RunInspectionWindow(
        controller,
        source_resolver=_BlockingResolver(),
    )
    window.source_selector.resolve_path("C:\\exact\\source.mp4")
    assert entered.wait(2.0)

    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED


def test_runtime_workbench_close_does_not_wait_for_slow_source_resolver(
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow
    from runtime.workbench.ui import source_selector as source_selector_module

    entered = threading.Event()
    release = threading.Event()

    class _SlowResolver:
        provider_id = "tests.slow-source-resolver"

        def supported_file_extensions(self):
            return (".mp4",)

        def resolve_file(
            self,
            path,
            *,
            timing,
            is_cancelled=None,
            progress=None,
        ):
            del path, timing, is_cancelled, progress
            entered.set()
            release.wait(5.0)
            return _source_spec()

        def snapshot_current(self):
            return _source_spec()

    controller = RunInspectionController(
        RuntimeTargetCatalog((_Provider(),)),
        RuntimeCatalogContext(
            program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}},
        ),
    )
    window = RunInspectionWindow(controller, source_resolver=_SlowResolver())
    window.source_selector.resolve_path("C:\\exact\\source.mp4")
    assert entered.wait(2.0)

    started = time.monotonic()
    window.close()
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
    release.set()
    deadline = time.monotonic() + 2.0
    while source_selector_module._ACTIVE_SOURCE_RESOLUTIONS:
        if time.monotonic() >= deadline:
            raise AssertionError("source resolver thread did not retire")
        qt_application.processEvents()
        time.sleep(0.01)


def test_gui_open_result_routes_to_runtime_workbench(monkeypatch):
    from types import SimpleNamespace

    from screen_selector.selector.application import result_open_service

    calls = []
    monkeypatch.setattr(
        result_open_service,
        "resolve_open_result_kind",
        lambda *_args, **_kwargs: "automation_manager",
    )
    monkeypatch.setattr(
        result_open_service.external_tool_service,
        "open_run_inspection",
        lambda handler: calls.append(handler),
    )
    handler = SimpleNamespace(
        main_window_ref=object(),
        get_save_profile=lambda: object(),
        _current_program_mode=lambda: "gui_automation",
    )

    result_open_service.open_result(handler)

    assert calls == [handler]
