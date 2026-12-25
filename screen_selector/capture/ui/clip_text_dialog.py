"""Name and description of a timeline clip."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout


class ClipTextDialog(QDialog):
    """Edits the text of a clip. The timeline owner stores it."""

    def __init__(self, label: str, description: str, parent=None):
        super().__init__(parent)
        self.setObjectName("clipTextDialog")
        self.setWindowTitle(self.tr("Название и описание клипа"))
        self.label_edit = QLineEdit(label, self)
        self.label_edit.setObjectName("clipLabelEdit")
        self.label_edit.setPlaceholderText(self.tr("Имя файла или папки"))
        self.description_edit = QPlainTextEdit(description, self)
        self.description_edit.setObjectName("clipDescriptionEdit")
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.setPlaceholderText(self.tr(
            "Что показано в клипе и что с ним сделать. Например: разметить окно входа, лишние кадры удалить."))
        hint = QLabel(self.tr("Описание видно в подсказке клипа на таймлайне и на карте проекта; его читает агент."), self)
        hint.setWordWrap(True)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.addRow(self.tr("&Название:"), self.label_edit)
        form.addRow(self.tr("&Описание для агента:"), self.description_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form, 1)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        self.description_edit.setFocus()

    def label(self) -> str:
        return self.label_edit.text().strip()

    def description(self) -> str:
        return self.description_edit.toPlainText().strip()
