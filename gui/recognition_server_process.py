"""This computer's recognition server process, owned by the application.

One process per program: the settings tab starts and stops it, and the
application starts it at launch when the user enabled autostart (ADR-044).
The process reads its own settings; this owner only launches it, follows its
JSON event lines and stops it when the program quits. Pixels never pass here.
"""
import json
import logging
import os
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, Signal

from utils.runtime_detection import is_packaged_runtime

logger = logging.getLogger(__name__)
SOURCE_ROOT = Path(__file__).resolve().parents[1]
SERVER_MODULE = "automation_runtime.recognition_lan_server"
SERVER_ENTRY = "--internal-recognition-lan-server"


def helper_process(parent, module, packaged_entry, arguments):
    """Run the helper through the native binary or the source interpreter."""
    process = QProcess(parent)
    process.setProgram(sys.executable)
    if is_packaged_runtime(module_globals=globals()):
        process.setArguments([packaged_entry, *arguments])
        return process

    environment = QProcessEnvironment.systemEnvironment()
    environment.insert("PYTHONPATH", str(SOURCE_ROOT))
    process.setProcessEnvironment(environment)
    process.setWorkingDirectory(str(SOURCE_ROOT))
    process.setArguments(["-B", "-m", module, *arguments])
    return process


class RecognitionServerProcess(QObject):
    """States: ``stopped``, ``starting``, ``ready`` (with the server's own report), ``failed``."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = None
        self.state = ("stopped", {})

    def running(self) -> bool:
        return self._process is not None

    def start(self) -> None:
        if self._process is not None:
            return
        process = helper_process(self, SERVER_MODULE, SERVER_ENTRY, ["--parent-pid", str(os.getpid())])
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._on_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        self._set("starting", {})
        process.start()

    def stop(self) -> None:
        process = self._process
        if process is None:
            return
        self._process = None
        process.readyReadStandardOutput.disconnect(self._on_output)
        process.finished.disconnect(self._on_finished)
        process.errorOccurred.disconnect(self._on_error)
        process.kill()
        process.waitForFinished(3000)
        process.deleteLater()
        self._set("stopped", {})

    def _set(self, name, details):
        self.state = (name, details)
        self.changed.emit()

    def _on_output(self):
        if self._process is None:
            return
        state = self.state
        while self._process.canReadLine():
            line = bytes(self._process.readLine()).decode("utf-8", "replace").strip()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if type(event) is not dict:
                continue
            kind = event.get("event")
            if kind == "ready":
                state = ("ready", {**event, "served": 0})
            elif kind == "request" and state[0] == "ready":
                state = ("ready", {**state[1], "served": event.get("served", 0)})
            elif kind == "error":
                state = ("failed", {"error": str(event.get("error", ""))})
        self._set(*state)

    def _on_finished(self, _exit_code, _status):
        process, self._process = self._process, None
        if process is not None:
            process.deleteLater()
        self._set(*(self.state if self.state[0] == "failed" else ("stopped", {})))

    def _on_error(self, _error):
        if self._process is not None and self.state[0] == "starting":
            self._set("failed", {"error": ""})


_shared = None


def shared_recognition_server() -> RecognitionServerProcess:
    """The program's single server owner; the server stops when the program quits."""
    global _shared
    if _shared is None:
        application = QCoreApplication.instance()
        _shared = RecognitionServerProcess(application)
        if application is not None:
            application.aboutToQuit.connect(_shared.stop)
    return _shared


def autostart_recognition_server(settings_manager) -> bool:
    """Start the server at program launch when the user asked for it and it can start."""
    from screen_selector.cv.methods.text_ocr.settings_access import ocr_server_settings
    from screph_client.contracts import RecognitionConfigurationError, allowed_clients, lan_address
    from vision.ocr_lan_contracts import read_shared_key

    settings = ocr_server_settings(settings_manager)
    if not settings.autostart:
        return False
    try:
        lan_address(settings.bind_address)
        if not allowed_clients(settings.allowed_clients):
            raise RecognitionConfigurationError("no allowed client address")
        read_shared_key()
    except Exception as error:  # noqa: BLE001 - an unusable configuration is reported, never guessed
        logger.warning("Recognition server autostart skipped: %s: %s", type(error).__name__, error)
        return False
    shared_recognition_server().start()
    return True
