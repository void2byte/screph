"""Reusable client/controller for a live Screph test session."""

from __future__ import annotations

from pathlib import Path
import codecs
import sys
from time import monotonic
from uuid import uuid4

import psutil
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from .contracts import MAX_RESPONSE_MESSAGE_BYTES, decode_message, encode_message
from .plans import RunPlan

# A cold source checkout can spend more than 30 seconds importing the complete
# Qt and ML composition before it creates the local Test Lab server.  Keep the
# connection deadline separate from per-scenario and batch execution limits.
CONNECT_TIMEOUT_MS = 60_000
# Closing Selector writes its final canonical project and image artifacts.
# With detailed diagnostics, that legitimate save can itself exceed 5 seconds.
SHUTDOWN_GRACE_MS = 30_000
# Qt's own offscreen screen is 800x800: it cuts long menus and the panels of the real window.
# Relative to the working directory of the process, since Qt splits the value at every colon.
OFFSCREEN_SCREEN = "application_test_lab/offscreen_screen.json"


def _platform_with_screen(platform: str, root: Path) -> str:
    if platform == "offscreen" and (root / OFFSCREEN_SCREEN).is_file():
        return f"offscreen:configfile={OFFSCREEN_SCREEN}"
    return platform


class TestSessionClient(QObject):
    connected = Signal(object)
    disconnected = Signal()
    catalog_received = Signal(object)
    event_received = Signal(object)
    response_received = Signal(object)
    error_received = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.socket = QLocalSocket(self)
        self.socket.connected.connect(self._connected)
        self.socket.disconnected.connect(self._disconnected)
        self.socket.readyRead.connect(self._read)
        self.socket.errorOccurred.connect(self._socket_error)
        self._buffer = bytearray()
        self._hello: dict | None = None
        self._pending: dict[str, str] = {}

    @property
    def is_connected(self) -> bool:
        return self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState

    def connect_to(self, server_name: str) -> None:
        if self.is_connected:
            return
        if self.socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            self.socket.abort()
        self.socket.connectToServer(str(server_name))

    def disconnect(self) -> None:
        self.socket.disconnectFromServer()

    def request(self, command: str, **payload: object) -> str:
        if not self.is_connected:
            raise RuntimeError("Application test session is not connected")
        request_id = uuid4().hex
        self._pending[request_id] = str(command)
        self.socket.write(
            encode_message(
                {"request_id": request_id, "command": str(command), **payload}
            )
        )
        self.socket.flush()
        return request_id

    def _connected(self) -> None:
        self._buffer.clear()

    def _disconnected(self) -> None:
        self._buffer.clear()
        self._hello = None
        self._pending.clear()
        self.disconnected.emit()

    def _read(self) -> None:
        self._buffer.extend(bytes(self.socket.readAll()))
        while b"\n" in self._buffer:
            line, _, remainder = self._buffer.partition(b"\n")
            self._buffer = bytearray(remainder)
            if not line:
                continue
            try:
                self._dispatch(decode_message(bytes(line), max_bytes=MAX_RESPONSE_MESSAGE_BYTES))
            except Exception as error:
                self.error_received.emit(str(error))
        if len(self._buffer) > MAX_RESPONSE_MESSAGE_BYTES:
            self._buffer.clear()
            self.socket.abort()
            self.error_received.emit("Application test response exceeded 16 MiB")

    def _dispatch(self, document: dict) -> None:
        message_type = str(document.get("type") or "")
        if message_type == "hello":
            self._hello = document
            self.connected.emit(document)
            return
        if message_type == "event":
            self.event_received.emit(document)
            return
        if message_type == "response":
            request_id = str(document.get("request_id") or "")
            command = self._pending.pop(request_id, "")
            if not bool(document.get("ok", False)):
                self.error_received.emit(str(document.get("error") or "Unknown error"))
                return
            result = document.get("result")
            response = {
                "request_id": request_id,
                "command": command,
                "result": result if isinstance(result, dict) else {},
            }
            self.response_received.emit(response)
            if command == "catalog":
                self.catalog_received.emit(response["result"])
            return
        if message_type == "error":
            self.error_received.emit(str(document.get("error") or "Session error"))
            return
        raise ValueError(f"Unknown application test response type: {message_type}")

    def _socket_error(self, _error) -> None:
        # Server-not-found is normal while a freshly launched main.py is starting.
        if self.socket.error() == QLocalSocket.LocalSocketError.ServerNotFoundError:
            return
        self.error_received.emit(self.socket.errorString())


