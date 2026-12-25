"""The agent socket and panel must share one plan, process and report owner."""

import json
from types import SimpleNamespace
import pytest

from PySide6.QtCore import QObject, Signal, Qt

from application_test_lab.client import TestSessionClient as AgentConnection
from application_test_lab.contracts import RUN_REPORT_FORMAT
from application_test_lab.plans import RunPlan, profile_scenarios
from application_test_lab.window import ApplicationTestLabWindow


class ManagedSessionFixture(QObject):
    state_changed = Signal(str, str)
    catalog_received = Signal(object)
    event_received = Signal(object)
    process_output = Signal(str, str)
    error_received = Signal(str)
    process_finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.client = SimpleNamespace(is_connected=False)
        self.is_process_running = False
        self.connect_timeout_multiplier = 1
        self.calls = []

    def set_connect_timeout_multiplier(self, multiplier):
        self.connect_timeout_multiplier = multiplier

    def launch(self, **kwargs):
        self.calls.append(("launch", kwargs))
        self.is_process_running = True
        self.state_changed.emit("connecting", "Starting fixture")

    def run(self, plan):
        self.calls.append(("run", plan))

    def cancel(self):
        self.calls.append(("cancel",))

    def shutdown(self):
        self.calls.append(("shutdown",))

    def terminate(self):
        self.calls.append(("terminate",))


