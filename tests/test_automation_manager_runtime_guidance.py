import json
from pathlib import Path
import sys
import threading
import time

from PIL import Image
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMainWindow

from automation_runtime.manager_gui.automation_manager import runner as runner_module
from automation_runtime.manager_gui.automation_manager.runner import ScriptRunner
from automation_runtime.manager_gui.automation_manager.window import (
    AutomationManagerWindow,
)
from automation_runtime.manager_gui.automation_manager.widgets.ocr_status import (
    OcrStatusWidget,
)
from automation_runtime.manager_gui.gui_automation import core
from automation_runtime.manager_gui.gui_automation.events import MAX_GUI_EVENT_BYTES
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)


def test_runner_rejects_restart_until_cancelled_worker_exits(monkeypatch, tmp_path):
    runner = ScriptRunner(tmp_path / "automation.py", run_output_root=tmp_path / "runs")
    started = threading.Event()
    release = threading.Event()

    def delayed_worker(_params):
        started.set()
        try:
            release.wait(5)
        finally:
            runner._set_not_running()

    monkeypatch.setattr(runner, "_run_process", delayed_worker)
    try:
        runner.start({"gui_run_id": "first", "speed_factor": 2})
        assert started.wait(2)
        first = runner._worker_thread
        assert runner.stop()
        runner.start({"gui_run_id": "second", "speed_factor": 3})
        assert runner._worker_thread is first
        assert runner.current_run_id == "first"
        assert runner._speed_factor == 2
        release.set()
        assert runner.wait_for_finished(2)
        runner.start({"gui_run_id": "second"})
        assert runner.wait_for_finished(2)
        assert runner.current_run_id == "second"
    finally:
        release.set()
        runner.wait_for_finished(2)


def test_runner_cleans_up_owned_process_when_output_setup_fails(monkeypatch, tmp_path):
    script = tmp_path / "automation.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    monkeypatch.setattr(runner, "_resolve_python_command", lambda: [sys.executable])
    monkeypatch.setattr(runner, "_configure_ocr_runtime_environment", lambda *args: None)
    monkeypatch.setattr(runner, "_run_actuation_preflight", lambda *args: True)
    from automation_runtime.manager_gui.automation_manager.run_output import GuiRunOutput

    def broken_mark_running(_output):
        raise OSError("manifest storage unavailable")

    monkeypatch.setattr(GuiRunOutput, "mark_running", broken_mark_running)
    processes = []
    original_spawn = runner._spawn_managed_process

    def track_spawn(*args, **kwargs):
        process = original_spawn(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(runner, "_spawn_managed_process", track_spawn)
    try:
        runner.start({"gui_run_id": "output-failure", "actuation_mode": "disabled"})
        assert runner.wait_for_finished(10)
        assert len(processes) == 1
        assert processes[0].poll() is not None
        assert not runner.is_running()
    finally:
        for process in processes:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=3)
        runner.wait_for_finished(3)


def test_run_log_truncation_keeps_valid_utf8(tmp_path):
    from automation_runtime.manager_gui.automation_manager.run_output import (
        GuiRunOutput, MAX_LOG_LINE_BYTES,
    )

    output = GuiRunOutput(
        run_id="unicode-log", session_id="session", script_path=tmp_path / "script.py",
        launch_params={}, root=tmp_path / "runs",
    )
    output.record_log("Я" * MAX_LOG_LINE_BYTES)
    text = output.log_path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert set(text.rstrip("\n")) == {"Я"}
    assert output.log_path.stat().st_size <= MAX_LOG_LINE_BYTES


class FakeRuntimeDependencyService:
    def refresh_status(self, *, save=True):
        return RuntimeDependencySnapshot(
            components=(
                RuntimeDependencyComponentState(
                    id="script.runtime",
                    title="Automation script runtime",
                    group="automation",
                    feature_gate="generated_scripts",
                    selected_source="local",
                    effective_source="local",
                    status="missing",
                    local_status="missing",
                    global_status="broken",
                    path=r"C:\ScrephData\deps\venvs\automation-py312\Scripts\python.exe",
                    local_path=(
                        r"C:\ScrephData\deps\venvs\automation-py312\Scripts\python.exe"
                    ),
                    detected_global_path=r"C:\Python312\python.exe",
                    last_error="Missing imports: pyautogui",
                ),
            ),
        )


