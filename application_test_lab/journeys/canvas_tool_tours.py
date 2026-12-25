"""Recorded Canvas tool gestures through the actual panel, menu and view events."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QMenu, QToolButton
from shiboken6 import isValid
from ui_common.presentation_input import present_key_press, release_presented_input, present_mouse_event

from ..canvas.geometry import same_bounds
from ..canvas.cv_fixture import CanvasCVFixture
from ..demo_timing import emit_timing
from ..demo_script_runtime import run_scene, scene_values
from ..demo_errors import SceneFailure, attempt_scene
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.overlay import CanvasTarget
from ..guided_tour.recording import TourRecording
from ..selector_readiness import selector_ready
from .agent_demo_presentation import DemoPresentation
from .base import PrerequisiteUnavailable
from .canvas_tool_tours_content import SCENES, tour_of
from .custom_method_demo import CustomMethodDemoExecution


class CanvasToolTourExecution(CustomMethodDemoExecution):
    def _advance(self):
        if self.done or self.advancing:
            return
        if (self.scene is None and not hasattr(self, "_tour_cv_fixture")
                and selector_ready(self.selector)):
            try:
                self._prepare_tour_cv()
            except PrerequisiteUnavailable as exc:
                self._finish(str(exc), blocked=True)
                return
            except Exception as exc:
                self._finish(str(exc))
                return
        super()._advance()

    def _prepare_tour_cv(self):
        # Capture the user's draft before CanvasScene replaces the source.
        # Frame gestures must not inherit a previous processing transaction.
        from screen_selector.cv.panel.constants import get_current_algo_mode_key

        panel = self.panel
        self.audit.watch("canvas_tour_cv", lambda: {
            "mode": get_current_algo_mode_key(panel),
            "params": panel.method_params_editor.get_params(),
            "dirty": panel._params_dirty,
            "auto_recalculate": panel.auto_recalculate_result_chk.isChecked(),
            "auto_apply": panel.auto_apply_future_chk.isChecked(),
        })
        fixture = self._tour_cv_fixture = CanvasCVFixture(panel)
        self.defer(fixture.close)
        fixture.prepare()

    def _finish(self, error="", details="", *, blocked=False):
        fixture = getattr(self, "tour_scene", None)
        if fixture is not None:
            try:
                fixture._restore_click_create()
            except Exception as exc:
                error = f"{error}; click-create restore failed: {exc}".lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)

class MenuActionTarget:
    def __init__(self, widget, action):
        self.widget, self.action = widget, action

    def isVisible(self):
        return self.widget.isVisible()

    def rect(self):
        return self.widget.actionGeometry(self.action)

    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, point)


class ToolTourScene:
    EXISTING = (80, 80, 200, 200)
    # Each chapter keeps its frame on Canvas: use distinct contours while
    # preserving overlap and leaving the shared selection point (185, 185) free.
    CREATION_BOUNDS = {
        "screph": (110, 110, 165, 160),
        "click_create": (340, 160, 470, 255),
    }

    def __init__(self, ex):
        self.ex = ex
        self._mouse_feedback = None
        self.canvas = ex.canvas
        self.scene = ex.scene
        self.tools_panel = ex.selector.tools_panel
        self.gear = ex.selector.findChild(QToolButton, "canvasInteractionSettings")
        self.menu = ex.selector.findChild(QMenu, "canvasInteractionSettingsMenu")
        if self.gear is None or self.menu is None or self.gear.menu() is not self.menu:
            raise RuntimeError("Canvas interaction settings menu is unavailable")
        self.original_preferences = self.tools_panel.tool_preferences
        self.original_local_state_service = self.tools_panel.local_state_service
        from screen_selector.selector.application.tool_preferences import ToolPreferences
        self.tools_panel.tool_preferences = ToolPreferences.from_payload(self.original_preferences.to_payload())
        self.tools_panel.local_state_service = None
        ex.audit.watch("canvas_tool_preferences", lambda: self.tools_panel.tool_preferences.to_payload())
        ex.defer(self._restore_tool_preferences)
        self.original_creation_spec = self.tools_panel.current_creation_spec()
        self.original_tool_preset = self.tools_panel.current_tool_preset()
        ex.audit.watch("canvas_creation_spec", lambda: (
            self.tools_panel.current_creation_spec().intent.value,
            self.tools_panel.current_creation_spec().shape,
        ))
        ex.audit.watch("canvas_tool_preset", lambda: (
            self.tools_panel.current_tool_preset().to_payload()
            if self.tools_panel.current_tool_preset() is not None else None
        ))
        ex.defer(self._restore_creation_tool)
        self.original_click_create = self.tools_panel.click_create
        ex.audit.watch("canvas_click_create", lambda: self.tools_panel.click_create)
        ex.defer(self._restore_click_create)
        self.original_dock_state = ex.selector.saveState()
        self.original_dock_visibility = (
            ex.selector.capture_dock.isVisible(), ex.selector.info_dock.isVisible()
        )
        ex.audit.watch("canvas_tour_dock_visibility", lambda: (
            ex.selector.capture_dock.isVisible(), ex.selector.info_dock.isVisible()
        ))
        ex.defer(self._restore_docks)
        self.authoring_status = ex.selector.canvas_authoring_status
        self.original_authoring_status_visible = self.authoring_status.isVisible()
        ex.audit.watch("canvas_authoring_status_visible", lambda: self.authoring_status.isVisible())
        ex.defer(self._restore_authoring_status)
        self.authoring_status.hide()
        self.original_cursor_hints_enabled = self.scene.view.cursor_hints_enabled
        ex.audit.watch("canvas_cursor_hints_enabled", lambda: self.scene.view.cursor_hints_enabled)
        ex.defer(self._restore_cursor_hints)
        self.scene.view.set_cursor_hints_enabled(True)
        self._prepare_element_creation()
        self.subject = self.scene.add("ordinary", self.EXISTING, name="Учебная рамка")
        ex.selector.capture_dock.hide()
        ex.selector.info_dock.hide()
        ex.selector.canvas_workspace.fit_all_button.click()
        self.scene.view.setFocus(Qt.FocusReason.OtherFocusReason)
        ex.final_evidence["fixture"] = {"bounds": self.EXISTING, "subject_id": self.subject.id}

    def _restore_click_create(self):
        if self.tools_panel.click_create != self.original_click_create:
            self._set_click_create(self.original_click_create)

    def _restore_tool_preferences(self):
        self.tools_panel.tool_preferences = self.original_preferences
        self.tools_panel.local_state_service = self.original_local_state_service

    def _prepare_element_creation(self):
        from application_test_lab.canvas.creation import choose_combo
        from screen_selector.selector.application.creation_tools import CreationIntent

        changed = self.tools_panel.current_creation_spec().intent is not CreationIntent.ELEMENT
        if changed:
            choose_combo(self.tools_panel.creation_intent_combo, CreationIntent.ELEMENT.value)
        if self.tools_panel.current_creation_spec().intent is not CreationIntent.ELEMENT:
            raise AssertionError("Canvas tour fixture did not select ordinary elements")
        if changed:
            emit_timing(self.ex, "select", target="ToolsPanelCreationIntentCombo", value="element")

    def _restore_creation_tool(self):
        original = self.original_creation_spec
        current = self.tools_panel.current_creation_spec()
        if current.intent != original.intent and not self.tools_panel.select_creation_intent(original.intent):
            raise AssertionError("Canvas creation intent could not be restored")
        if (self.tools_panel.current_creation_spec().shape != original.shape
                and not self.tools_panel.select_creation_shape(original.shape)):
            raise AssertionError("Canvas creation shape could not be restored")
        if self.tools_panel.current_creation_spec() != original:
            raise AssertionError("Canvas creation spec was not restored")
        if (self.original_tool_preset is not None
                and self.tools_panel.current_tool_preset() != self.original_tool_preset
                and not self.tools_panel.activate_tool_preset(self.original_tool_preset)):
            raise AssertionError("Canvas tool preset could not be restored")

    def _restore_docks(self):
        if not self.ex.selector.restoreState(self.original_dock_state):
            raise AssertionError("Canvas tour dock layout could not be restored")
        for dock, visible in zip(
            (self.ex.selector.capture_dock, self.ex.selector.info_dock),
            self.original_dock_visibility, strict=True,
        ):
            dock.setVisible(visible)

    def _restore_authoring_status(self):
        self.authoring_status.setVisible(self.original_authoring_status_visible)

    def _restore_cursor_hints(self):
        self.scene.view.set_cursor_hints_enabled(self.original_cursor_hints_enabled)

    def _click_create_action(self):
        action = next((item for item in self.menu.actions()
                       if item.objectName() == "canvasClickCreateEnabled"), None)
        if action is None or not action.isCheckable():
            raise RuntimeError("Canvas click-to-create option is unavailable")
        return action

    def _capture_open_menu(self, name, popups):
        frame = self.ex.selector.grab()
        painter = QPainter(frame)
        try:
            for popup in popups:
                if popup.isVisible():
                    painter.drawPixmap(self.ex.selector.mapFromGlobal(popup.pos()), popup.grab())
        finally:
            painter.end()
        if not frame.save(str(self.ex.output / f"{name}.png")):
            raise RuntimeError("Could not save the open Canvas settings menu")

    def _set_click_create(self, enabled):
        """Switch the option during cleanup without presentation delays."""
        action = self._click_create_action()
        if action.isChecked() != enabled:
            action.trigger()
        if self.tools_panel.click_create != enabled or self.canvas.click_create != enabled:
            raise AssertionError(f"Canvas did not switch click-to-create to {enabled}")

    def _defer_click(self, widget, position):
        def click():
            if (self.ex.done or self.ex.cancel_requested or not isValid(widget)
                    or not widget.isVisible()):
                return
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position())

        QTimer.singleShot(0, click)

    def _open_settings_menu(self):
        """Open the live menu through its gear button, yielding between actions."""
        self._defer_click(self.gear, lambda: self.gear.rect().center())
        yield self.ex.wait(self.menu.isVisible, "Настройки взаимодействия открыты")

    def _point_menu_action(self, widget, action):
        target = MenuActionTarget(widget, action)
        seconds = self.ex.cursor.point(
            lambda: target, round(self.ex.presentation.timing.pointer_move * 1000),
            reduced_motion=self.ex.parameters["reduced_motion"], adaptive=True) / 1000
        yield self.ex.settle(seconds)

    def prepare_tour(self, tour):
        """Bring the universal tool to the state the tour teaches."""
        enabled = tour == "click_create"
        if self.tools_panel.click_create != enabled:
            yield from self.switch_click_create(enabled)
        yield from self.tool("universal")
        self.ex.check("Универсальный инструмент активен", "universal", self.canvas.mode.value,
                      matches=self.canvas.mode.value == "universal")

    def switch_click_create(self, enabled):
        action = self._click_create_action()
        timing = self.ex.presentation.timing
        try:
            yield from self.ex.presentation.point(self.gear)
            yield from self._open_settings_menu()
            if self.ex.parameters["screenshots"]:
                self._capture_open_menu("tool-settings-gear-menu", (self.menu,))
            yield from self._point_menu_action(self.menu, action)
            self.menu.setActiveAction(action)
            emit_timing(self.ex, "settings_menu_target", option="click_create", visible=self.menu.isVisible())
            yield self.ex.settle(timing.feedback)
            yield self.ex.settle(timing.before_click)
            clicked = []
            click_errors = []

            def activate_option():
                try:
                    if (not self.ex.done and not self.ex.cancel_requested and isValid(self.menu)
                            and self.menu.isVisible()):
                        QTest.mouseClick(self.menu, Qt.MouseButton.LeftButton,
                                         pos=self.menu.actionGeometry(action).center())
                except Exception as exc:
                    click_errors.append(exc)
                finally:
                    clicked.append(True)

            QTimer.singleShot(0, activate_option)
            yield self.ex.wait(lambda: bool(clicked), "Клик по настройке завершён")
            if click_errors:
                raise click_errors[0]
            yield self.ex.wait(lambda: self.tools_panel.click_create == enabled
                               and self.canvas.click_create == enabled,
                               "Создание кликом переключено")
            self.ex.cursor.click_pulse()
            emit_timing(self.ex, "select", target=action.objectName(), value=enabled)
            # The panel only shows a gear. Reopen its real menu so the mark
            # remains legible after the option has taken effect.
            self.menu.close()
            yield from self.ex.presentation.point(self.gear)
            yield from self._open_settings_menu()
            self.menu.setActiveAction(action)
            yield from self._point_menu_action(self.menu, action)
            if action.isChecked() != enabled or not self.menu.isVisible():
                raise AssertionError("The click-to-create option is not visible in its new state")
            emit_timing(self.ex, "settings_menu_confirmed", option="click_create",
                        checked=action.isChecked(), visible=self.menu.isVisible())
            if self.ex.parameters["screenshots"]:
                self._capture_open_menu("tool-settings-click-create", (self.menu,))
            yield self.ex.settle(timing.feedback)
        finally:
            self.menu.close()
        self.ex.check("Создание кликом переключено через меню", enabled, self.canvas.click_create,
                      matches=self.canvas.click_create == enabled)

    def tool(self, mode):
        button = self.ex.selector.findChild(QAbstractButton, f"ToolsPanelModeButton_{mode}")
        if button is None:
            raise RuntimeError(f"Canvas tool is unavailable: {mode}")
        yield from self.ex.presentation.point(button)
        self.scene.tool(mode)
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def point(self, x, y):
        target = CanvasTarget(self.scene, x, y)
        self.ex.overlay.avoid(target.rect().translated(target.mapTo(self.ex.host, QPoint())))
        seconds = self.ex.cursor.point(
            lambda: target, round(self.ex.presentation.timing.pointer_move * 1000),
            reduced_motion=self.ex.parameters["reduced_motion"], adaptive=True) / 1000
        yield self.ex.settle(seconds)

    def _mouse(self, event_type, xy, *, button, buttons, modifiers):
        view = self.scene.view
        local = QPointF(self.scene.point(*xy))
        event = QMouseEvent(event_type, local, view.mapToGlobal(local.toPoint()), button, buttons, modifiers)
        QApplication.sendEvent(view, event)
        self._mouse_feedback = present_mouse_event(view, event, receipt=self._mouse_feedback)

    def click(self, xy, *, modifiers=Qt.KeyboardModifier.NoModifier):
        yield from self.point(*xy)
        timing = self.ex.presentation.timing
        yield self.ex.settle(timing.before_click)
        self._mouse(QEvent.Type.MouseButtonPress, xy, button=Qt.MouseButton.LeftButton,
                    buttons=Qt.MouseButton.LeftButton, modifiers=modifiers)
        try:
            yield self.ex.settle(timing.click_hold)
        finally:
            self._mouse(QEvent.Type.MouseButtonRelease, xy, button=Qt.MouseButton.LeftButton,
                        buttons=Qt.MouseButton.NoButton, modifiers=modifiers)
        self.ex.cursor.click_pulse()
        yield self.ex.settle(timing.feedback)

    def drag(self, bounds, *, modifiers=Qt.KeyboardModifier.NoModifier):
        start, end = bounds[:2], bounds[2:]
        yield from self.point(*start)
        yield self.ex.settle(self.ex.presentation.timing.before_click)
        self.ex.selector.raise_()
        self.ex.selector.activateWindow()
        self.scene.view.setFocus(Qt.FocusReason.OtherFocusReason)
        yield self.ex.wait(
            lambda: self.ex.selector.isActiveWindow() and self.scene.view.hasFocus(),
            "Canvas активен для жеста", 5)
        held = list(start)
        self._mouse(QEvent.Type.MouseMove, start, button=Qt.MouseButton.NoButton,
                    buttons=Qt.MouseButton.NoButton, modifiers=modifiers)
        self._mouse(QEvent.Type.MouseButtonPress, start, button=Qt.MouseButton.LeftButton,
                    buttons=Qt.MouseButton.LeftButton, modifiers=modifiers)
        released = False
        try:
            def move(progress):
                held[:] = [a + (b-a)*progress for a, b in zip(start, end, strict=True)]
                self._mouse(QEvent.Type.MouseMove, held, button=Qt.MouseButton.NoButton,
                            buttons=Qt.MouseButton.LeftButton, modifiers=modifiers)
            self.ex.cursor.trace(lambda _p: CanvasTarget(self.scene, *held),
                round(self.ex.presentation.timing.drag * 1000), on_progress=move,
                reduced_motion=self.ex.parameters["reduced_motion"])
            yield self.ex.wait(lambda: not self.ex.cursor.tracing, "Жест Canvas завершён",
                               self.ex.presentation.timing.drag + 5)
            if self.ex.cursor.trace_error:
                raise RuntimeError(self.ex.cursor.trace_error)
            self._mouse(QEvent.Type.MouseButtonRelease, end, button=Qt.MouseButton.LeftButton,
                        buttons=Qt.MouseButton.NoButton, modifiers=modifiers)
            released = True
            self.ex.cursor.click_pulse()
            yield self.ex.settle(self.ex.presentation.timing.feedback)
        finally:
            self.ex.cursor.stop()
            if not released:
                self.scene.key(Qt.Key.Key_Escape)
                self._mouse(QEvent.Type.MouseButtonRelease, held, button=Qt.MouseButton.LeftButton,
                            buttons=Qt.MouseButton.NoButton, modifiers=modifiers)

    def hover_to(self, start, end):
        position = list(start)
        def move(progress):
            position[:] = [a + (b-a)*progress for a, b in zip(start, end, strict=True)]
            self._mouse(QEvent.Type.MouseMove, position, button=Qt.MouseButton.NoButton,
                        buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier)
        self.ex.cursor.trace(lambda _p: CanvasTarget(self.scene, *position),
            round(self.ex.presentation.timing.drag * 1000), on_progress=move,
            reduced_motion=self.ex.parameters["reduced_motion"])
        try:
            yield self.ex.wait(lambda: not self.ex.cursor.tracing, "Предпросмотр рамки завершён",
                               self.ex.presentation.timing.drag + 5)
            if self.ex.cursor.trace_error:
                raise RuntimeError(self.ex.cursor.trace_error)
        finally:
            self.ex.cursor.stop()

    def select(self, tour):
        yield from self.tool("universal")
        modifiers = (Qt.KeyboardModifier.AltModifier if tour == "click_create"
                     else Qt.KeyboardModifier.NoModifier)
        before = set(self.canvas.elements_map)
        yield from self.click((185, 185), modifiers=modifiers)
        selected = self.canvas.selection_subject
        self.ex.check("Клик выбрал исходную рамку", self.subject.id, selected.id,
                      matches=selected == self.subject)
        self.ex.check("Выбор не создал рамку", sorted(before), sorted(self.canvas.elements_map),
                      matches=set(self.canvas.elements_map) == before)
        yield from self.edit_body_and_undo()
        if tour == "screph":
            yield from self.resize_and_undo()

    def edit_body_and_undo(self):
        with self.scene.accept_geometry_change():
            yield from self.drag((185, 185, 205, 205))
        moved = self.scene.bounds(self.subject)
        self.ex.check("Перетаскивание переместило выбранную рамку", (100, 100, 220, 220), moved,
                      matches=same_bounds(moved, (100, 100, 220, 220)))
        emit_timing(self.ex, "drag_end", target="Canvas selected body", bounds=list(moved))
        self.scene.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        yield self.ex.settle(self.ex.presentation.timing.key_feedback)
        self.ex.check("Отмена вернула рамку перед следующим жестом", self.EXISTING,
                      self.scene.bounds(self.subject),
                      matches=same_bounds(self.scene.bounds(self.subject), self.EXISTING))

    def resize_and_undo(self):
        # The left edge avoids the relation handle beside the upper-right corner.
        with self.scene.accept_geometry_change():
            yield from self.drag((80, 140, 65, 140))
        resized = self.scene.bounds(self.subject)
        self.ex.check("Перетаскивание границы изменило размер", (65, 80, 200, 200), resized,
                      matches=same_bounds(resized, (65, 80, 200, 200)))
        emit_timing(self.ex, "drag_end", target="Canvas selection edge", bounds=list(resized))
        self.scene.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        yield self.ex.settle(self.ex.presentation.timing.key_feedback)
        self.ex.check("Отмена размера восстановила общую рамку", self.EXISTING,
                      self.scene.bounds(self.subject),
                      matches=same_bounds(self.scene.bounds(self.subject), self.EXISTING))

    def create(self, tour):
        yield from self.tool("universal")
        bounds = self.CREATION_BOUNDS[tour]
        modifiers = Qt.KeyboardModifier.NoModifier
        hold = Qt.Key.Key_C if tour == "screph" else None
        before = set(self.canvas.elements_map)
        if tour == "screph":
            # Show the ambiguous body gesture before and after its temporary
            # create override; these frames let reviewers inspect the HUD.
            self.scene.view.setFocus(Qt.FocusReason.OtherFocusReason)
            yield from self.point(185, 185)
            self._mouse(QEvent.Type.MouseMove, (185, 185), button=Qt.MouseButton.NoButton,
                        buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier)
            yield self.ex.settle(self.ex.presentation.timing.feedback)
            if self.ex.parameters["screenshots"]:
                self.ex.screenshot("profile-screph-hover-hud")
            yield from self.point(130, 130)
            self._mouse(QEvent.Type.MouseMove, (130, 130), button=Qt.MouseButton.NoButton,
                        buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier)
            yield self.ex.settle(self.ex.presentation.timing.feedback)
            if self.ex.parameters["screenshots"]:
                self.ex.screenshot("profile-screph-hover-edit")
        if hold is not None:
            QTest.keyPress(self.scene.view, hold)
            feedback_receipt = present_key_press(self.scene.view, hold)
        try:
            if hold is not None:
                # Focus and key dispatch can clear hover; a normal pointer move
                # asks Canvas to present the effective held-key action.
                self._mouse(QEvent.Type.MouseMove, (130, 130), button=Qt.MouseButton.NoButton,
                            buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier)
                yield self.ex.settle(self.ex.presentation.timing.key_feedback)
                hint = self.scene.view.cursor_action_hint
                hud_state = {"pointer_active": hint.pointer_active, "visible": hint.isVisible(),
                             "key": hint.hint.key if hint.hint is not None else "",
                             "create_over": self.canvas.interaction_policy.create_over}
                self.ex.final_evidence["screph_held_create_hud"] = hud_state
                self.ex.check("HUD показывает создание при удержании C", True,
                              hud_state, matches=bool(hud_state["pointer_active"]
                                                      and hud_state["visible"]
                                                      and hud_state["key"] == "C"
                                                      and hud_state["create_over"]))
                if self.ex.parameters["screenshots"]:
                    self.ex.screenshot("profile-screph-hover-create")
            if tour == "click_create":
                yield from self.click(bounds[:2])
                # Preview uses an ordinary move with no mouse buttons.
                yield from self.hover_to(bounds[:2], bounds[2:])
                yield from self.click(bounds[2:])
            else:
                yield from self.drag(bounds, modifiers=modifiers)
        finally:
            if hold is not None:
                QTest.keyRelease(self.scene.view, hold)
                release_presented_input(feedback_receipt)
        added = set(self.canvas.elements_map) - before
        self.ex.check("Жест создал одну новую рамку", 1, len(added), matches=len(added) == 1)
        self.ex.check("Исходная рамка сохранена", True, self.subject.id in self.canvas.elements_map,
                      matches=self.subject.id in self.canvas.elements_map)
        created_id = next(iter(added))
        created_bounds = self.scene.bounds(self.scene.subject("ordinary", created_id))
        duplicates = [identity for identity in before if same_bounds(
            created_bounds, self.scene.bounds(self.scene.subject("ordinary", identity)))]
        self.ex.check("Новая рамка не повторяет существующий контур", [], duplicates,
                      matches=not duplicates)
        if hold is not None:
            emit_timing(self.ex, "key_end", target="Temporary C", mode=self.canvas.mode.value)
        if tour != "click_create":
            emit_timing(self.ex, "drag_end", target="Canvas new rectangle", bounds=list(created_bounds))
        return created_id


def canvas_tool_tours(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", "Инструменты Canvas"))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                 viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    scene = ex.tour_scene = ToolTourScene(ex)
    tour = tour_of(ex.scenario_id)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"), tours=[])
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)
    outcome = yield from attempt_scene(ex, tour, tour, lambda: scene.prepare_tour(tour))
    if isinstance(outcome, SceneFailure):
        ex.recording.close()
        return
    for key, title, visible, spoken in SCENES[tour]:
        scene_key = f"{tour}.{key}"
        values = scene_values(ex, scene_key, {"title": QCoreApplication.translate('ApplicationTestLabCatalog', title), "visual_text": QCoreApplication.translate('ApplicationTestLabCatalog', visible),
                              "speech_text": QCoreApplication.translate('ApplicationTestLabCatalog', spoken)})
        ex.recording.start_step({"id": scene_key}, values["speech_text"], record=True)
        def action():
            yield ex.settle(.3)
            if key == "select":
                yield from scene.select(tour)
            else:
                created = yield from scene.create(tour)
                ex.final_evidence["tours"].append({"tour": tour, "created_id": created})
        outcome = yield from attempt_scene(ex, scene_key, values["title"], lambda: run_scene(
            ex, scene_key, action, defaults=values,
            present=lambda current: ex.presentation.present(current["title"], current["visual_text"]),
            completed=ex.overlay.description_finished.emit))
        if isinstance(outcome, SceneFailure):
            ex.recording.end_step()
            continue
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(ex.presentation.timing.reading_seconds(values["visual_text"]))
        if ex.parameters["screenshots"]:
            ex.screenshot(f"profile-{tour}-{key}")
        ex.recording.end_step()
    ex.recording.close()
