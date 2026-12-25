"""Helpers that keep scroll-area content from being compressed by Qt layouts."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, QTimer, Slot
from PySide6.QtWidgets import QLayout, QScrollArea, QWidget
from shiboken6 import isValid

_LAYOUT_CHANGE_EVENTS = {
    QEvent.Type.ChildAdded,
    QEvent.Type.ChildRemoved,
    QEvent.Type.LayoutRequest,
    QEvent.Type.Polish,
    QEvent.Type.Show,
}


def scroll_content_size_hint(widget: QWidget | None) -> QSize:
    if widget is None or not isValid(widget):
        return QSize(0, 0)
    raw_layout = getattr(widget, "layout", None)
    if callable(raw_layout):
        layout = raw_layout()
    elif isinstance(raw_layout, QLayout):
        layout = raw_layout
    else:
        layout = None
    layout_hint = layout.sizeHint() if layout is not None else QSize(0, 0)
    hint = widget.sizeHint()
    min_hint = widget.minimumSizeHint()
    return QSize(
        max(hint.width(), min_hint.width(), layout_hint.width()),
        max(hint.height(), min_hint.height(), layout_hint.height()),
    )


def refresh_scroll_area_content_size(
    widget: QWidget | None,
    *,
    preserve_vertical: bool = True,
    preserve_horizontal: bool = False,
    fixed_width: int | None = None,
    fixed_height: int | None = None,
) -> QSize:
    hint = scroll_content_size_hint(widget)
    if widget is None or not isValid(widget):
        return hint
    if fixed_width is not None:
        widget.setFixedWidth(int(fixed_width))
    elif preserve_horizontal:
        widget.setMinimumWidth(hint.width())
    if fixed_height is not None:
        widget.setFixedHeight(int(fixed_height))
    elif preserve_vertical:
        widget.setMinimumHeight(hint.height())
    widget.updateGeometry()
    return hint


class _ScrollAreaContentGuard(QObject):
    def __init__(
        self,
        scroll_area: QScrollArea,
        content: QWidget,
        *,
        preserve_vertical: bool,
        preserve_horizontal: bool,
        fixed_width: int | None,
        fixed_height: int | None,
    ) -> None:
        super().__init__(scroll_area)
        self._scroll_area = scroll_area
        self._content = content
        self._preserve_vertical = bool(preserve_vertical)
        self._preserve_horizontal = bool(preserve_horizontal)
        self._fixed_width = fixed_width
        self._fixed_height = fixed_height
        self._pending = False
        content.destroyed.connect(self.detach)

    @Slot()
    def detach(self) -> None:
        # QObject destruction can reach this slot while cyclic GC has already
        # cleared the Python wrapper's attributes. It is already detached then.
        content = getattr(self, "_content", None)
        if content is None:
            return
        self._content = None
        if content is not None and isValid(content):
            content.removeEventFilter(self)
        self._pending = False

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API name
        content = getattr(self, "_content", None)
        if (
            content is not None
            and watched is content
            # PySide can pass a foreign Qt wrapper here during model churn.
            # Its native type() must not be called as though it were a QEvent.
            and isinstance(event, QEvent)
            and event.type() in _LAYOUT_CHANGE_EVENTS
        ):
            self.schedule_refresh()
        return False

    def schedule_refresh(self) -> None:
        if self._pending or self._content is None:
            return
        self._pending = True
        QTimer.singleShot(0, self, self.refresh)

    @Slot()
    def refresh(self) -> None:
        self._pending = False
        content = getattr(self, "_content", None)
        if content is None or not isValid(content):
            return
        refresh_scroll_area_content_size(
            content,
            preserve_vertical=self._preserve_vertical,
            preserve_horizontal=self._preserve_horizontal,
            fixed_width=self._fixed_width,
            fixed_height=self._fixed_height,
        )
        scroll_area = getattr(self, "_scroll_area", None)
        if scroll_area is not None and isValid(scroll_area):
            scroll_area.updateGeometry()


def install_scroll_area_content_guard(
    scroll_area: QScrollArea,
    content: QWidget | None = None,
    *,
    preserve_vertical: bool = True,
    preserve_horizontal: bool = False,
    fixed_width: int | None = None,
    fixed_height: int | None = None,
) -> QObject | None:
    widget = content or scroll_area.widget()
    if widget is None:
        return None
    old_guard = getattr(scroll_area, "_screph_scroll_content_guard", None)
    if old_guard is not None and isValid(old_guard):
        old_guard.detach()
        old_guard.deleteLater()
    guard = _ScrollAreaContentGuard(
        scroll_area,
        widget,
        preserve_vertical=preserve_vertical,
        preserve_horizontal=preserve_horizontal,
        fixed_width=fixed_width,
        fixed_height=fixed_height,
    )
    widget.installEventFilter(guard)
    setattr(scroll_area, "_screph_scroll_content_guard", guard)
    guard.refresh()
    return guard