def test_runner_launch_readiness_uses_selected_script_runtime(monkeypatch, tmp_path):
    script = tmp_path / "automation.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("AM_PYTHON_EXECUTABLE", sys.executable)
    for key in ("TESSERACT_CMD", "TESSERACT_PATH", "OCR_TESSERACT_PATH"):
        monkeypatch.delenv(key, raising=False)
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")

    ready = runner.inspect_launch_readiness({"actuation_mode": "disabled"})
    assert ready.ready is True
    assert Path(ready.python_executable).resolve() == Path(sys.executable).resolve()
    assert ready.recording_kind == "live"

    missing_source = runner.inspect_launch_readiness(
        {
            "actuation_mode": "record",
            "recording_path": "",
            "recording_loop": False,
        }
    )
    assert missing_source.ready is False
    assert [issue.code for issue in missing_source.issues] == [
        "recorded_source_required"
    ]


def test_runner_ocr_readiness_is_optional_but_can_be_required(monkeypatch, tmp_path):
    class MissingOcrRuntime:
        def executable_path_for_component(self, component_id):
            assert component_id == "ocr.runtime"
            raise RuntimeDependencyServiceError("selected OCR runtime is missing")

    script = tmp_path / "automation.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("AM_PYTHON_EXECUTABLE", sys.executable)
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    runner._dependency_service = MissingOcrRuntime()

    optional = runner.inspect_launch_readiness(
        {"actuation_mode": "disabled", "ocr_lang": "rus+eng"}
    )
    required = runner.inspect_launch_readiness(
        {
            "actuation_mode": "disabled",
            "ocr_lang": "rus+eng",
            "ocr_required": True,
        }
    )

    assert optional.ready
    assert optional.ocr_readiness is not None
    assert not optional.ocr_readiness.ready
    assert not optional.ocr_readiness.required
    assert not required.ready
    assert [issue.code for issue in required.issues] == ["ocr_not_ready"]

    explicit_ocr = tmp_path / "tesseract.exe"
    explicit_ocr.write_bytes(b"explicit test path")
    monkeypatch.setenv("TESSERACT_CMD", str(explicit_ocr))
    child_env = {"TESSERACT_PATH": "stale", "OCR_TESSERACT_PATH": "stale"}
    runner._configure_ocr_runtime_environment(
        [sys.executable],
        {"ocr_lang": "eng"},
        child_env,
    )
    assert child_env["TESSERACT_CMD"] == str(explicit_ocr.resolve())
    assert child_env["OCR_TESSERACT_PATH"] == str(explicit_ocr.resolve())
    assert "TESSERACT_PATH" not in child_env


def test_ocr_widget_renders_owner_readiness_instead_of_ambient_runtime(
    qt_application,
):
    widget = OcrStatusWidget()
    assert not widget.is_ocr_available()

    widget.set_readiness(
        {
            "ready": True,
            "version": "5.5.0",
            "detail": "OCR runtime is ready",
        }
    )

    assert widget.is_ocr_available()
    assert "5.5.0" in widget.status_label.toolTip()


def test_automation_runner_runtime_error_guidance_offers_user_choices(
    tmp_path,
    qt_application,
):
    runner = ScriptRunner(Path(tmp_path) / "main.py")
    runner._dependency_service = FakeRuntimeDependencyService()
    runner._python_path_candidate_payloads = lambda: [
        {
            "path": r"C:\Tools\Python312\python.exe",
            "status": "valid",
            "version": "3.12.10",
            "error": "",
        },
        {
            "path": r"C:\OldPython\python.exe",
            "status": "broken",
            "version": "3.11.0",
            "error": "Missing imports: pyautogui",
        },
    ]

    payload = runner._runtime_dependency_error_payload(
        RuntimeDependencyServiceError("Selected local managed runtime is missing")
    )

    details = payload["details"]
    assert payload["component_id"] == "script.runtime"
    assert payload["detected_global_path"] == r"C:\Python312\python.exe"
    assert payload["path_python_candidates"][0]["path"] == (
        r"C:\Tools\Python312\python.exe"
    )
    assert "Указать Python" in details
    assert "Python из PATH" in details
    assert r"C:\Tools\Python312\python.exe" in details
    assert r"C:\OldPython\python.exe" in details
    assert "AM_PYTHON_EXECUTABLE" in details
    assert "--runtime-dependency-source" in details
    assert "custom" in details
    assert "Global Python найден, но он не проходит проверку" in details


