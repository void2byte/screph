"""The connection of external agents to this running Screph: its state and another start of a failed one."""

import logging

from PySide6.QtCore import QObject, QTimer, Signal

from runtime.qt_jobs import QtJobController
from utils.app_paths import get_runtime_file
from .bootstrap import ApplicationControl
from .discovery import create_application_directory

logger = logging.getLogger(__name__)


class ApplicationConnection(QObject):
    """``application.agent_control`` is the connection itself: it exists from the start of Screph.

    A closed one is never opened again, its successor has a new instance_id. What agents may do through it
    is another matter: ``access.set_connected_agents_access``.
    """

    changed = Signal()

    def __init__(self, application):
        super().__init__(application)
        self.application = application
        self.error = False
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._started)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._drain)

    @property
    def state(self) -> str:
        control = self.application.agent_control
        if control is None:
            return "disconnected"
        if control.closed.is_set():
            return "stopping"
        return "starting" if self.jobs.is_running else "available"

    @property
    def instance_id(self) -> str:
        """Empty while agents cannot connect."""
        return self.application.agent_control.instance_id if self.state == "available" else ""

    def enable(self) -> None:
        if self.state != "disconnected":
            return
        self.error = False
        try:
            control = self.application.agent_control = ApplicationControl(
                self.application, create_application_directory(get_runtime_file()), start_transport=False)
            self.jobs.start("start_application_mcp", lambda _request, _token: control.start_transport())
        except Exception:
            self._fail()
        self.changed.emit()

    def _started(self, result) -> None:
        if self.state != "available":
            return  # closed meanwhile
        try:
            if result.ok:
                self.application.agent_control.mark_ready()
                self.changed.emit()
                return
        except OSError:
            pass
        self._fail()

    def _fail(self) -> None:
        logger.warning("The connection of agents was not started", exc_info=True)
        self.error = True
        self.disable()

    def disable(self) -> None:
        control = self.application.agent_control
        if control is not None:
            control.close()
            self._timer.start()
        self.changed.emit()

    def _drain(self) -> None:
        control = self.application.agent_control
        if self.jobs.is_running or not control.cleanup_complete:
            return
        self._timer.stop()
        self.application.agent_control = None
        control.deleteLater()
        self.changed.emit()
