"""Keep transient CV edit state inside its managed demonstration owner."""
from PySide6.QtCore import QCoreApplication

from ..journeys.base import PrerequisiteUnavailable


class CVParameterDirtyScope:
    def __init__(self, panel):
        self.panel = panel
        self.original = bool(getattr(panel, "_params_dirty", False))
        if self.original and getattr(panel, "last_roi", None) is not None:
            raise PrerequisiteUnavailable(QCoreApplication.translate(
                "ApplicationTestLabCatalog",
                "До демонстрации сохраните или отмените изменения параметров текущей области обработки.",
            ))

    def restore(self):
        jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        if jobs is not None and jobs.is_running:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog",
                "Нельзя восстановить состояние параметров, пока работает обработка.",
            ))
        self.panel._params_dirty = self.original