def _running_gui_script(tmp_path):
    script = tmp_path / "scripts" / "automation.py"
    script.parent.mkdir()
    script.write_text("print('ok')\n", encoding="utf-8")
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    runner._active_run_id = "gui-run-source-status"
    runner._active_gui_session_id = "gui-session-source-status"
    output = runner._prepare_run_output(
        {
            "gui_run_id": runner._active_run_id,
            "gui_session_id": runner._active_gui_session_id,
            "actuation_mode": "disabled",
        }
    )
    output.mark_running()
    return runner, output


def test_runner_records_terminal_source_status_in_existing_run_manifest(tmp_path):
    runner, output = _running_gui_script(tmp_path)
    event = {
        "version": 1,
        "session_id": runner._active_gui_session_id,
        "run_id": runner._active_run_id,
        "seq": 1,
        "type": "gui.source_status",
        "payload": {
            "state": "eof",
            "source_kind": "video",
            "current_frame_index": 4,
            "total_frames": 4,
            "loop_count": 0,
            "error_code": "",
            "detail": "recorded video reached EOF",
        },
    }

    runner._handle_line("EVT " + json.dumps(event))
    runner._finalize_run_output(status="succeeded", exit_code=0)

    manifest = json.loads(output.manifest_path.read_text(encoding="utf-8"))
    assert manifest["event_count"] == 1
    assert manifest["events"][0]["type"] == "gui.source_status"
    assert manifest["events"][0]["payload"]["state"] == "eof"


def test_runner_accepts_first_valid_event_once_and_counts_only_accepted_envelopes(
    tmp_path, monkeypatch, caplog
):
    runner, output = _running_gui_script(tmp_path)
    monkeypatch.setattr(runner_module, "MAX_ACCEPTED_GUI_EVENTS", 2)
    actions = []
    runner.action_event.connect(actions.append)
    first = {
        "version": 1,
        "session_id": runner._active_gui_session_id,
        "run_id": runner._active_run_id,
        "seq": 1,
        "type": "gui.step",
        "payload": {"message": "started"},
    }

    def send(event):
        runner._handle_line("EVT " + json.dumps(event))

    send({"type": "step", "run_id": "previous"})
    for field in first:
        send({k: v for k, v in first.items() if k != field})
    for change in (
        {"session_id": "other"},
        {"run_id": "previous"},
        {"version": 1.5},
        {"type": "step"},
        {"seq": False},
        {"payload": {"message": "x" * MAX_GUI_EVENT_BYTES}},
    ):
        send(first | change)
    assert (runner._gui_event_sequence, runner._accepted_gui_events) == (0, 0)
    send(first)
    send(first)
    third = first | {"seq": 3, "payload": {"message": "done"}}
    send(third)
    assert "GUI event gap: expected=2 actual=3" in caplog.text
    send(first | {"seq": 4})
    assert (runner._gui_event_sequence, runner._accepted_gui_events) == (3, 2)
    assert actions == ["started", "done"]
    runner._finalize_run_output(status="succeeded", exit_code=0)
    manifest = json.loads(output.manifest_path.read_text(encoding="utf-8"))
    assert manifest["event_count"] == 2
    assert manifest["events"] == [first, third]


def test_runner_restricts_screen_and_template_paths(tmp_path, monkeypatch, capsys):
    runner, output = _running_gui_script(tmp_path)
    monkeypatch.setenv("AM_GUI_SESSION_ID", runner._active_gui_session_id)
    monkeypatch.setenv("AM_GUI_RUN_ID", runner._active_run_id)
    frame = output.artifacts_dir / "frame.png"
    template = tmp_path / "scripts" / "template.png"
    outside = tmp_path / "outside.png"
    for path in (frame, template, outside):
        Image.new("RGB", (4, 4)).save(path)
    runner._handle_line("EVT " + json.dumps({"type": "screen", "path": str(outside)}))
    core.emit_screen("bad\x00path")
    core.emit_screen(str(template))
    core.emit_screen(str(frame))
    core.emit_template("../outside.png")
    core.emit_template("template.png")
    for line in capsys.readouterr().out.splitlines():
        runner._handle_line(line)
    runner._finalize_run_output(status="succeeded", exit_code=0)
    manifest = json.loads(output.manifest_path.read_text(encoding="utf-8"))
    screen, preview = manifest["events"]
    assert screen["payload"]["artifact_ref"] == "artifacts/frame.png"
    assert preview["payload"]["script_file_ref"] == "template.png"


