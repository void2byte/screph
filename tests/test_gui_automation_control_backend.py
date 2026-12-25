import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QCoreApplication, QObject, Signal

from automation_runtime.manager_gui.automation_manager.control_backend import (
    CAPABILITY_VERSION,
    LAUNCH_READINESS_CAPABILITY,
    READINESS_CAPABILITY,
    START_CAPABILITY,
    STOP_CAPABILITY,
    GuiAutomationControlBackend,
)
from automation_runtime.manager_gui.automation_manager.launch_readiness import (
    GuiLaunchReadinessReport,
)
from automation_runtime.manager_gui.automation_manager.runner import ScriptRunner
from screph_input.actuation import ActuationMode
from screph_input.preflight import (
    GuiActuationPreflight,
)
from runtime.control import (
    AckStatus,
    CapabilityEffect,
    ControlCommandEnvelope,
    InProcessRuntimeControlClient,
    validate_next_event,
)


class _RunnerStub(QObject):
    state_changed = Signal(str)

    def __init__(self, script_path: Path):
        super().__init__()
        self.script_path = script_path
        self.running = False
        self.start_calls = []
        self.stop_calls = 0

    def is_running(self):
        return self.running

    def start(self, params):
        self.start_calls.append(dict(params))
        self.running = True
        self.state_changed.emit("starting")
        self.state_changed.emit("running")

    def stop(self):
        self.stop_calls += 1
        self.state_changed.emit("stopping")
        self.running = False
        self.state_changed.emit("stopped")
        return True

    def wait_for_finished(self, timeout):
        return not self.running


def _command(session, capability_id, payload, *, suffix=""):
    return ControlCommandEnvelope(
        command_id=f"command-{capability_id}{suffix}",
        correlation_id=f"correlation-{capability_id}{suffix}",
        session=session,
        capability_id=capability_id,
        capability_version=CAPABILITY_VERSION,
        expected_state_revision=session.state_revision,
        payload=payload,
    )


def _ready_launch_probe(runner):
    def probe(params):
        mode = ActuationMode(str(params["actuation_mode"]))
        recording_path = str(params.get("recording_path") or "")
        return GuiLaunchReadinessReport(
            script_path=str(runner.script_path),
            actuation_mode=mode,
            actuation_readiness=GuiActuationPreflight(
                mode=mode,
                ready=True,
                backend="stub" if mode is ActuationMode.LIVE else None,
                detail=f"{mode.value} launch is ready",
            ),
            python_executable="python.exe",
            python_version="3.12",
            recording_path=recording_path,
            recording_kind="video" if recording_path else "live",
        )

    return probe


def test_gui_control_backend_drives_runner_through_revisioned_contract(tmp_path):
    script = tmp_path / "automation.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    runner = _RunnerStub(script)
    backend = GuiAutomationControlBackend(
        runner,
        target_instance_id="runner-target",
        launch_readiness_probe=_ready_launch_probe(runner),
    )
    client = InProcessRuntimeControlClient(backend, close_backend=True)

    session, initial = client.attach()
    events = []
    subscription = client.subscribe(session, events.append)
    assert initial.state["actuation_mode"] == "disabled"

    live_readiness = _command(
        session,
        LAUNCH_READINESS_CAPABILITY,
        {"actuation_mode": "live"},
        suffix="-live-readiness",
    )
    assert client.submit(session, live_readiness).status is AckStatus.APPLIED
    live_state = client.get_state(session)

    rejected_live = _command(
        live_state.session,
        START_CAPABILITY,
        {"params": {"actuation_mode": "live"}},
        suffix="-unapproved-live",
    )
    rejected_ack = client.submit(live_state.session, rejected_live)
    assert rejected_ack.status is AckStatus.REJECTED
    assert runner.start_calls == []

    disabled_readiness = _command(
        live_state.session,
        LAUNCH_READINESS_CAPABILITY,
        {"actuation_mode": "disabled", "ocr_lang": "eng"},
        suffix="-disabled-readiness",
    )
    assert (
        client.submit(live_state.session, disabled_readiness).status
        is AckStatus.APPLIED
    )
    disabled_state = client.get_state(live_state.session)

    stale_source = _command(
        disabled_state.session,
        START_CAPABILITY,
        {
            "params": {
                "actuation_mode": "disabled",
                "recording_path": str(tmp_path / "another-source"),
            }
        },
        suffix="-stale-source",
    )
    stale_source_ack = client.submit(disabled_state.session, stale_source)
    assert stale_source_ack.status is AckStatus.REJECTED
    assert "exact GUI source" in stale_source_ack.diagnostics["error"]

    stale_ocr = _command(
        disabled_state.session,
        START_CAPABILITY,
        {"params": {"actuation_mode": "disabled", "ocr_lang": "rus"}},
        suffix="-stale-ocr",
    )
    stale_ocr_ack = client.submit(disabled_state.session, stale_ocr)
    assert stale_ocr_ack.status is AckStatus.REJECTED

    start = _command(
        disabled_state.session,
        START_CAPABILITY,
        {"params": {"threshold": 0.98}},
        suffix="-safe",
    )
    start_ack = client.submit(disabled_state.session, start)
    running = client.get_state(disabled_state.session)

    assert start_ack.status is AckStatus.ACCEPTED
    assert running.state["state"] == "running"
    assert len(runner.start_calls) == 1
    assert runner.start_calls[0]["threshold"] == 0.98
    assert runner.start_calls[0]["actuation_mode"] == "disabled"
    assert runner.start_calls[0]["gui_session_id"] == session.session_id
    assert runner.start_calls[0]["gui_run_id"].startswith("gui-run-")
    assert running.state["actuation_mode"] == "disabled"

    stop = _command(running.session, STOP_CAPABILITY, {})
    stop_ack = client.submit(running.session, stop)
    stopped = client.get_state(running.session)

    assert stop_ack.status is AckStatus.ACCEPTED
    assert stopped.state["state"] == "stopped"
    assert runner.stop_calls == 1
    assert {event.event_type for event in events} >= {
        "state.changed",
        "command.applied",
    }
    previous_sequence = 0
    for event in events:
        validate_next_event(session, previous_sequence, event)
        previous_sequence = event.sequence

    client.detach(stopped.session)
    client.detach(stopped.session)
    subscription.close()
    client.close()


