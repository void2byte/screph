from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget
from shiboken6 import isValid


class _VerticalResizeHandle(QFrame):
    def __init__(self, stage: "UserResizableStage") -> None:
        super().__init__(stage)
        self._stage = stage
        self._drag_origin_y: float | None = None
        self._drag_origin_height = 0
        self.setFrameShape(QFrame.Shape.HLine)
        self.setFrameShadow(QFrame.Shadow.Sunken)
        self.setFixedHeight(stage.HANDLE_HEIGHT)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Изменить высоту блока"))
        self.setToolTip(self.tr("Потяните для изменения высоты. Стрелки вверх/вниз — изменить, Home или двойной щелчок — сбросить."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = self.fontMetrics().lineSpacing()
            self._stage.set_content_height(self._stage.content_height() + (step if event.key() == Qt.Key.Key_Down else -step))
            event.accept()
        elif event.key() == Qt.Key.Key_Home:
            self._stage.reset_content_height()
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._drag_origin_y = event.globalPosition().y()
        self._drag_origin_height = self._stage.content_height()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_origin_y is None:
            super().mouseMoveEvent(event)
            return
        delta = round(event.globalPosition().y() - self._drag_origin_y)
        self._stage.set_content_height(self._drag_origin_height + delta)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            self._drag_origin_y is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._drag_origin_y = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._stage.reset_content_height()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class UserResizableStage(QWidget):
    """Independent vertically resizable page section for a scrollable layout."""

    HANDLE_HEIGHT = 8
    preferredHeightChanged = Signal(int)

    def __init__(
        self,
        content: QWidget,
        *,
        minimum_content_height: int,
        maximum_content_height: int,
        follow_content_minimum: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        minimum = int(minimum_content_height)
        maximum = int(maximum_content_height)
        if minimum <= 0:
            raise ValueError("minimum_content_height must be positive")
        if maximum < minimum:
            raise ValueError(
                "maximum_content_height must not be smaller than the minimum"
            )

        self._content = content
        self._minimum_content_height = minimum
        self._maximum_content_height = maximum
        self._required_content_height = minimum
        self._preferred_content_height = minimum
        self._follow_content_minimum = bool(follow_content_minimum)
        self._content_minimum_sync_pending = False

        # The layout extent follows the current user-selected height. It is
        # updated on every handle drag within the independent logical bounds.
        self.setFixedHeight(minimum + self.HANDLE_HEIGHT)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            # The layout must honor the height selected by this stage's drag
            # handle instead of distributing the delta to sibling stages.
            QSizePolicy.Policy.Fixed,
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        content.setParent(self)
        content.setMinimumHeight(minimum)
        content.setMaximumHeight(maximum)
        content.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(content, 1)

        self.resize_handle = _VerticalResizeHandle(self)
        layout.addWidget(self.resize_handle)

        if self._follow_content_minimum:
            content.installEventFilter(self)
            self._schedule_content_minimum_sync()

    def content_widget(self) -> QWidget:
        return self._content

    def content_height(self) -> int:
        return max(self._minimum_content_height, self._content.height())

    def minimum_content_height(self) -> int:
        return self._minimum_content_height

    def preferred_content_height(self) -> int:
        return self._preferred_content_height

    def maximum_content_height(self) -> int:
        return self._maximum_content_height

    def follows_content_minimum(self) -> bool:
        return self._follow_content_minimum

    def set_content_height(self, height: int) -> None:
        preferred = max(
            self._minimum_content_height,
            min(self._maximum_content_height, int(height)),
        )
        if preferred == self._preferred_content_height:
            return
        self._preferred_content_height = preferred
        self._apply_effective_height()
        self.preferredHeightChanged.emit(preferred)

    def set_required_content_height(self, height: int) -> None:
        required = max(self._minimum_content_height, int(height))
        if not self._follow_content_minimum:
            required = min(self._maximum_content_height, required)
        if required == self._required_content_height:
            return
        self._required_content_height = required
        self._apply_effective_height()

    def required_content_height(self) -> int:
        return self._required_content_height

    def _effective_content_height(self) -> int:
        return max(
            self._preferred_content_height,
            self._required_content_height,
        )

    def _apply_effective_height(self) -> None:
        effective = self._effective_content_height()
        if self._follow_content_minimum:
            self._content.setMaximumHeight(
                max(self._maximum_content_height, effective)
            )
        self.setFixedHeight(effective + self.HANDLE_HEIGHT)
        self.updateGeometry()
        ancestor = self.parentWidget()
        while ancestor is not None:
            layout = ancestor.layout()
            if layout is not None:
                layout.invalidate()
            ancestor.updateGeometry()
            ancestor = ancestor.parentWidget()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API name
        # PySide can deliver a reused/expired wrapper during native child
        # destruction. Calling a foreign virtual type() can crash before Python
        # can raise; reject it before any native event/owner dereference.
        if (not isinstance(event, QEvent) or not isValid(event)
                or not isinstance(watched, QObject) or not isValid(watched)
                or not isValid(self)):
            return False
        if watched is self._content and event.type() in {
            QEvent.Type.LayoutRequest,
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.ContentsRectChange,
        }:
            self._schedule_content_minimum_sync()
        return super().eventFilter(watched, event)

    def _schedule_content_minimum_sync(self) -> None:
        if not isValid(self) or not isValid(self._content):
            return
        if self._content_minimum_sync_pending:
            return
        self._content_minimum_sync_pending = True
        QTimer.singleShot(0, self, self._sync_content_minimum_height)

    def _sync_content_minimum_height(self) -> None:
        self._content_minimum_sync_pending = False
        if (not self._follow_content_minimum or not isValid(self)
                or not isValid(self._content)):
            return
        self.set_required_content_height(
            self._content.minimumSizeHint().height()
        )

    def reset_content_height(self) -> None:
        self.set_content_height(self._minimum_content_height)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API name
        hint = self._content.sizeHint()
        return QSize(
            hint.width(),
            self._effective_content_height() + self.HANDLE_HEIGHT,
        )