def test_emitter_requires_both_ids_and_numbers_only_valid_events(monkeypatch, capsys):
    monkeypatch.setenv("AM_THRESHOLD", "0.9")
    monkeypatch.delenv("AM_GUI_SESSION_ID", raising=False)
    monkeypatch.delenv("AM_GUI_RUN_ID", raising=False)
    core.emit_step("standalone")
    monkeypatch.setenv("AM_GUI_RUN_ID", "run-one")
    core.emit_step("no session")
    monkeypatch.setenv("AM_GUI_SESSION_ID", "session")
    core.emit_step("x" * MAX_GUI_EVENT_BYTES)
    core.emit_step("start")
    core.emit_progress(1, 2)
    monkeypatch.setenv("AM_GUI_RUN_ID", "run-two")
    core.emit_text_search("next")
    events = [
        json.loads(line.removeprefix("EVT "))
        for line in capsys.readouterr().out.splitlines()
    ]
    assert [(e["run_id"], e["seq"], e["type"]) for e in events] == [
        ("run-one", 1, "gui.step"),
        ("run-one", 2, "gui.progress"),
        ("run-two", 1, "gui.text_search"),
    ]


def test_automation_runner_stop_emits_one_terminal_result(
    monkeypatch,
    tmp_path,
    qt_application,
):
    script = tmp_path / "long_running.py"
    script.write_text(
        "import json, os, subprocess, sys, time\n"
        "print('EVT ' + json.dumps({"
        "'version': 1, "
        "'session_id': os.environ['AM_GUI_SESSION_ID'], "
        "'run_id': os.environ['AM_GUI_RUN_ID'], "
        "'seq': 1, "
        "'type': 'gui.step', "
        "'payload': {'message': 'child started'}"
        "}), flush=True)\n"
        "child = subprocess.Popen("
        "[sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "print(f'child_pid={child.pid}', flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    monkeypatch.setattr(runner, "_resolve_python_command", lambda: [sys.executable])
    running = threading.Event()
    terminal = threading.Event()
    child_started = threading.Event()
    child_pid = []
    actions = []
    states: list[str] = []
    results: list[bool] = []

    def on_state(state):
        states.append(state)
        if state == "running":
            running.set()
        if state in {"stopped", "finished", "error"}:
            terminal.set()

    runner.state_changed.connect(on_state)
    runner.finished.connect(lambda ok: results.append(ok))

    def on_log(message):
        if message.startswith("child_pid="):
            child_pid.append(int(message.split("=", 1)[1]))
            child_started.set()

    runner.log_message.connect(on_log)
    runner.action_event.connect(actions.append)
    runner.start({})
    deadline = time.monotonic() + 10
    while not running.is_set() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert running.is_set()
    deadline = time.monotonic() + 10
    while not child_started.is_set() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert child_started.is_set()
    assert actions == ["child started"]

    assert runner.stop()
    assert runner.wait_for_finished(timeout=10)
    deadline = time.monotonic() + 5
    while not terminal.is_set() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert terminal.is_set()
    assert results == [False]
    assert states.count("stopped") == 1
    assert "error" not in states

    import psutil

    assert child_pid
    assert not psutil.pid_exists(child_pid[0])
    manifest_path = runner.current_manifest_path
    assert manifest_path is not None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["json_role"] == "gui_automation_run_manifest"
    assert manifest["status"] == "stopped"
    assert manifest["termination_mode"] == "forced_process_tree"
    assert manifest["run_id"].startswith("gui-run-")
    assert manifest["event_count"] == 1
    assert manifest["events"][0]["type"] == "gui.step"


def test_automation_runner_cooperative_stop_interrupts_inflight_capture(
    monkeypatch,
    tmp_path,
    qt_application,
):
    script = tmp_path / "cooperative.py"
    script.write_text(
        "import json, os, threading, time\n"
        "from pathlib import Path\n"
        "from screph_input.actuation "
        "import ActuationMode\n"
        "from automation_runtime.manager_gui.gui_automation.core "
        "import GuiBotController\n"
        "from screph_input.session "
        "import GuiAutomationCancelled\n"
        "class Source:\n"
        "    def __init__(self):\n"
        "        self.closed = False\n"
        "        self.release = threading.Event()\n"
        "    def capture_screen_numpy(self, region=None):\n"
        "        print('capture_started', flush=True)\n"
        "        self.release.wait(30)\n"
        "        return None\n"
        "    def close(self):\n"
        "        self.closed = True\n"
        "        self.release.set()\n"
        "class Actuator:\n"
        "    mode = ActuationMode.RECORD\n"
        "    def __init__(self): self.closed = False\n"
        "    def close(self): self.closed = True\n"
        "source, actuator = Source(), Actuator()\n"
        "bot = GuiBotController({'autoload_templates': False}, "
        "screen_capture=source, actuator=actuator)\n"
        "print('cooperative_ready', flush=True)\n"
        "try:\n"
        "    bot.capture_frame()\n"
        "except GuiAutomationCancelled:\n"
        "    deadline = time.monotonic() + 1\n"
        "    prefix = 'gui-automation-stop-'\n"
        "    while any(t.name.startswith(prefix) for t in threading.enumerate()) "
        "and time.monotonic() < deadline:\n"
        "        time.sleep(0.01)\n"
        "    marker = Path(os.environ['AM_GUI_OUTPUT_DIR']) / 'cleanup.json'\n"
        "    marker.write_text(json.dumps({"
        "'source_closed': source.closed, "
        "'actuator_closed': actuator.closed, "
        "'recognizer_closed': bot._template_recognizer._closed, "
        "'monitor_threads': [t.name for t in threading.enumerate() "
        "if t.name.startswith(prefix)]"
        "}), encoding='utf-8')\n"
        "    print('cooperative_cleanup', flush=True)\n",
        encoding="utf-8",
    )
    runner = ScriptRunner(script, run_output_root=tmp_path / "runs")
    monkeypatch.setattr(runner, "_resolve_python_command", lambda: [sys.executable])
    ready = threading.Event()
    capture_started = threading.Event()
    states: list[str] = []

    def on_log(message):
        if message == "cooperative_ready":
            ready.set()
        elif message == "capture_started":
            capture_started.set()

    runner.log_message.connect(on_log)
    runner.state_changed.connect(states.append)

    runner.start({})
    deadline = time.monotonic() + 10
    while not ready.is_set() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert ready.is_set()
    deadline = time.monotonic() + 10
    while not capture_started.is_set() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert capture_started.is_set()

    stop_started = time.monotonic()
    assert runner.stop()
    assert runner.wait_for_finished(timeout=10)
    stop_elapsed = time.monotonic() - stop_started
    QCoreApplication.processEvents()

    output_dir = runner.current_output_dir
    assert output_dir is not None
    cleanup = json.loads(
        (output_dir / "artifacts" / "cleanup.json").read_text(encoding="utf-8")
    )
    assert cleanup == {
        "source_closed": True,
        "actuator_closed": True,
        "recognizer_closed": True,
        "monitor_threads": [],
    }
    assert stop_elapsed < 1.5
    assert runner.current_stop_mode == "cooperative"
    manifest = json.loads(runner.current_manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "stopped"
    assert manifest["termination_mode"] == "cooperative"
    assert "stopped" in states
    assert "error" not in states


def test_automation_window_close_stops_and_waits_for_runner(qt_application):

    class FakeRunner:
        def __init__(self):
            self.calls = []

        def is_running(self):
            return True

        def stop(self):
            self.calls.append("stop")
            return True

        def wait_for_finished(self, timeout):
            self.calls.append(("wait", timeout))
            return True

    window = AutomationManagerWindow.__new__(AutomationManagerWindow)
    QMainWindow.__init__(window)
    runner = FakeRunner()
    window.runner = runner
    event = QCloseEvent()

    window.closeEvent(event)

    assert runner.calls == ["stop", ("wait", 5.0)]
    assert event.isAccepted()
