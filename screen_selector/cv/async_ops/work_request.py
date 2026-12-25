"""Plain auxiliary work admitted through the existing panel job owner."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True, slots=True)
class CVPanelWorkRequest:
    owner_id: str
    context_revision: str
    work: Callable
    revision_check: Callable
    live_preview: bool = False
    automatic: bool = False
    automatic_revision: int = -1
    force_save: bool = True
    persistence_admission: object = None
    on_discard: Callable | None = None
    operation: str = "save"
    # The processing this work performs, for the run journal; storage work has none.
    apply_request: object = None


def submit_panel_work(port, panel, work, callback, *, revision, revision_check, on_discard=None):
    owner = str(getattr(port, "owner_id", getattr(port, "_owner_id", "")))
    request = CVPanelWorkRequest(owner, revision, work, revision_check, on_discard=on_discard)
    return port.submit(request, callback)


def processing_label(request, *, scheduled=False):
    """Describe the admitted operation consistently for either job owner."""
    from PySide6.QtCore import QCoreApplication
    if isinstance(request, CVPanelWorkRequest):
        if request.operation == "graph_inspection":
            return QCoreApplication.translate("CVApplyJobCoordinator", "Проверка выбранного выхода схемы…")
        if request.operation == "frame_trial":
            return QCoreApplication.translate("CVApplyJobCoordinator", "Проверка выбранных кадров…")
        if request.operation == "trial_storage":
            return QCoreApplication.translate("CVApplyJobCoordinator", "Материалы проверки…")
        return QCoreApplication.translate("CVApplyJobCoordinator", "Сохранение обработки…")
    if request.persistence_admission is not None:
        return QCoreApplication.translate("CVApplyJobCoordinator", "Применение и сохранение обработки…")
    if scheduled:
        return QCoreApplication.translate("CVPanelScheduledJobPort", "CV processing...")
    return QCoreApplication.translate("CVApplyJobCoordinator", "CV обработка...")
