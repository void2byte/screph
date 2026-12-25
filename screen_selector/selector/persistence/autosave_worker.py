"""Autosave completion never calls a QObject from a retiring worker thread."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from threading import Event
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QTimer, Slot

logger = logging.getLogger(__name__)


@dataclass
class AutoSaveResult:
    ready: Event = field(default_factory=Event)
    ok: bool = False
    error: str | None = None


class AutoSaveWorker(QRunnable):
    """Only Python completion state crosses back from the pool."""

    def __init__(self, manager, path: str, snapshot: Any, generation: int,
                 result: AutoSaveResult, *, project_name: str):
        super().__init__()
        self.manager = manager
        self.path = path
        self.snapshot = snapshot
        self.generation = generation
        self.result = result
        self.project_name = project_name
        self.setAutoDelete(True)

    def run(self):
        try:
            self.result.ok = self.manager.save_annotations_from_snapshot(
                self.snapshot,
                self.path,
                project_name=self.project_name,
                expected_autosave_generation=self.generation,
            )
        except Exception as exc:
            self.result.error = str(exc)
            logger.exception("Selector autosave worker failed: %s", self.path)
        finally:
            self.result.ready.set()


class AutoSaveCompletion(QObject):
    """The application owns GUI delivery; the worker owns no signal sender."""

    def __init__(self, manager, path: str, result: AutoSaveResult, *, generation: int):
        application = QCoreApplication.instance()
        if application is None:
            raise RuntimeError("Selector autosave requires a Qt application")
        super().__init__(application)
        self._manager = manager
        self._path = path
        self._result = result
        self._generation = generation
        self._project_id = manager.current_project_id
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        application.aboutToQuit.connect(self._retire)

    def start(self):
        self._timer.start()

    def dispose(self):
        self._timer.stop()
        manager, self._manager = self._manager, None
        if manager is not None and manager._autosave_completion is self:
            manager._autosave_completion = None
            manager._autosave_running = False
        self.deleteLater()

    @Slot()
    def _retire(self):
        if self._manager is not None:
            self._manager.stop_auto_save()
        self.dispose()

    @Slot()
    def _poll(self):
        if not self._result.ready.is_set():
            return
        manager = self._manager
        registered = manager is not None and manager._autosave_completion is self
        current = (registered
                   and manager._autosave_generation == self._generation
                   and manager.current_project_id == self._project_id
                   and not manager.project_load_blocked)
        self.dispose()
        if current:
            if self._result.error is None:
                manager._on_autosave_finished(self._result.ok, self._path)
            else:
                manager._on_autosave_error(self._result.error)
        elif registered and not manager.project_load_blocked:
            # The worker belonged to a replaced document: its outcome is void,
            # but a save requested behind it for the current one is still owed.
            manager._on_autosave_superseded()
