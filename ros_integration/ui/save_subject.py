"""Explicit default processing selection for a standalone ROS package."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout


class RosSaveSubjectDialog(QDialog):
    def __init__(self, options: tuple[tuple[str, str], ...], parent=None, *, previous=""):
        super().__init__(parent)
        self.setObjectName("rosSaveSubjectDialog")
        self.setWindowTitle(self.tr("Обработка в пакете ROS 2"))
        layout = QVBoxLayout(self)
        notice = QLabel(self.tr(
            "Выберите сохранённую обработку, которую узел будет запускать по умолчанию. "
            "Остальные проверенные схемы также войдут в пакет."
        ), self)
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.subject_combo = QComboBox(self)
        self.subject_combo.setObjectName("rosSaveSubjectId")
        self.subject_combo.setAccessibleName(self.tr("Сохранённая обработка ROS 2"))
        self.subject_combo.addItem(self.tr("Выберите обработку…"), None)
        for identity, label in options:
            self.subject_combo.addItem(label, identity)
            self.subject_combo.setItemData(self.subject_combo.count() - 1, identity, Qt.ItemDataRole.ToolTipRole)
        layout.addWidget(self.subject_combo)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.setObjectName("rosSaveSubjectButtons")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("rosSaveSubjectAccept")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.subject_combo.currentIndexChanged.connect(self._selection_changed)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if previous:
            index = self.subject_combo.findData(previous)
            if index > 0:
                self.subject_combo.setCurrentIndex(index)
        self.resize(640, self.sizeHint().height())

    def _selection_changed(self):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self.subject_combo.currentData()))

    @property
    def selected_subject_id(self) -> str:
        return str(self.subject_combo.currentData() or "")


def choose_saved_subject(options, *, parent=None, previous="") -> str | None:
    if len(options) == 1:
        return options[0][0]
    dialog = RosSaveSubjectDialog(tuple(options), parent, previous=previous)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.selected_subject_id or None
        return None
    finally:
        dialog.deleteLater()