def test_real_runner_publishes_restartable_terminal_snapshot(
    monkeypatch,
    tmp_path,
    qt_application,
):
    script = tmp_path / "automation.py"
    script.write_text("print('ok', flush=True)\n", encoding="utf-8")
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    monkeypatch.setattr(runner, "_resolve_python_command", lambda: [sys.executable])
    monkeypatch.setattr(runner, "_run_actuation_preflight", lambda *_args: True)
    backend = GuiAutomationControlBackend(
        runner,
        target_instance_id="real-runner-target",
        launch_readiness_probe=_ready_launch_probe(runner),
    )
    client = InProcessRuntimeControlClient(backend, close_backend=True)
    session, _initial = client.attach()

    readiness = _command(
        session,
        LAUNCH_READINESS_CAPABILITY,
        {"actuation_mode": "disabled"},
        suffix="-real-readiness",
    )
    assert client.submit(session, readiness).status is AckStatus.APPLIED
    ready = client.get_state(session)
    start = _command(
        ready.session,
        START_CAPABILITY,
        {"params": {"actuation_mode": "disabled"}},
        suffix="-real-start",
    )
    assert client.submit(ready.session, start).status is AckStatus.ACCEPTED

    deadline = time.monotonic() + 10
    terminal = client.get_state(ready.session)
    while terminal.state["state"] not in {"finished", "error", "stopped"}:
        assert time.monotonic() < deadline
        QCoreApplication.processEvents()
        time.sleep(0.01)
        terminal = client.get_state(terminal.session)

    assert runner.wait_for_finished(timeout=10)
    assert terminal.state["state"] == "finished"
    assert terminal.state["running"] is False
    manifest_path = Path(terminal.state["manifest_path"])
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["status"] == (
        "succeeded"
    )
    start_capability = next(
        capability
        for capability in client.describe_target().capabilities
        if capability.capability_id == START_CAPABILITY
    )
    assert start_capability.available is True
    client.close()


def test_gui_control_backend_projects_passive_actuation_readiness(tmp_path):
    script = tmp_path / "automation.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    runner = _RunnerStub(script)
    probed_modes = []

    def probe(mode):
        probed_modes.append(mode)
        if mode is ActuationMode.LIVE:
            return GuiActuationPreflight(
                mode=mode,
                ready=False,
                backend="serial",
                detail="configured device is unavailable",
                repair_hint="Reconnect the device.",
            )
        return GuiActuationPreflight(
            mode=mode,
            ready=True,
            backend=None,
            detail=f"{mode.value} mode is ready",
        )

    backend = GuiAutomationControlBackend(
        runner,
        target_instance_id="readiness-target",
        actuation_readiness_probe=probe,
        launch_readiness_probe=_ready_launch_probe(runner),
    )
    client = InProcessRuntimeControlClient(backend, close_backend=True)
    session, initial = client.attach()
    events = []
    client.subscribe(session, events.append)

    readiness_capability = next(
        capability
        for capability in client.describe_target().capabilities
        if capability.capability_id == READINESS_CAPABILITY
    )
    assert readiness_capability.effect is CapabilityEffect.READ_ONLY
    assert readiness_capability.safety_metadata["emits_input"] is False
    assert initial.state["actuation_readiness"]["ready"] is True

    live_ack = client.submit(
        session,
        _command(
            session,
            READINESS_CAPABILITY,
            {"actuation_mode": "live"},
            suffix="-live",
        ),
    )
    live_state = client.get_state(session)
    assert live_ack.status is AckStatus.APPLIED
    assert live_state.state["requested_actuation_mode"] == "live"
    assert live_state.state["actuation_readiness"] == {
        "mode": "live",
        "ready": False,
        "backend": "serial",
        "detail": "configured device is unavailable",
        "repair_hint": "Reconnect the device.",
        "approval_required": True,
    }
    start_capability = next(
        capability
        for capability in client.describe_target().capabilities
        if capability.capability_id == START_CAPABILITY
    )
    assert start_capability.available is False
    assert "unavailable" in start_capability.unavailable_reason

    record_ack = client.submit(
        live_state.session,
        _command(
            live_state.session,
            READINESS_CAPABILITY,
            {"actuation_mode": "record"},
            suffix="-record",
        ),
    )
    record_state = client.get_state(live_state.session)
    assert record_ack.status is AckStatus.APPLIED
    assert record_state.state["actuation_readiness"]["ready"] is True
    assert probed_modes == [ActuationMode.LIVE, ActuationMode.RECORD]
    assert [event.event_type for event in events] == [
        "readiness.changed",
        "readiness.changed",
    ]
    uninspected_start = next(
        capability
        for capability in client.describe_target().capabilities
        if capability.capability_id == START_CAPABILITY
    )
    assert uninspected_start.available is False

    launch_ack = client.submit(
        record_state.session,
        _command(
            record_state.session,
            LAUNCH_READINESS_CAPABILITY,
            {"actuation_mode": "record"},
            suffix="-record-launch",
        ),
    )
    assert launch_ack.status is AckStatus.APPLIED
    recovered_start = next(
        capability
        for capability in client.describe_target().capabilities
        if capability.capability_id == START_CAPABILITY
    )
    assert recovered_start.available is True

    client.close()
