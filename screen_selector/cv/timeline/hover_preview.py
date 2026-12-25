"""Read-only frame preview above the Capture-owned timeline."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

from .hover_preview_source import TimelineHoverPreviewSource


class TimelineFramePreview(QFrame):
    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        self.setObjectName("timelineFrameHoverPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        self.image_label = QLabel(self)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption = QLabel(self)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.image_label)
        layout.addWidget(self.caption)

    def present(self, frame: int, image: QImage | None, status: str,
                width: int, max_height: int) -> None:
        image_width = max(64, width - 18)
        ratio = image.height() / image.width() if image is not None else 9 / 16
        image_height = max(36, min(round(image_width * ratio), max_height - 48))
        self.image_label.setFixedSize(image_width, image_height)
        if image is None:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(status)
        else:
            self.image_label.setText("")
            ratio = self.devicePixelRatioF()
            pixmap = QPixmap.fromImage(image).scaled(
                self.image_label.size() * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(ratio)
            self.image_label.setPixmap(pixmap)
        caption = self.tr("Кадр {frame}").format(frame=frame + 1)
        self.caption.setText(caption)
        self.setAccessibleName(caption)
        self.setAccessibleDescription(status if image is None else caption)
        self.adjustSize()


class TimelineHoverPreview(QObject):
    """Debounce hover without changing playhead, selection or Canvas content."""

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._strip = owner.timeline_canvas
        self._closed = False
        self._enabled = bool(owner._settings.hover_popup_preview)
        self._frame: int | None = None
        self._pointer: QPoint | None = None
        self._image: QImage | None = None
        self._has_error = False
        self._request_size = QSize()
        self._width_provider: Callable[[], int] = lambda: 480
        self.popup = TimelineFramePreview(owner)
        self.source = TimelineHoverPreviewSource(
            owner.timeline_frame_source, owner.timeline_metrics_source, parent=self,
        )
        self.source.ready.connect(self._ready)
        self.source.failed.connect(self._failed)
        self.source.invalidated.connect(self.dismiss)
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(100)
        self._delay.timeout.connect(self._request)
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.timeout.connect(self._refresh_position)
        self._strip.installEventFilter(self)
        owner.installEventFilter(self)
        owner.zoom_level_changed.connect(self.refresh_position)
        owner.viewport_changed.connect(self.refresh_position)
        owner.frame_count_changed.connect(self.refresh_position)

    def set_width_provider(self, provider: Callable[[], int]) -> None:
        self._width_provider = provider
        self.refresh_position()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.dismiss()

    def refresh_position(self, *_args) -> None:
        if not self._closed and self._pointer is not None:
            self._refresh.start(0)

    def _refresh_position(self) -> None:
        if self._pointer is not None:
            self._hover(self._pointer)

    def _hover(self, global_position: QPoint) -> None:
        if self._closed or not self._enabled or not self._strip.isVisible():
            self.dismiss()
            return
        point = self._strip.mapFromGlobal(global_position)
        frame = self._strip.frame_at_position(point)
        if frame is None:
            self.dismiss()
            return
        self._pointer = QPoint(global_position)
        size = self._desired_size()
        if frame == self._frame and size == self._request_size:
            if self.popup.isVisible():
                self._position_popup()
            return
        self.source.cancel()
        self._frame = frame
        self._request_size = size
        self._image = None
        self._has_error = False
        if self.popup.isVisible():
            self._show()
        self._delay.start()

    def _screen_rect(self):
        screen = QGuiApplication.screenAt(self._pointer) if self._pointer is not None else None
        if screen is None:
            screen = self._strip.screen()
        return screen.availableGeometry()

    def _desired_size(self) -> QSize:
        screen = self._screen_rect()
        width = min(max(120, int(self._width_provider())), screen.width() - 16)
        return QSize(max(64, width - 18), max(36, min(600, screen.height() - 80)))

    def _request(self) -> None:
        if self._closed or not self._enabled or self._frame is None:
            return
        self._show()
        self.source.request(self._frame, self._request_size * self.popup.devicePixelRatioF())

    def _ready(self, frame: int, image: QImage) -> None:
        if not self._closed and frame == self._frame:
            self._image = image
            self._has_error = False
            self._show()

    def _failed(self, frame: int, _error: str) -> None:
        if not self._closed and frame == self._frame:
            self._image = None
            self._has_error = True
            self._show()

    def _show(self) -> None:
        if self._frame is None or not self._strip.isVisible():
            return
        status = self.tr("Превью кадра недоступно") if self._has_error else self.tr("Загрузка изображения…")
        self.popup.present(self._frame, self._image, status,
                           self._request_size.width() + 18,
                           self._request_size.height() + 48)
        self._position_popup()
        self.popup.show()

    def _position_popup(self) -> None:
        if self._pointer is None:
            return
        screen = self._screen_rect().adjusted(8, 8, -8, -8)
        x = self._pointer.x() - self.popup.width() // 2
        y = self._strip.mapToGlobal(QPoint(0, 0)).y() - self.popup.height() - 8
        x = max(screen.left(), min(x, screen.right() - self.popup.width() + 1))
        y = max(screen.top(), min(y, screen.bottom() - self.popup.height() + 1))
        self.popup.move(x, y)

    def dismiss(self) -> None:
        self._delay.stop()
        self._refresh.stop()
        self._frame = None
        self._pointer = None
        self._image = None
        self.source.cancel()
        self.popup.hide()

    def close(self) -> None:
        if self._closed:
            return
        self.dismiss()
        self._closed = True
        self.source.close()
        self._strip.removeEventFilter(self)
        self._owner.removeEventFilter(self)

    def eventFilter(self, watched, event):
        if getattr(self, "_closed", True):
            return False
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
            self.dismiss()
        elif kind == QEvent.Type.LanguageChange and self.popup.isVisible():
            self._show()
        elif watched is self._strip:
            if kind in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress):
                self.dismiss()
            elif kind == QEvent.Type.MouseMove:
                if event.buttons() == Qt.MouseButton.NoButton:
                    self._hover(event.globalPosition().toPoint())
            elif kind in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Wheel):
                self.refresh_position()
        elif kind in (QEvent.Type.Move, QEvent.Type.Resize):
            self.refresh_position()
        return False
