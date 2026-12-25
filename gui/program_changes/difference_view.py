"""Files of one change, line by line. Read-only plain text that follows the theme."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFontDatabase, QPalette, QSyntaxHighlighter, QTextCharFormat, QTextOption
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget

from ui_common.palette import mix_color

from .review import ChangeReview
from .texts import view_lines

_ADDED, _REMOVED = QColor("#4CAF50"), QColor("#f44336")


class _LineColors(QSyntaxHighlighter):
    """The sign at the start of a line keeps the meaning without colors."""

    def __init__(self, view: QPlainTextEdit) -> None:
        super().__init__(view.document())
        self._view = view

    def highlightBlock(self, text: str) -> None:
        palette, style = self._view.palette(), QTextCharFormat()
        if text[:1] in ("+", "-"):
            style.setBackground(mix_color(palette.color(QPalette.ColorRole.Base),
                                          _ADDED if text[0] == "+" else _REMOVED, 0.22))
        elif text.startswith("@@"):
            style.setForeground(palette.color(QPalette.ColorRole.PlaceholderText))
        else:
            return
        self.setFormat(0, len(text), style)


class DifferenceView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._review: ChangeReview | None = None
        self._texts: list[str] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.selector_label = QLabel(self)
        self.selector = QComboBox(self)
        self.selector.setObjectName("changeFileSelector")
        self.selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.selector.setMinimumContentsLength(16)
        self.selector.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.selector.setStyleSheet("QComboBox { max-width: 100000px; }")  # a path is longer than usual choices
        self.selector.currentIndexChanged.connect(self._show_part)
        self.selector_label.setBuddy(self.selector)
        row.addWidget(self.selector_label)
        row.addWidget(self.selector, 1)
        layout.addLayout(row)
        self.lines = QPlainTextEdit(self)
        self.lines.setObjectName("changeLines")
        self.lines.setReadOnly(True)
        self.lines.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.lines.setTabChangesFocus(True)
        self.lines.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        # Wrapped: code far to the right of the window would stay unseen.
        self.lines.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.lines.setMinimumHeight(self.lines.fontMetrics().lineSpacing() * 10)
        layout.addWidget(self.lines, 1)
        self._colors = _LineColors(self.lines)
        self.retranslate_ui()

    def show_review(self, review: ChangeReview) -> None:
        self._review = review
        self.selector.setCurrentIndex(0)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.selector_label.setText(self.tr("Что меняется:"))
        self.selector.setAccessibleName(self.tr("Файл или часть изменения"))
        self.lines.setAccessibleName(self.tr("Отличия от вашей программы"))
        if self._review is None:
            return
        parts = [(self.tr("{path} (новый файл)").format(path=item.path) if item.added else item.path,
                  item.lines or self.tr("Отличий нет: этот файл у вас уже такой."))
                 for item in self._review.files]
        if self._review.change.view:
            parts.append((self.tr("Вид окон"), "\n".join(view_lines(self._review.change))))
        index = max(0, self.selector.currentIndex())
        self.selector.blockSignals(True)
        self.selector.clear()
        self.selector.addItems([title for title, _text in parts])
        self._texts = [text for _title, text in parts]
        self.selector.setCurrentIndex(min(index, len(parts) - 1))
        self.selector.blockSignals(False)
        self._show_part(self.selector.currentIndex())

    def _show_part(self, index: int) -> None:
        text = self._texts[index] if 0 <= index < len(self._texts) else ""
        self.lines.setPlainText(text)
        self.selector.setToolTip(self.selector.currentText())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "_colors"):
            self._colors.rehighlight()
