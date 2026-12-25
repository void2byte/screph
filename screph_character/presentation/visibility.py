"""Shared ancestor geometry for one synchronous group of target snapshots.

The context never survives an actor frame. Caller-supplied region/anchor
callbacks clear it, so reentrant widget changes cannot reuse earlier geometry.
"""
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPolygonF, QRegion
from PySide6.QtWidgets import QWidget


@dataclass(frozen=True)
class _Node:
    origin: QPoint
    rectangle: QRect
    mask: QRegion
    visible: bool
    window: bool
    parent: QWidget | None


class TargetVisibility:
    """Frame-local values, shared by the target and its protected neighbours."""

    def __init__(self):
        self._nodes = {}
        self._clips = {}
        self._views = {}
        self._capture_allowed = {}
        self._capture_ancestors = {}

    def clear(self):
        self._nodes.clear()
        self._clips.clear()
        self._views.clear()
        self._capture_allowed.clear()
        self._capture_ancestors.clear()

    @staticmethod
    def _unsupported(widget):
        effect = widget.graphicsEffect()
        return ((effect is not None and effect.isEnabled())
                or widget.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
                or any(widget.inherits(name) for name in
                       ("QWidgetWindowContainer", "QWindowContainer", "QOpenGLWidget", "QQuickWidget")))

    def _node(self, widget):
        key = id(widget)
        node = self._nodes.get(key)
        if node is None:
            node = _Node(widget.mapToGlobal(QPoint()), QRect(widget.rect()), QRegion(widget.mask()),
                         widget.isVisible(), widget.isWindow(), widget.parentWidget())
            self._nodes[key] = node
        return node

    def fully_visible(self, widget, view, *, capture_required):
        if widget.window() is not view.window() or not self._node(view).visible:
            return False
        if widget is view or widget.isAncestorOf(view) or view.isAncestorOf(widget):
            return False
        source = self._node(widget)
        if not source.visible or source.rectangle.isEmpty():
            return False
        if capture_required:
            key = id(widget)
            if key not in self._capture_allowed:
                self._capture_allowed[key] = not any(
                    self._unsupported(child) for child in [widget, *widget.findChildren(QWidget)])
            if not self._capture_allowed[key]:
                return False
        source_region = QRegion(source.rectangle).translated(source.origin)
        return (source_region.subtracted(self._clip(widget)).isEmpty()
                and (not capture_required or self._capture_chain(widget)))

    def _clip(self, widget):
        """Intersect each shared ancestor once, rather than once per source."""
        key = id(widget)
        if key not in self._clips:
            node = self._node(widget)
            region = QRegion(node.rectangle).translated(node.origin) if node.visible else QRegion()
            if not node.mask.isEmpty():
                region &= node.mask.translated(node.origin)
            if not node.window and node.parent is not None:
                region &= self._clip(node.parent)
            self._clips[key] = region
        return self._clips[key]

    def _capture_chain(self, widget):
        key = id(widget)
        if key not in self._capture_ancestors:
            node = self._node(widget)
            effect = widget.graphicsEffect()
            allowed = not (effect is not None and effect.isEnabled())
            if not node.window:
                allowed = allowed and not self._unsupported(widget)
                if node.parent is not None:
                    allowed = allowed and self._capture_chain(node.parent)
            self._capture_ancestors[key] = allowed
        return self._capture_ancestors[key]

    def scene_rect(self, widget, view, local_rect=None):
        key = id(view)
        mapping = self._views.get(key)
        if mapping is None:
            inverse, _ = view.viewportTransform().inverted()
            mapping = view.viewport().mapToGlobal(QPoint()), inverse
            self._views[key] = mapping
        viewport_origin, inverse = mapping
        node = self._node(widget)
        origin = QPointF(node.origin - viewport_origin)
        rect = QRectF(node.rectangle) if local_rect is None else QRectF(local_rect)
        return QPolygonF([inverse.map(origin + corner) for corner in
                         (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft())]).boundingRect()
