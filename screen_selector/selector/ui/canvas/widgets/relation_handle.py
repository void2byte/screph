"""Explicit relation affordance on the active frame, owned by its Canvas pane."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QToolButton

from screen_selector.selector.ui.authoring.frames.context import item_for
from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_geometry
from screen_selector.selector.ui.canvas.interaction.gesture_policy import PointerSnapshot, effective_mode
from screen_selector.shared.enums import InteractionMode


class CanvasRelationHandle(QToolButton):
    def __init__(self, view):
        super().__init__(view)
        self.setObjectName("canvasRelationHandle")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setText("↗")
        self.setAutoRaise(False)
        self.controller = None
        self.press_point = None
        self.hide()

    def refresh(self, controller):
        self.controller = controller
        self.setAccessibleName(self.tr("Создать связь"))
        self.setToolTip(self.tr("Создать связь: потяните к другой области или нажмите и выберите цель. Esc — отмена."))
        if self.press_point is not None and not controller.edge_controller.relation_pending:
            self.press_point = None
            self.setDown(False)
        if self.press_point is not None:
            return
        subject = controller.selection_subject
        geometry = frame_geometry(item_for(controller, subject))
        visible = subject.kind.value in {"element", "feature"} and (
            controller.is_element_visible(subject.id)
            if subject.kind.value == "element" else controller.is_feature_visible(subject.id)
        )
        if (
            not visible or geometry is None
            or effective_mode(controller) != InteractionMode.UNIVERSAL
            or controller.interaction_policy.busy()
            or controller.interaction_policy.create_over
            or controller.document_tool_handler is not None
        ):
            self.hide()
            return
        bounds = geometry.bounds
        view = controller.view
        point = view.map_canvas_to_widget(QPointF(bounds.right, bounds.top)).toPoint()
        viewport = view.visibleRegion().boundingRect()
        if not viewport.contains(point):
            self.hide()
            return
        self.resize(self.sizeHint())
        self.move(
            max(viewport.left(), min(point.x() + 8, viewport.right() - self.width())),
            max(viewport.top(), min(point.y(), viewport.bottom() - self.height())),
        )
        self.show()
        self.raise_()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.controller is None:
            return super().mousePressEvent(event)
        controller = self.controller
        if controller.interaction_policy.busy():
            return
        self.press_point = QPointF(event.globalPosition())
        session = controller.interaction_session
        if session is not None and session.acquire_gesture(session.active_pane_id, kind="relation") is None:
            self.press_point = None
            return
        if not controller.edge_controller.begin_relation(controller.selection_subject, persistent=True):
            self.press_point = None
            if session is not None:
                session.finish_gesture(session.active_pane_id, kind="relation")
        self.setDown(self.press_point is not None)
        event.accept()

    def _pointer(self, event):
        view = self.controller.view
        pos = view.mapFromGlobal(event.globalPosition().toPoint())
        return PointerSnapshot(QPointF(pos), QPointF(event.globalPosition()), event.button(), event.buttons(), event.modifiers())

    def mouseMoveEvent(self, event):
        if self.press_point is None:
            return super().mouseMoveEvent(event)
        pointer = self._pointer(event)
        self.controller.current_mouse_pos = self.controller.view.map_widget_to_canvas(pointer.position())
        self.controller.edge_controller.handle_mouse_move(pointer, InteractionMode.UNIVERSAL)
        self.controller.update_view()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self.press_point is None:
            return super().mouseReleaseEvent(event)
        distance = (event.globalPosition() - self.press_point).manhattanLength()
        self.press_point = None
        self.setDown(False)
        if distance >= QApplication.startDragDistance():
            pointer = self._pointer(event)
            self.controller.edge_controller.complete_relation_at(
                self.controller.view.map_widget_to_canvas(pointer.position())
            )
        self.controller.update_view()
        event.accept()