def panel(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("application_test_lab.controller.ManagedScrephTestSession", ManagedSessionFixture)
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    return window


def test_agent_run_updates_panel_and_persists_the_same_report(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    client = AgentConnection(window)
    hello, responses, errors = [], [], []
    client.connected.connect(hello.append)
    client.response_received.connect(responses.append)
    client.error_received.connect(errors.append)
    descriptor = json.loads((tmp_path / "control.json").read_text())
    client.connect_to(descriptor["server_name"])
    qtbot.waitUntil(lambda: bool(hello))
    assert hello[0]["role"] == "test-lab-control"
    plan = RunPlan(("canvas.context-menu",), {"canvas.context-menu": {"frame_kind": "dataset"}}, repetitions=2).validated()
    client.request("run", plan=plan.to_document())
    qtbot.waitUntil(lambda: bool(responses))
    assert responses[-1]["result"]["accepted"]
    assert lab.session.calls[0][0] == "launch"
    assert window.scenario_panel.selected_ids() == plan.scenario_ids
    assert window.options.repetitions.value() == 2
    assert window.options.editors["frame_kind"].currentData() == "dataset"
    assert not window.run_button.isEnabled()
    assert window.cancel_button.isEnabled()
    lab.session.client.is_connected = True
    lab.session.catalog_received.emit(lab.catalog())
    assert lab.session.calls[-1] == ("run", plan)
    progress = {"value":70,"message":"Waiting for code: project/AGENT_TASK.md"}
    lab.session.event_received.emit({"event":"scenario_progress", "scenario_id":plan.scenario_ids[0],
                                     "iteration":1, **progress})
    client.request("status")
    qtbot.waitUntil(lambda: responses[-1]["command"] == "status")
    assert responses[-1]["result"]["active_progress"] == progress
    report = {"format": RUN_REPORT_FORMAT, "status": "passed", "passed": 2, "failed": 0,
              "skipped": 0, "results": [], "plan": plan.to_document()}
    lab.session.event_received.emit({"event": "run_completed", "report": report})
    client.request("report")
    qtbot.waitUntil(lambda: responses[-1]["command"] == "report")
    disk = json.loads(lab.report_path.read_text(encoding="utf-8"))
    assert disk == responses[-1]["result"]["report"] == lab.report
    assert window.report_label.text() == str(lab.report_path)
    assert window.run_button.isEnabled()
    client.request("eval", code="raise RuntimeError('must not run')")
    qtbot.waitUntil(lambda: bool(errors))
    assert "Unsupported Test Lab control command" in errors[-1]
    client.disconnect()
    lab.session.is_process_running = False
    window.close()


def test_buttons_run_current_or_all_canvas_and_cancel_has_a_deadline(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    submitted = []
    monkeypatch.setattr(lab, "run", submitted.append)
    window.scenario_panel.tree.setCurrentItem(window.scenario_panel.items["canvas.resize"])
    window.options.editors["frame_kind"].setCurrentIndex(2)
    qtbot.mouseClick(window.single_button, Qt.MouseButton.LeftButton)
    assert submitted[-1].scenario_ids == ("canvas.resize",)
    assert submitted[-1].parameters["canvas.resize"]["frame_kind"] == "dataset"
    qtbot.mouseClick(window.canvas_button, Qt.MouseButton.LeftButton)
    assert submitted[-1].scenario_ids == profile_scenarios("canvas")
    # Cancellation of a worker that never acknowledges must not strand the panel.
    lab.plan = submitted[-1]
    lab.report_path = tmp_path / "cancelled.json"
    lab._plan_active = True
    lab.session.is_process_running = True
    lab.session.client.is_connected = True
    lab.cancel()
    assert lab._cancel_deadline.isActive()
    lab._cancel_timed_out()
    assert not lab.is_running and lab.report["status"] == "cancelled"
    assert lab.session.calls[-1] == ("terminate",)
    assert lab.report["requires_restart"]
    lab.session.is_process_running = False
    window.close()


def test_large_report_roundtrips_while_status_omits_full_evidence(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    evidence = {"observations": "x" * (2 * 1024 * 1024)}
    result = {"scenario_id": "canvas.context-menu", "iteration": 1, "status": "passed",
              "duration_ms": 1, "summary": "passed", "error": "", "evidence": evidence}
    lab.results = [result]
    assert "evidence" not in lab.snapshot()["results"][0]
    assert lab.results[0]["evidence"] == evidence
    lab.report_path = tmp_path / "large-report.json"
    report = {"format": RUN_REPORT_FORMAT, "status": "passed", "results": [result], "passed": 1}
    lab._complete_report(report)
    client = AgentConnection(window)
    hello, responses, errors = [], [], []
    client.connected.connect(hello.append)
    client.response_received.connect(responses.append)
    client.error_received.connect(errors.append)
    descriptor = json.loads((tmp_path / "control.json").read_text())
    client.connect_to(descriptor["server_name"])
    qtbot.waitUntil(lambda: bool(hello))
    client.request("status")
    qtbot.waitUntil(lambda: bool(responses))
    assert "evidence" not in responses[-1]["result"]["results"][0]
    client.request("report")
    qtbot.waitUntil(lambda: responses[-1]["command"] == "report")
    assert responses[-1]["result"]["report"] == lab.report
    assert json.loads(lab.report_path.read_text(encoding="utf-8")) == lab.report
    assert not errors
    client.disconnect()
    window.close()


def test_nonzero_process_exit_invalidates_an_already_saved_passing_report(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    lab.report_path = tmp_path / "late-exit.json"
    lab._complete_report({"format": RUN_REPORT_FORMAT, "status": "passed", "results": [], "passed": 1})
    lab.session.process_finished.emit(17)
    document = json.loads(lab.report_path.read_text(encoding="utf-8"))
    assert document["status"] == "failed" and document["process_exit_code"] == 17
    assert document["shutdown_status"] == "failed"
    window.close()


def test_close_command_refuses_to_abandon_a_running_managed_application(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    lab.session.is_process_running = True
    with pytest.raises(RuntimeError, match="Shut down"):
        window.control_server._dispatch({"request_id": "close-while-running", "command": "close"})
    assert (tmp_path / "control.json").exists()
    lab.session.is_process_running = False
    window.close()


def test_close_command_refuses_to_bypass_an_active_video_export(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    window.video_exports._active = tmp_path
    with pytest.raises(RuntimeError, match="video export"):
        window.control_server._dispatch({"request_id": "close-during-export", "command": "close"})
    assert (tmp_path / "control.json").exists()
    window.video_exports._active = None
    window.close()


def test_crash_preserves_run_usage_and_marks_interrupted_scenario(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    lab.run(RunPlan(("agent.chat.external", "code.codex.external")))
    lab._on_event({"event": "run_started", "run_id": "test-run:actual"})
    usage = {"actual_tokens": 4110, "records": [{"total_tokens": 4110}]}
    lab._on_event({"event": "model_usage", "usage": usage})
    lab._on_event({"event": "scenario_started", "scenario_id": "agent.chat.external", "iteration": 1,
                   "index": 1, "total": 2})
    lab._on_error("Process crashed")
    lab._on_finished(-1073741819)
    document = json.loads(lab.report_path.read_text(encoding="utf-8"))
    assert document["run_id"] == "test-run:actual"
    assert document["model_usage"] == usage
    assert document["failed"] == 1 and document["skipped"] == 1
    assert document["results"][0]["scenario_id"] == "agent.chat.external"
    assert document["process_exit_code"] == -1073741819
    lab.session.is_process_running = False
    lab.state = "stopped"
    lab.run(RunPlan(("code.codex.external",)))
    assert lab.model_usage == {} and not lab.results
    lab._abort_plan("Stopped fixture")
    lab.session.is_process_running = False
    window.close()


def test_crash_signal_waits_for_actual_exit_code(qtbot):
    from PySide6.QtCore import QProcess
    from application_test_lab.client import ManagedScrephTestSession

    session = ManagedScrephTestSession()
    finished = []
    session.process_finished.connect(finished.append)
    session._process_error(QProcess.ProcessError.Crashed)
    assert not finished
    session._process_finished(-1073741819, QProcess.ExitStatus.CrashExit)
    assert finished == [-1073741819]
    assert session.shutdown_diagnostics['exit_status'] == 'CrashExit'
    session.deleteLater()


def test_process_log_preserves_utf8_across_every_chunk_boundary(qtbot):
    from application_test_lab.client import ManagedScrephTestSession

    session = ManagedScrephTestSession()
    received = {"stdout": [], "stderr": []}
    session.process_output.connect(lambda channel, text: received[channel].append(text))
    pending = {"stdout": b"", "stderr": b""}
    session.process = SimpleNamespace(readAllStandardOutput=lambda: pending["stdout"],
                                      readAllStandardError=lambda: pending["stderr"])
    document = '[demo-check] {"event":"check","actual":"Озвучено: 中文 ✅"}\n'
    stderr = 'Ошибка: звук\n'
    for index in range(max(len(document.encode()), len(stderr.encode()))):
        for channel, value in (("stdout", document), ("stderr", stderr)):
            pending[channel] = value.encode()[index:index+1]
            session._read_process_channel(channel)
    for channel in pending:
        pending[channel] = b""
        session._read_process_channel(channel, final=True)
    assert ''.join(received["stdout"]) == document
    assert ''.join(received["stderr"]) == stderr
    session.deleteLater()


def test_agent_reads_only_new_verification_rows_from_the_shared_panel(qtbot, monkeypatch, tmp_path):
    window = panel(qtbot, monkeypatch, tmp_path)
    lab = window.controller
    client = AgentConnection(window)
    hello, responses = [], []
    client.connected.connect(hello.append)
    client.response_received.connect(responses.append)
    descriptor = json.loads((tmp_path / "control.json").read_text())
    client.connect_to(descriptor["server_name"])
    qtbot.waitUntil(lambda: bool(hello))
    lab.session.process_output.emit("stdout", '[demo-timing] {"event":"audio_verification","passed":true}\n')
    client.request("verification-log", after_sequence=0)
    qtbot.waitUntil(lambda: bool(responses))
    first = responses[-1]["result"]
    assert first["events"][0]["event"] == "audio_verification"
    lab.session.process_output.emit("stderr", '2026 - ERROR - native worker failed\n')
    client.request("verification-log", after_sequence=first["next_sequence"])
    qtbot.waitUntil(lambda: len(responses) == 2)
    new = responses[-1]["result"]
    assert [row["event"] for row in new["events"]] == ["application_error"]
    assert lab.snapshot()["verification_log_path"] == new["path"]
    assert lab.snapshot()["verification_sequence"] == new["next_sequence"]
    client.disconnect()
    window.close()
