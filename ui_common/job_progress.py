"""Shared presentation for cancellable background work; owns no job lifecycle."""

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QProgressDialog


def create_job_progress(label: str, *, parent=None, modal=False):
    dialog = QProgressDialog(
        label, QCoreApplication.translate("ProjectSaveFlowService", "Отмена"),
        0, 0, parent,
    )
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal if modal
                             else Qt.WindowModality.NonModal)
    dialog.setMinimumDuration(250)
    if not modal:
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    return dialog
