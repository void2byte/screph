"""Looks for project files away from the window: a network drive may be silent for long."""

from __future__ import annotations

import os

from PySide6.QtCore import QRunnable, QThreadPool

from ui_common.worker_result import WorkerResult


class _FileLookup(QRunnable):
    def __init__(self, paths, result: WorkerResult) -> None:
        super().__init__()
        self._paths = tuple(paths)
        self._result = result

    def run(self) -> None:
        self._result.deliver({path: os.path.isfile(path) for path in self._paths})


def look_for_files(paths, slot) -> None:
    """Hand ``({path: found},)`` to ``slot`` in the GUI thread once every drive has answered."""
    QThreadPool.globalInstance().start(_FileLookup(paths, WorkerResult(slot)))
