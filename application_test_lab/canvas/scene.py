"""Disposable fixtures and Qt input for live Canvas journeys.

Fixtures use domain APIs; the behavior under test always enters through real
widgets, actions, shortcuts and mouse events. Only the managed lab process is
used. Its project is restored afterwards; its temporary undo history is reset.
"""

from copy import deepcopy
from contextlib import contextmanager
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QImage, QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QMessageBox
from ui_common.presentation_input import present_key_press, present_mouse_press, release_presented_input

from screen_selector.selector.application.undo.canvas_project_state import (
    capture_canvas_project_state, restore_canvas_project_state,
)
from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT
from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.voice_annotation_settings import (
    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, voice_annotation_autostart_enabled,
)
from ..performance import PerformanceRecorder, measured_action
from ..window_input import activate_inside_qt, test_input
from .cv_history_fixture import CVHistoryFixture


class CanvasScene:
    def __init__(self, selector, context, *, performance=None):
        self.performance = performance if performance is not None else PerformanceRecorder()
        self.context = context
        self.selector = selector
        self.canvas = selector.canvas_controller
        self.cv_history = CVHistoryFixture(selector.cv_panel_widget._history_manager)
        self._first_render_revision = self.canvas._render_revision
        self.view = selector.active_canvas_view
        self.history = selector.project_undo_service
        self.snapshot = capture_canvas_project_state(self.canvas)
        self.source = self.canvas.image_source
        self.mode = self.canvas.mode
        self.scope = self.canvas.object_display_mode
        self.dataset_scope = self.canvas.dataset_object_display_mode
        self.selection = self.canvas.selection_subject
        self.frame_state = deepcopy(self.canvas.frame_action_state)
        self.scale = self.view.scale_factor
        self.ids = []
        self.closed = False
        self._voice_autostart = None
        self._tool_panel_expansion = None
        self._presentation_mouse = None
        # Window messages on the real platform: the user's cursor and keyboard stay theirs.
        self.input = test_input()

    def suspend_voice_autostart(self):
        """Canvas gestures do not require a microphone or a speech provider."""
        settings = self.selector.settings_manager
        if self._voice_autostart is None:
            self._voice_autostart = voice_annotation_autostart_enabled(settings)
        if not settings.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, False):
            raise RuntimeError("Cannot suspend automatic voice annotation for the Canvas test")

    def prepare(self):
        self.cv_history.prepare()
        self.suspend_voice_autostart()
        self.reset_transient_interaction()
        self.canvas.hidden_element_ids.update(self.canvas.elements_map)
        self.canvas.hidden_feature_ids.update(self.canvas.features_map)
        self.canvas.hidden_edge_ids.update(self.canvas.edges_map)
        image = QImage(640, 360, QImage.Format.Format_RGBA8888)
        image.fill(Qt.GlobalColor.darkGray)
        self.canvas.set_image_source(CanvasImageSource.from_qimage(image))
        self.canvas.set_object_display_mode("all")
        self.canvas.set_dataset_object_display_mode("all")
        self.canvas.clear_selection_set(reason="test_lab_fixture")
        self.canvas.set_selection_subject(SelectionSubject.none())
        self.canvas.set_mode("select")
        self.view.set_scale_factor(min(1.0, self.view.width() / 660, self.view.height() / 380))
        self.history.stack.clear()
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def add(self, kind, bounds, *, name=None, foreign=False, publish=True):
        identity = f"lab-{uuid4().hex}"
        source = "foreign-lab-image" if foreign else self.canvas.geometry_source_revision_token()
        if kind == "feature":
            x1, y1, x2, y2 = bounds
            frame = ImagePrimitiveFeature(
                id=identity, name=name or kind, kind=FeatureKind.REGION,
                display_id=self.canvas.graph_manager.allocate_subject_numeric_id(),
                geometry=FeatureGeometry(type="rect", bbox={"x": x1, "y": y1, "w": x2-x1, "h": y2-y1},
                                         source_revision=source),
            )
            self.canvas.features_map[identity] = frame
        else:
            frame = ScreenElement(*bounds, id=identity, uuid_val=str(uuid4()), name=name or kind)
            frame.properties["geometry_source_revision"] = source
            if kind == "dataset":
                frame.properties["learning_dataset"] = {
                    "format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:live-canvas-check",
                    "task_ref": "classification.single_label.v1", "name": "Canvas live test",
                }
            self.canvas.graph_manager.add_element(frame)
            identity = frame.id  # The canonical graph assigns the numeric subject ID.
        self.ids.append((kind, identity))
        if publish:
            self.publish()
        return self.subject(kind, identity)

    @staticmethod
    def subject(kind, identity):
        return SelectionSubject.feature(identity) if kind == "feature" else SelectionSubject.element(identity)

    def frame(self, subject):
        return (self.canvas.features_map if subject.kind.value == "feature" else self.canvas.elements_map)[subject.id]

    def bounds(self, subject):
        frame = self.frame(subject)
        if subject.kind.value == "feature":
            g = frame.geometry
            return (g.x, g.y, g.x + g.w, g.y + g.h)
        return (frame.x1, frame.y1, frame.x2, frame.y2)

    def link(self, source, target):
        edge = self.canvas._relation_service().create_edge(
            EdgeEndpoint(source.kind, source.id), EdgeEndpoint(target.kind, target.id),
            edge_type=EdgeType.ASSOCIATION,
        )
        if edge is None:
            raise AssertionError("Fixture relation could not be created")
        self.publish()
        return edge

    def publish(self):
        self.canvas.update_view()
        self.canvas.elements_changed_signal.emit()
        self.canvas.features_changed_signal.emit()
        self.canvas.edges_changed_signal.emit()

    def point(self, x, y):
        point = self.view.map_canvas_to_widget(QPointF(x, y)).toPoint()
        if not self.view.rect().contains(point):
            raise AssertionError(f"Canvas point is outside the visible widget: {point}")
        return point

    @measured_action("canvas.click")
    def click(self, x, y, *, button=Qt.MouseButton.LeftButton):
        point = self.point(x, y)
        feedback_receipt = present_mouse_press(self.view, position=point, button=button)
        try:
            self.input.click(self.view, point, button)
        finally:
            release_presented_input(feedback_receipt)

    @measured_action("canvas.move")
    def move(self, x, y, *, held=False):
        self.input.move(self.view, self.point(x, y),
                        buttons=Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton)

    @measured_action("canvas.press")
    def press(self, x, y, *, immediate=False):
        if immediate:
            self._button_event(QEvent.Type.MouseButtonPress, x, y, Qt.MouseButton.LeftButton)
        else:
            self.input.press(self.view, self.point(x, y))
        self._presentation_mouse = present_mouse_press(self.view, position=self.point(x, y))

    @measured_action("canvas.release")
    def release(self, x, y, *, immediate=False):
        if immediate:
            self._button_event(QEvent.Type.MouseButtonRelease, x, y, Qt.MouseButton.NoButton)
        else:
            self.input.release(self.view, self.point(x, y))
        release_presented_input(self._presentation_mouse)
        self._presentation_mouse = None

    def _button_event(self, kind, x, y, held):
        # Race scenarios deliver a complete gesture before returning to Qt's
        # event loop. QTest's default delay would also deliver worker signals.
        point = QPointF(self.point(x, y))
        event = QMouseEvent(kind, point, self.view.mapToGlobal(point.toPoint()),
                            Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.view, event)

    @contextmanager
    def accept_geometry_change(self):
        """Respond to the actual geometry decision without replacing its policy."""
        timer = QTimer(self.selector)
        timer.setInterval(20)
        def accept():
            for widget in QApplication.topLevelWidgets():
                if widget.objectName() == "canvasGeometryChangeDialog" and widget.isVisible():
                    button = widget.findChild(QAbstractButton, "canvasGeometryCommitButton")
                    if button is not None:
                        self.input.click(button, button.rect().center())
        timer.timeout.connect(accept)
        timer.start()
        try:
            yield
        finally:
            timer.stop()
            timer.deleteLater()

    def double_click(self, x, y):
        self.input.double_click(self.view, self.point(x, y))
        self._presentation_mouse = present_mouse_press(self.view, position=self.point(x, y))
        self.release(x, y)

    @contextmanager
    def confirm_delete(self, subject):
        """Answer only the specific deletion requested by this scenario."""
        title = QCoreApplication.translate("ElementActionService", "Удаление элемента")
        text = QCoreApplication.translate(
            "ElementActionService", "Вы уверены, что хотите удалить элемент '{element_id}'?"
        ).format(element_id=subject.id)
        timer = QTimer(self.selector)
        timer.setInterval(20)
        def answer():
            for dialog in QApplication.topLevelWidgets():
                if (isinstance(dialog, QMessageBox) and dialog.isVisible()
                        and dialog.windowTitle() == title and dialog.text() == text):
                    button = dialog.button(QMessageBox.StandardButton.Yes)
                    if button is not None:
                        self.input.click(button, button.rect().center())
        timer.timeout.connect(answer)
        timer.start()
        try:
            yield
        finally:
            timer.stop()
            timer.deleteLater()

    @measured_action("canvas.key")
    def key(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        activate_inside_qt(self.selector)
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)
        self.input.key(self.view, key, modifiers)
        release_presented_input(present_key_press(self.view, key, modifiers=modifiers))

    def tool(self, mode):
        from screen_selector.selector.ui.tools.panel_components.catalog import SHAPE_BY_SHAPE_MODE

        shape = SHAPE_BY_SHAPE_MODE.get(mode)
        name = f"ToolsPanelShapeButton_{shape}" if shape else f"ToolsPanelModeButton_{mode}"
        button = self.selector.findChild(QAbstractButton, name)

        def reveal(control):
            if control is None or control.isVisible():
                return
            toggle = self.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
            if toggle is not None and toggle.isVisible() and toggle.isEnabled() and not toggle.isChecked():
                if self._tool_panel_expansion is None:
                    self._tool_panel_expansion = (toggle, toggle.isChecked())
                self.input.click(toggle, toggle.rect().center())

        reveal(button)
        universal = self.selector.findChild(QAbstractButton, "ToolsPanelModeButton_universal")
        if mode != "universal" and universal is not None and universal.isChecked():
            select = self.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
            reveal(select)
            if select is None or not select.isEnabled() or not select.isVisible():
                raise AssertionError("Canvas Select tool is unavailable to leave Universal")
            self.input.click(select, select.rect().center())
            if self.canvas.mode.value != "select":
                raise AssertionError("Canvas did not leave Universal for Select")
            reveal(button)
        if button is None or not button.isEnabled() or not button.isVisible():
            raise AssertionError(f"Canvas tool is unavailable: {mode}")
        if not button.isChecked() or self.canvas.mode.value != mode:
            self.input.click(button, button.rect().center())
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def action(self, name):
        action = self.selector.findChild(QAction, name)
        if action is None or not action.isEnabled():
            raise AssertionError(f"Selector action is unavailable: {name}")
        action.trigger()

    def hide(self, subject, hidden=True):
        if subject.kind.value == "feature":
            self.canvas.set_feature_visibility([subject.id], not hidden)
        else:
            self.canvas.set_element_visibility([subject.id], not hidden)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            # Read the existing bounded telemetry before restoring the fixture.
            # This is the retained tail, not every render. Even a telemetry
            # failure must not prevent restoration of the live application.
            for sample in self.canvas.render_metrics.samples:
                if sample.render_revision > self._first_render_revision:
                    self.performance.observe("render_tail."+sample.stage, sample.duration_ms,
                                             failed=not sample.accepted)
        finally:
            try:
                try:
                    self.cv_history.restore()
                finally:
                    self._restore_canvas()
            finally:
                if self._voice_autostart is not None:
                    if not self.selector.settings_manager.set_setting(
                        VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, self._voice_autostart,
                    ):
                        raise RuntimeError("Cannot restore automatic voice annotation after the Canvas test")

    def _restore_canvas(self):
        if self._tool_panel_expansion is not None:
            toggle, expanded = self._tool_panel_expansion
            toggle.setChecked(expanded)
            self._tool_panel_expansion = None
        for menu in tuple(getattr(self.view, "_active_context_menus", ())):
            menu.close()
        self.reset_transient_interaction()
        self.canvas.clear_selection_set(reason="test_lab_restore")
        self.canvas.set_selection_subject(SelectionSubject.none())
        self.history.stack.clear()
        if self.source is None:
            self.canvas.set_base_image(None)
        else:
            self.canvas.set_image_source(self.source)
        restore_canvas_project_state(self.canvas, self.snapshot)
        self.canvas.frame_action_state = self.frame_state
        self.canvas.set_object_display_mode(self.scope)
        self.canvas.set_dataset_object_display_mode(self.dataset_scope)
        self.canvas.set_mode(self.mode.value)
        self.canvas.set_selection_subject(self.selection)
        self.view.set_scale_factor(self.scale)
        self.canvas.update_view()

    def reset_transient_interaction(self):
        """Release this disposable fixture through the current authoring owners."""
        self.canvas.finalize_pending_geometry_edit(trigger="test_lab_fixture")
        self.canvas.cancel_object_marquee(reason="test_lab_fixture")
        self.canvas.selection_auto_pan.stop()
        self.canvas.element_controller.reset_state()
        self.canvas.edge_controller.reset_state()
        self.canvas.feature_controller.reset_state()
        self.canvas.interaction_policy.reset()
        self.canvas.set_mode("select")
        self.canvas.update_view()
