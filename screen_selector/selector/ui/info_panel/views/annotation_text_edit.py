"""Plain-text annotation field with actions inside its frame."""

from PySide6.QtCore import QEvent, QSize
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QHBoxLayout, QTextEdit, QWidget


class AnnotationTextEdit(QTextEdit):
    """Reserve a footer for actions so neither text nor its caret is obscured."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.action_footer = QWidget(self)
        self.action_footer.setObjectName("AnnotationInlineActions")
        self.action_footer.setAutoFillBackground(True)
        self.action_footer.setBackgroundRole(QPalette.ColorRole.Base)
        self.action_layout = QHBoxLayout(self.action_footer)
        self.action_layout.setContentsMargins(4, 2, 4, 4)
        self.action_layout.setSpacing(4)
        self.action_layout.addStretch(1)
        self.action_footer.installEventFilter(self)

    def add_action_button(self, button: QWidget) -> None:
        self.action_layout.addWidget(button)
        self._layout_actions()

    def minimumSizeHint(self) -> QSize:
        size = super().minimumSizeHint()
        if not hasattr(self, "action_footer"):
            return size
        # Keep at least two lines available even at the smallest saved height.
        text_height = self.fontMetrics().lineSpacing() * 2
        document_margin = int(self.document().documentMargin() * 2)
        return QSize(
            max(size.width(), self.action_footer.minimumSizeHint().width()),
            text_height + document_margin + self.action_footer.sizeHint().height()
            + self.frameWidth() * 2,
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_actions()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.action_footer and event.type() == QEvent.Type.LayoutRequest:
            self._layout_actions()
            self.updateGeometry()
        return super().eventFilter(watched, event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if hasattr(self, "action_footer") and event.type() in (
            QEvent.Type.FontChange, QEvent.Type.StyleChange,
        ):
            self._layout_actions()
            self.updateGeometry()

    def _layout_actions(self) -> None:
        height = self.action_footer.sizeHint().height()
        if self.viewportMargins().bottom() != height:
            self.setViewportMargins(0, 0, 0, height)
        viewport = self.viewport().geometry()
        self.action_footer.setGeometry(
            viewport.left(), viewport.bottom() + 1, viewport.width(), height,
        )
        self.action_footer.raise_()
