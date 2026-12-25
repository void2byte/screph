from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
)

from .comment_frames import (
    COMMENT_FRAME_COLOR_PRESETS,
    DEFAULT_COMMENT_FRAME_COLOR,
    DEFAULT_COMMENT_FRAME_HEIGHT,
    DEFAULT_COMMENT_FRAME_TITLE,
    DEFAULT_COMMENT_FRAME_WIDTH,
)


class CommentFrameDialog(QDialog):
    def __init__(
        self,
        parent=None,
        *,
        title: str = DEFAULT_COMMENT_FRAME_TITLE,
        comment: str = "",
        width: int = int(DEFAULT_COMMENT_FRAME_WIDTH),
        height: int = int(DEFAULT_COMMENT_FRAME_HEIGHT),
        color: str = DEFAULT_COMMENT_FRAME_COLOR,
    ):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Область комментария"))
        self.resize(420, 360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        layout.addLayout(form)

        self.title_edit = QLineEdit(self)
        title_text = str(title or DEFAULT_COMMENT_FRAME_TITLE)
        if title_text == DEFAULT_COMMENT_FRAME_TITLE:
            title_text = self.tr("Группа")
        self.title_edit.setText(title_text)
        form.addRow(self.tr("Заголовок"), self.title_edit)

        self.comment_edit = QPlainTextEdit(self)
        self.comment_edit.setPlainText(str(comment or ""))
        self.comment_edit.setPlaceholderText(
            self.tr("Краткая заметка для этой части графа обработки")
        )
        self.comment_edit.setMinimumHeight(120)
        form.addRow(self.tr("Комментарий"), self.comment_edit)

        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        self.width_spin = QSpinBox(self)
        self.width_spin.setRange(220, 2000)
        self.width_spin.setValue(max(int(width or DEFAULT_COMMENT_FRAME_WIDTH), 220))
        self.width_spin.setSuffix(" px")
        self.height_spin = QSpinBox(self)
        self.height_spin.setRange(140, 1400)
        self.height_spin.setValue(max(int(height or DEFAULT_COMMENT_FRAME_HEIGHT), 140))
        self.height_spin.setSuffix(" px")
        size_row.addWidget(self.width_spin)
        size_row.addWidget(self.height_spin)
        form.addRow(self.tr("Размер"), size_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        self.color_combo = QComboBox(self)
        selected_index = 0
        for index, (label, value) in enumerate(COMMENT_FRAME_COLOR_PRESETS):
            self.color_combo.addItem(
                QCoreApplication.translate("CommentFrameDialog", label), value
            )
            if str(value or "").lower() == str(color or DEFAULT_COMMENT_FRAME_COLOR).lower():
                selected_index = index
        self.color_combo.setCurrentIndex(selected_index)
        color_row.addWidget(self.color_combo, 1)

        self.color_preview = QLabel(self)
        self.color_preview.setFixedSize(42, 24)
        self.color_preview.setFrameShape(QFrame.Shape.StyledPanel)
        self.color_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        color_row.addWidget(self.color_preview)
        form.addRow(self.tr("Цвет"), color_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            Qt.Orientation.Horizontal,
            self,
        )
        layout.addWidget(buttons)

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.color_combo.currentIndexChanged.connect(self._refresh_color_preview)
        self._refresh_color_preview()

    def _refresh_color_preview(self) -> None:
        color = str(self.color_combo.currentData() or DEFAULT_COMMENT_FRAME_COLOR)
        self.color_preview.setText("")
        self.color_preview.setStyleSheet(
            "QLabel {"
            f" background: {color};"
            " border: 1px solid palette(mid);"
            " border-radius: 6px;"
            "}"
        )

    def get_result(self) -> tuple[str, str, tuple[float, float], str]:
        title = str(self.title_edit.text() or "").strip() or DEFAULT_COMMENT_FRAME_TITLE
        comment = str(self.comment_edit.toPlainText() or "").strip()
        size = (float(self.width_spin.value()), float(self.height_spin.value()))
        color = str(self.color_combo.currentData() or DEFAULT_COMMENT_FRAME_COLOR)
        return title, comment, size, color
