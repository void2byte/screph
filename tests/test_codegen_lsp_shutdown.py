"""Isolated last-window shutdown with a real, offline Qt child process."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


_SERVER = r'''
import json
import signal
import sys
import time

mode, ledger = sys.argv[1:]
if mode in {"hung", "initializing"} and hasattr(signal, "SIGTERM"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

def record(method):
    with open(ledger, "a", encoding="utf-8") as stream:
        stream.write(method + "\n")

def respond(request, result):
    body = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    sys.stdout.buffer.flush()

while True:
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        if line == b"\r\n":
            break
        name, value = line.decode().split(":", 1)
        headers[name.lower()] = value.strip()
    request = json.loads(sys.stdin.buffer.read(int(headers["content-length"])))
    method = request.get("method", "")
    record(method)
    if method == "initialize" and mode != "initializing":
        respond(request, {"capabilities": {}})
    elif method == "shutdown" and mode in {"normal", "exit_hung", "teardown_error", "callback_error"}:
        time.sleep(0.15)
        respond(request, None)
    elif method == "exit" and mode in {"normal", "teardown_error", "callback_error"}:
        sys.exit(0)
    elif method == "exit" and mode == "exit_hung":
        while True:
            time.sleep(60)
    elif method == "shutdown" and mode == "malformed":
        sys.stdout.buffer.write(b"Content-Length: invalid\r\n\r\n{}")
        sys.stdout.buffer.flush()
'''


_WINDOW = r'''
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
from shiboken6 import isValid

from ide_interaction.codegen.editor_host.external_lsp import ExternalLspProvider, MonacoExternalLspController
from ide_interaction.codegen.editor_host.monaco_bridge import MonacoBridgeEvent
from ide_interaction.codegen.gui.codegen_window import CodegenWindow
from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
from ide_interaction.codegen.gui.editor_session_controller import CodegenEditorSessionController
from ide_interaction.codegen.editor_host.monaco_host import MonacoEditorHost

server, mode, ledger, workspace = sys.argv[1:]
app = QApplication([])
ticks, finished, errors, close_calls, close_acknowledgements = [], [], [], [], []
started = [None]

class Editor:
    def dispatch_command(self, command):
        pass

class Widget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.chat_voice_controller = SimpleNamespace(close=lambda: None)
        self.editor_session_controller = None
        self._file_runner_manager = SimpleNamespace(shutdown_active=lambda: None)
        self._refresh_runtime_controls = lambda: None
        self._task_controller = None
        self._tasks = SimpleNamespace(stop_all=lambda **kwargs: None)
        self.debug_controller = SimpleNamespace(close=lambda done: done())
        self._status_worker = None
        self.agent_chat_controller = SimpleNamespace(release_worker_if_idle=lambda: None)
        self._history = SimpleNamespace(cancel_pending=lambda: None)
        if mode == "teardown_error":
            self.terminal_panel = SimpleNamespace(shutdown=lambda: (_ for _ in ()).throw(RuntimeError("offline teardown failure")))

    def request_close(self, done):
        done(True)

    def has_open_documents(self):
        return False

    def stop_background_tasks(self, *, done=None):
        close_calls.append(True)
        CodegenWidget.stop_background_tasks(self, done=done)

class Window(CodegenWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self._closing_for_external_shutdown = False
        self._close_pending = False
        self._close_approved = False
        self._background_stop_pending = False
        self._background_stop_complete = False
        self._flow_smoke_tempdir = None
        self._workspace_layout_initialized = True  # This widget has no splitter state to restore.
        self.codegen_widget = Widget(self)
        self.setCentralWidget(self.codegen_widget)

window = Window()
provider = ExternalLspProvider("offline", "offline", ("python",), ("completion",),
                               (sys.executable, "-u", server, mode, ledger))
controller = MonacoExternalLspController(editor=Editor(), providers=(provider,),
                                         workspace_root=Path(workspace), parent=window)
host = SimpleNamespace(selection_captures=SimpleNamespace(abandon=lambda: None), _external_lsp=controller)
host.close_language_services = lambda **kwargs: MonacoEditorHost.close_language_services(host, **kwargs)
session = SimpleNamespace(host=host, cancel_pending=lambda: None)
session.close_language_services = lambda **kwargs: CodegenEditorSessionController.close_language_services(session, **kwargs)
window.codegen_widget.editor_session_controller = session
window.show()
controller.handle_bridge_event(MonacoBridgeEvent("snapshot", {
    "uri": (Path(workspace) / "demo.py").as_uri(), "language": "python",
    "text": "value = 1", "version": 1,
}))
transport = controller._transports["offline"]
transport._process.finished.connect(lambda code, status: finished.append([code, status.name]))
transport.error_received.connect(errors.append)

def begin_close():
    started[0] = time.monotonic()
    window.close()
    QTimer.singleShot(30, window.close)
    def repeat_transport_close():
        if mode == "callback_error":
            transport.close(done=lambda: (_ for _ in ()).throw(RuntimeError("offline callback failure")))
        transport.close(done=lambda: close_acknowledgements.append("first"))
        transport.close(done=lambda: close_acknowledgements.append("second"))
    if mode not in {"initializing", "malformed"}:
        QTimer.singleShot(30, repeat_transport_close)

def on_state(state):
    target = "initializing" if mode == "initializing" else "ready"
    if state == target and started[0] is None:
        QTimer.singleShot(0, begin_close)

transport.state_changed.connect(on_state)
# QProcess may emit started/initializing synchronously on Windows while the
# snapshot acquires its transport. Admit that current state as well as changes.
on_state(transport.state)
heartbeat = QTimer()
heartbeat.setInterval(10)
heartbeat.timeout.connect(lambda: ticks.append(time.monotonic()))
heartbeat.start()
watchdog = QTimer()
watchdog.setSingleShot(True)
watchdog.timeout.connect(app.quit)
watchdog.start(7000)
code = app.exec()
elapsed = time.monotonic() - started[0] if started[0] is not None else None
print("SHUTDOWN_RESULT=" + json.dumps({
    "code": code, "state": transport.state,
    "running": isValid(transport._process) and transport._process.state() != QProcess.ProcessState.NotRunning,
    "finished": finished, "errors": errors, "close_calls": len(close_calls),
    "close_acknowledgements": close_acknowledgements,
    "elapsed": elapsed, "max_tick_gap": max((b - a for a, b in zip(ticks, ticks[1:])), default=0),
    "watchdog": not watchdog.isActive(),
}), flush=True)
# Clean a reproduced pre-fix failure without leaving an orphan test child.
if isValid(transport._process) and transport._process.state() != QProcess.ProcessState.NotRunning:
    transport._process.kill()
    transport._process.waitForFinished(1000)
'''


@pytest.mark.parametrize("mode", ["normal", "hung", "initializing", "exit_hung", "malformed", "teardown_error", "callback_error"])
def test_last_codegen_window_waits_for_real_lsp_exit_without_blocking(tmp_path, mode):
    server = tmp_path / "offline_lsp.py"
    server.write_text(_SERVER, encoding="utf-8")
    ledger = tmp_path / "messages.txt"
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["SCREPH_CONFIG_DIR"] = str(tmp_path / "config")
    result = subprocess.run(
        [sys.executable, "-c", _WINDOW, str(server), mode, str(ledger), str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        timeout=12,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(next(
        line.partition("=")[2] for line in result.stdout.splitlines()
        if line.startswith("SHUTDOWN_RESULT=")
    ))
    assert report["watchdog"] is False, report
    assert report["running"] is False, report
    assert report["state"] == ("failed" if mode == "malformed" else "stopped"), report
    assert report["close_calls"] == 1, report
    assert len(report["finished"]) == 1, report
    assert report["max_tick_gap"] < 0.20, report
    assert "QProcess: Destroyed while process" not in result.stderr
    messages = ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
    if mode in {"normal", "teardown_error", "callback_error"}:
        assert report["close_acknowledgements"] == ["first", "second"], report
        assert messages.count("shutdown") == messages.count("exit") == 1
        assert report["finished"] == [[0, "NormalExit"]], report
        assert 0.1 < report["elapsed"] < 1.5, report
        assert report["errors"] == [], report
        if mode == "teardown_error":
            assert "Failed to stop Codegen terminal panel" in result.stderr
        elif mode == "callback_error":
            assert "Language-server close callback failed" in result.stderr
    else:
        assert report["finished"][0][1] == "CrashExit", report
        assert report["elapsed"] < 4.0, report
        if mode == "hung" and sys.platform != "win32":
            assert report["elapsed"] >= 2.0, report
            assert report["finished"][0][0] == 9, report  # SIGTERM was ignored; SIGKILL reaped the child.