class ManagedScrephTestSession(QObject):
    state_changed = Signal(str, str)
    process_output = Signal(str, str)
    connected = Signal(object)
    catalog_received = Signal(object)
    event_received = Signal(object)
    error_received = Signal(str)
    process_finished = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.process.started.connect(self._process_started)
        self.process.readyReadStandardOutput.connect(
            lambda: self._read_process_channel("stdout")
        )
        self.process.readyReadStandardError.connect(
            lambda: self._read_process_channel("stderr")
        )
        self.process.errorOccurred.connect(self._process_error)
        self.process.finished.connect(self._process_finished)
        self.client = TestSessionClient(self)
        self.client.connected.connect(self._connected)
        self.client.catalog_received.connect(self.catalog_received)
        self.client.event_received.connect(self.event_received)
        self.client.error_received.connect(self.error_received)
        self._connect_timer = QTimer(self)
        self._connect_timer.setInterval(250)
        self._connect_timer.timeout.connect(self._try_connect)
        self._connect_deadline = QTimer(self)
        self._connect_deadline.setSingleShot(True)
        self.set_connect_timeout_multiplier(1)
        self._connect_deadline.timeout.connect(self._connection_timed_out)
        self._shutdown_deadline = QTimer(self)
        self._shutdown_deadline.setSingleShot(True)
        self._shutdown_deadline.setInterval(SHUTDOWN_GRACE_MS)
        self._shutdown_deadline.timeout.connect(self._force_stop)
        self.server_name = ""
        self.workspace_root: Path | None = None
        self._finished_reported = False
        self._terminating = False
        self.shutdown_diagnostics = {}
        self._shutdown_requested_at = None
        self._managed_pid = 0
        self._output_decoders = {channel: codecs.getincrementaldecoder("utf-8")(errors="replace")
                                 for channel in ("stdout", "stderr")}

    @property
    def is_process_running(self) -> bool:
        return self.process.state() != QProcess.ProcessState.NotRunning

    def set_connect_timeout_multiplier(self, multiplier: int) -> None:
        """A run plan's time multiplier also covers the start: a loaded machine starts Screph slowly."""
        self._connect_deadline.setInterval(CONNECT_TIMEOUT_MS * multiplier)

    def launch(
        self,
        *,
        project_root: str | Path,
        config_root: str | Path,
        workspace_root: str | Path,
        python_executable: str | Path = sys.executable,
        platform: str = "",
        model_config_root: str | Path | None = None,
    ) -> None:
        if self.is_process_running:
            raise RuntimeError("A managed Screph test process is already running")
        root = Path(project_root).expanduser().resolve(strict=True)
        config = Path(config_root).expanduser().resolve()
        workspace = Path(workspace_root).expanduser().resolve()
        config.mkdir(parents=True, exist_ok=True)
        workspace.mkdir(parents=True, exist_ok=True)
        python = Path(python_executable).expanduser().resolve(strict=True)
        self.workspace_root = workspace
        self.server_name = f"screph-test-{uuid4().hex}"
        self._finished_reported = False
        self._terminating = False
        self.shutdown_diagnostics = {}
        self._shutdown_requested_at = None
        self._managed_pid = 0
        for decoder in self._output_decoders.values():
            decoder.reset()
        from .model_access import default_model_config_root
        model_source = Path(model_config_root or default_model_config_root()).resolve()
        if model_source == config or model_source.is_relative_to(config):
            raise ValueError("Test configuration must be separate from the account source")
        environment = QProcessEnvironment.systemEnvironment()
        from .narration_delivery import CACHE_ENV, cache_root
        environment.insert(CACHE_ENV, str(cache_root().resolve()))
        environment.insert("PYTHONUTF8", "1")
        environment.insert("SCREPH_TEST_MODEL_SOURCE", str(model_source))
        environment.insert("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "1")
        environment.insert("SCREPH_CHATGPT_ACCOUNT_HOME", str(model_source / "llm/chatgpt/codex"))
        if platform:
            environment.insert("QT_QPA_PLATFORM", _platform_with_screen(str(platform), root))
        self.process.setProcessEnvironment(environment)
        self.process.setWorkingDirectory(str(root))
        from .runtime_commands import application_command
        command = application_command(root, python,
            [
                "--mode",
                "prod",
                "--config-dir",
                str(config),
                "--application-test-session",
                self.server_name,
                "--application-test-workspace",
                str(workspace),
                "--application-test-python",
                str(python),
            ]
        )
        self.process.setProgram(command[0])
        self.process.setArguments(command[1:])
        self.state_changed.emit("starting", self.tr("Запускаем отдельный процесс Screph…"))
        self.process.start()

    def run(self, plan: RunPlan) -> str:
        return self.client.request("run", plan=plan.validated().to_document())

    def cancel(self) -> None:
        if self.client.is_connected:
            self.client.request("cancel")

    def shutdown(self) -> None:
        if not self.is_process_running:
            return
        self._shutdown_requested_at = monotonic()
        self._lifecycle_event("managed_shutdown_requested", deadline_ms=SHUTDOWN_GRACE_MS)
        if self.client.is_connected:
            try:
                self.client.request("shutdown")
            except RuntimeError:
                self.terminate(reason="shutdown_request_failed")
            self.state_changed.emit(
                "stopping",
                self.tr("Screph завершает тестовую сессию…"),
            )
        else:
            self.terminate(reason="shutdown_without_connection")
            self.state_changed.emit("stopping", self.tr("Завершаем процесс Screph…"))
        self._shutdown_deadline.start()

    def _lifecycle_event(self, event, **fields):
        from .contracts import utc_now
        from .verification_log import bounded_json
        self.shutdown_diagnostics.update(fields, last_event=event, time=utc_now())
        if self._shutdown_requested_at is not None:
            self.shutdown_diagnostics['since_shutdown_s'] = round(monotonic() - self._shutdown_requested_at, 3)
        self.process_output.emit("stderr", "[demo-check] " + bounded_json(dict(event=event,
            process_id=self._managed_pid, **self.shutdown_diagnostics)) + "\n")

    def terminate(self, *, reason="explicit_terminate") -> None:
        if not self.is_process_running or self._terminating:
            return
        # Windows venv python.exe is a launcher: killing only the QProcess
        # can leave main.py and its workers alive. Snapshot process identities
        # before stopping descendants; psutil guards against PID reuse.
        self._terminating = True
        self._lifecycle_event("managed_process_terminated", forced=True, termination_reason=reason)
        try:
            descendants = psutil.Process(int(self.process.processId())).children(recursive=True)
        except psutil.NoSuchProcess:
            descendants = []
        except psutil.Error as error:
            self.error_received.emit(f"Cannot inspect managed process descendants: {error}")
            descendants = []
        for process in reversed(descendants):
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
            except psutil.Error as error:
                self.error_received.emit(f"Cannot stop managed child process {process.pid}: {error}")
        self.process.kill()

    def _force_stop(self) -> None:
        if self.is_process_running:
            self.error_received.emit(
                self.tr("Screph не завершился за отведённое время; процесс остановлен принудительно")
            )
            self.terminate(reason="shutdown_deadline")

    def _process_started(self) -> None:
        self._managed_pid = int(self.process.processId())
        self.state_changed.emit("connecting", self.tr("Screph запущен; подключаем Test Lab…"))
        self._connect_timer.start()
        self._connect_deadline.start()
        self._try_connect()

    def _process_error(self, error) -> None:
        self.error_received.emit(self.process.errorString())
        # Crashed is followed by finished(actual_exit_code). Reporting -1 here
        # wins the one-shot guard and loses Windows' native exception code.
        if error == QProcess.ProcessError.FailedToStart:
            self._connect_timer.stop()
            self._connect_deadline.stop()
            self._shutdown_deadline.stop()
            self.state_changed.emit("stopped", self.tr("Screph не удалось запустить"))
            self._emit_process_finished(-1)

    def _try_connect(self) -> None:
        if not self.is_process_running:
            self._connect_timer.stop()
            return
        if self.client.is_connected:
            self._connect_timer.stop()
            return
        self.client.connect_to(self.server_name)

    def _connected(self, hello: object) -> None:
        self._connect_timer.stop()
        self._connect_deadline.stop()
        self.state_changed.emit("ready", self.tr("Screph подключён и готов к тестам"))
        self.connected.emit(hello)
        self.client.request("catalog")

    def _connection_timed_out(self) -> None:
        if self.client.is_connected or not self.is_process_running:
            return
        self._connect_timer.stop()
        self.error_received.emit(
            self.tr("Test Lab не подключился к Screph за {seconds} с").format(seconds=self._connect_deadline.interval() // 1000)
        )
        self.state_changed.emit("stopping", self.tr("Останавливаем неподключившийся Screph…"))
        self.terminate(reason="connection_deadline")
        self._shutdown_deadline.start()

    def _read_process_channel(self, channel: str, *, final: bool = False) -> None:
        payload = (
            bytes(self.process.readAllStandardOutput())
            if channel == "stdout"
            else bytes(self.process.readAllStandardError())
        )
        text = self._output_decoders[channel].decode(payload, final=final)
        if text:
            self.process_output.emit(channel, text)

    def _process_finished(self, exit_code: int, _status) -> None:
        self._read_process_channel("stdout", final=True)
        self._read_process_channel("stderr", final=True)
        self._lifecycle_event("managed_process_exit", exit_code=int(exit_code),
                              exit_status=getattr(_status, "name", str(_status)))
        self._connect_timer.stop()
        self._connect_deadline.stop()
        self._shutdown_deadline.stop()
        self.client.disconnect()
        self.state_changed.emit("stopped", self.tr("Screph завершён · код {code}").format(code=int(exit_code)))
        self._emit_process_finished(int(exit_code))

    def _emit_process_finished(self, exit_code: int) -> None:
        if self._finished_reported:
            return
        self._finished_reported = True
        self.process_finished.emit(int(exit_code))


__all__ = [
    "CONNECT_TIMEOUT_MS",
    "SHUTDOWN_GRACE_MS",
    "ManagedScrephTestSession",
    "TestSessionClient",
]
