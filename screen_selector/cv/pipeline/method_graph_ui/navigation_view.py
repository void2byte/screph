from __future__ import annotations

"""Navigation viewport and minimap for the CV method-graph scene."""

from typing import Optional

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QToolTip, QWidget


class GraphNavigationView(QGraphicsView):
    def __init__(self, scene: QGraphicsScene, parent: Optional[QWidget] = None):
        super().__init__(scene, parent)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._apply_palette()
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._default_drag_mode = QGraphicsView.DragMode.RubberBandDrag
        self._pan_position = None
        self._space_pan = False
        self._retranslate_navigation()

    def _retranslate_navigation(self) -> None:
        self.setAccessibleName(self.tr("Граф обработки"))
        self.setAccessibleDescription(self.tr("Ctrl и колесо — масштаб. Средняя кнопка мыши или пробел и перетаскивание — перемещение."))

    def _apply_palette(self) -> None:
        self.setBackgroundBrush(QBrush(self.palette().color(QPalette.ColorRole.Base)))

    def changeEvent(self, event) -> None:
        if event.type() in {QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange}:
            self._apply_palette()
        elif event.type() == QEvent.Type.LanguageChange:
            self._retranslate_navigation()
        super().changeEvent(event)

    def wheelEvent(self, event):
        if bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            delta = event.angleDelta().y()
            if delta:
                current = self.transform().m11()
                desired = max(0.1, min(3.0, current * (1.12 if delta > 0 else 1.0 / 1.12)))
                self.scale(desired / current, desired / current)
            refresher = getattr(self.parent(), "_update_minimap", None)
            if callable(refresher):
                refresher()
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_pan
        ):
            self._pan_position = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        owner = self.parent()
        handler = getattr(owner, "_begin_comment_frame_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_begin_node_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        drag_state = getattr(owner, "_has_active_connection_drag", None)
        if event.button() == Qt.MouseButton.LeftButton and callable(drag_state) and drag_state():
            event.accept()
            return
        handler = getattr(owner, "_handle_inline_node_action_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_begin_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_begin_move_tracking_from_event", None)
        if callable(handler):
            handler(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_position is not None:
            delta = event.position() - self._pan_position
            self._pan_position = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(delta.y()))
            refresher = getattr(self.parent(), "_update_minimap", None)
            if callable(refresher):
                refresher()
            event.accept()
            return
        owner = self.parent()
        handler = getattr(owner, "_update_comment_frame_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_update_node_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_update_hover_cursor_from_event", None)
        if callable(handler):
            handler(event)
        handler = getattr(owner, "_update_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_update_port_hover_from_event", None)
        if callable(handler):
            handler(event)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_position is not None:
            self._pan_position = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_pan else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        owner = self.parent()
        handler = getattr(owner, "_finish_comment_frame_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_finish_node_resize_from_event", None)
        if callable(handler) and handler(event):
            return
        handler = getattr(owner, "_finish_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        super().mouseReleaseEvent(event)
        handler = getattr(owner, "_finish_move_tracking_from_event", None)
        if callable(handler):
            handler(event)

    def contextMenuEvent(self, event):
        handler = getattr(self.parent(), "_show_context_menu_from_event", None)
        if callable(handler) and handler(event):
            return
        super().contextMenuEvent(event)

    def mouseDoubleClickEvent(self, event):
        handler = getattr(self.parent(), "_handle_double_click_from_event", None)
        if callable(handler) and handler(event):
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pan = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pan = False
            if self._pan_position is None:
                self.viewport().unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._space_pan = False
        self._pan_position = None
        self.viewport().unsetCursor()
        super().focusOutEvent(event)

    def leaveEvent(self, event):
        QToolTip.hideText()
        super().leaveEvent(event)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawBackground(painter, rect)
        handler = getattr(self.parent(), "_draw_background_grid", None)
        if callable(handler):
            handler(painter, rect)


class GraphMiniMapView(QGraphicsView):
    def __init__(
        self,
        scene: QGraphicsScene,
        main_view: GraphNavigationView,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(scene, parent)
        self._main_view = main_view
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setInteractive(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_palette()
        self.setStyleSheet("QGraphicsView { border: 1px solid palette(mid); border-radius: 10px; }")

    def _apply_palette(self) -> None:
        self.setBackgroundBrush(QBrush(self.palette().color(QPalette.ColorRole.Base)))

    def changeEvent(self, event) -> None:
        if event.type() in {QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange}:
            self._apply_palette()
        super().changeEvent(event)

    def _fit_scene(self) -> None:
        rect = self.sceneRect()
        if rect.isValid() and rect.width() > 1.0 and rect.height() > 1.0:
            self.fitInView(rect.adjusted(-24.0, -24.0, 24.0, 24.0), Qt.AspectRatioMode.KeepAspectRatio)

    def paintEvent(self, event):
        self._fit_scene()
        super().paintEvent(event)
        if self.scene() is None:
            return
        view_rect = self._main_view.mapToScene(self._main_view.viewport().rect()).boundingRect()
        mini_rect = self.mapFromScene(view_rect).boundingRect()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QBrush(QColor(102, 181, 255, 28)))
        painter.setPen(QPen(QColor(102, 181, 255, 220), 1.4))
        painter.drawRoundedRect(QRectF(mini_rect), 6, 6)
        painter.end()

    def _center_main_view(self, scene_pos: QPointF) -> None:
        self._main_view.centerOn(scene_pos)
        self.viewport().update()
        self._main_view.viewport().update()

    def mousePressEvent(self, event):
        self._center_main_view(self.mapToScene(event.position().toPoint()))
        event.accept()

    def mouseMoveEvent(self, event):
        if bool(event.buttons() & Qt.MouseButton.LeftButton):
            self._center_main_view(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)


__all__ = ["GraphMiniMapView", "GraphNavigationView"]
