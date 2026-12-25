"""Read-only, lifecycle-aware QWidget targets in the character's scene."""
from __future__ import annotations

import math
from weakref import ref

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsView, QWidget
from shiboken6 import isValid

from ..attention import TargetSnapshot
from .visibility import TargetVisibility


class WidgetTarget(QObject):
    """Observe a source without owning it; a lost binding never revives.

    Presentation sources must be fully visible and capturable. Pointing may
    opt out of capture restrictions, while retaining visibility and scene scope.
    An anchor receives a copied scene rectangle, never the source QWidget.
    A region resolves local snapshot bounds; capture and scene_rect retain the
    complete source widget bounds.
    """
    invalidated = Signal(str)
    geometryChanged = Signal()

    def __init__(self, widget: QWidget, view: QGraphicsView, *, anchor=None, region=None,
                 capture_required=True) -> None:
        if region is not None and not callable(region):
            raise TypeError("Widget region must be a local rectangle resolver")
        super().__init__(view if isinstance(view, QGraphicsView) and isValid(view) else None)
        self._widget = ref(widget) if isinstance(widget, QWidget) else lambda: None
        self._view = ref(view) if isinstance(view, QGraphicsView) else lambda: None
        self.identity = ("widget", id(widget))
        self.anchor = anchor
        self.region = region
        self.capture_required = capture_required
        self._unavailable = False
        self._closed = False
        self._observers = {}
        source = self.widget
        while source is not None:
            self._observe(source)
            if source.isWindow():
                break
            source = source.parentWidget()
        if self.view is not None:
            self._observe(self.view)

    @staticmethod
    def _live(reference):
        value = reference()
        return value if value is not None and isValid(value) else None

    @property
    def widget(self):
        return self._live(self._widget)

    @property
    def view(self):
        return self._live(self._view)

    def _observe(self, widget):
        key = id(widget)
        if key in self._observers:
            return
        callback = lambda *args, token=key: self._destroyed(token)
        self._observers[key] = (ref(widget), callback)
        widget.installEventFilter(self)
        widget.destroyed.connect(callback)

    def _destroyed(self, key):
        # Do not inspect the wrapper whose QObject is currently being destroyed.
        self._observers.pop(key, None)
        if isValid(self):
            self._invalidate("destroyed")

    def _invalidate(self, reason):
        if not self._unavailable and not self._closed:
            self._unavailable = True
            self.invalidated.emit(reason)

    def eventFilter(self, watched, event):
        if event.type() in {QEvent.Type.Hide, QEvent.Type.ParentAboutToChange}:
            view = self.view
            owner_hidden = (event.type() == QEvent.Type.Hide and view is not None
                            and (watched is view or watched is view.window()))
            self._invalidate("host_hidden" if owner_hidden else "unavailable")
        elif not self._closed and event.type() in {QEvent.Type.Move, QEvent.Type.Resize}:
            self.geometryChanged.emit()
        return False

    def close(self):
        """Detach observers without emitting or dereferencing dead wrappers."""
        self._closed = True
        observers, self._observers = self._observers, {}
        for reference, callback in observers.values():
            widget = self._live(reference)
            if widget is not None:
                widget.removeEventFilter(self)
                widget.destroyed.disconnect(callback)

    def _valid(self, *, capture_required, visibility=None):
        widget, view = self.widget, self.view
        if self._closed or self._unavailable or widget is None or view is None:
            return False
        context = visibility if visibility is not None else TargetVisibility()
        return context.fully_visible(widget, view, capture_required=capture_required)

    def valid(self):
        return self._valid(capture_required=self.capture_required)

    def _require_valid(self, *, capture_required=None, visibility=None):
        required = self.capture_required if capture_required is None else capture_required
        if not self._valid(capture_required=required, visibility=visibility):
            raise ValueError("Widget target must be fully visible, non-native, without enabled graphics effects and in the presentation window")

    def _scene_rect(self, local_rect=None, *, visibility=None):
        context = visibility if visibility is not None else TargetVisibility()
        return context.scene_rect(self.widget, self.view, local_rect)

    def snapshot(self, *, visibility=None):
        visibility = visibility if visibility is not None else TargetVisibility()
        if not self._valid(capture_required=self.capture_required, visibility=visibility):
            return TargetSnapshot(self.identity, None)
        local_rect = None
        if self.region is not None:
            resolved = self.region()
            # User code can move, mask, replace or destroy any source/ancestor.
            visibility.clear()
            if not isinstance(resolved, (QRect, QRectF)):
                raise TypeError("Widget region must resolve to QRect or QRectF")
            if not self._valid(capture_required=self.capture_required, visibility=visibility):
                return TargetSnapshot(self.identity, None)
            local_rect = QRectF(resolved)
            if (not all(math.isfinite(value) for value in
                        (local_rect.x(), local_rect.y(), local_rect.width(), local_rect.height(),
                         local_rect.right(), local_rect.bottom()))
                    or local_rect.isEmpty()
                    or not QRectF(self.widget.rect()).contains(local_rect)):
                return TargetSnapshot(self.identity, None)
        rect = self._scene_rect(local_rect, visibility=visibility)
        anchor = self.anchor
        point = QPointF(anchor(QRectF(rect)) if anchor is not None else rect.center())
        if anchor is not None:
            visibility.clear()
            if (not self._valid(capture_required=self.capture_required, visibility=visibility)
                    or (local_rect is not None and not QRectF(self.widget.rect()).contains(local_rect))
                    or self._scene_rect(local_rect, visibility=visibility) != rect):
                return TargetSnapshot(self.identity, None)
        if not math.isfinite(point.x()) or not math.isfinite(point.y()):
            raise ValueError("Target anchor must have finite scene coordinates")
        return TargetSnapshot(self.identity, point, QRectF(rect))

    def scene_rect(self, *, visibility=None):
        """Return current full bounds, mapped through viewport and scene transforms."""
        visibility = visibility if visibility is not None else TargetVisibility()
        self._require_valid(visibility=visibility)
        return self._scene_rect(visibility=visibility)

    def capture(self, scale=2.0):
        """Render at host DPR times scale, preserving the original UI and input."""
        self._require_valid(capture_required=True)
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("Snapshot scale must be positive and finite")
        widget, view = self.widget, self.view
        dpr = view.devicePixelRatioF() * scale
        pixmap = QPixmap(QSize(math.ceil(widget.width()*dpr), math.ceil(widget.height()*dpr)))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            widget.render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawWindowBackground | QWidget.RenderFlag.DrawChildren)
        finally:
            painter.end()
        return pixmap

    def capture_diagnostics(self):
        """Plain failure evidence; no Qt references, capture or widget mutations."""
        widget, view = self.widget, self.view
        if widget is None or view is None:
            return {"binding_available": False}
        visibility = TargetVisibility()
        nodes, current = [], widget
        while current is not None and len(nodes) < 32:
            effect = current.graphicsEffect()
            nodes.append(dict(name=current.objectName(), type=current.metaObject().className(),
                visible=current.isVisible(), geometry=list(current.geometry().getRect()),
                native=current.testAttribute(Qt.WidgetAttribute.WA_NativeWindow),
                effect=effect.metaObject().className() if effect is not None and effect.isEnabled() else None))
            if current.isWindow():
                break
            current = current.parentWidget()
        return dict(binding_available=True, closed=self._closed, invalidated=self._unavailable,
            same_window=widget.window() is view.window(),
            visible=visibility.fully_visible(widget, view, capture_required=False),
            capturable=visibility.fully_visible(widget, view, capture_required=True), ancestors=nodes)
