"""An Explorer still and real Windows-context controls, without live automation."""
from hashlib import sha256
import json
from pathlib import Path
import shutil

from PySide6.QtGui import QImage
from shiboken6 import isValid

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from application_test_lab.guided_tour.panel_focus import FullSourceFraming
from application_test_lab.guided_tour.recording import image_digest


class WindowStory:
    def __init__(self, ex):
        self.ex = ex
        self.dialog = None
        self.capture_scope = None
        self.original_mode = ex.selector.program_mode_combo.currentData()
        ex.defer(self.close)

    def prepare(self):
        ex = self.ex
        assets = Path(__file__).resolve().parents[2] / "experiments/intro_film/assets"
        receipt = json.loads((assets / "explorer.json").read_text("utf-8-sig"))
        source = assets / "explorer.png"
        if sha256(source.read_bytes()).hexdigest() != receipt["sha256"]:
            raise ValueError("Explorer screenshot no longer matches its reviewed source")
        target = ex.output / "explorer.png"
        shutil.copyfile(source, target)
        self.image = QImage(str(target))
        if self.image.isNull() or (self.image.width(), self.image.height()) != (receipt["width"], receipt["height"]):
            raise ValueError("Explorer screenshot dimensions changed")
        self.capture_scope = ex.navigation.capture_scope = OwnedPhotoCaptureScope(ex, audit_name="film_explorer")
        self.capture_scope.replace_photo(target)
        capture = ex.selector.screen_capture_widget
        capture.go_to_frame(0)
        tabs = ex.selector.capture_tabs
        for index in range(tabs.count()):
            page = tabs.widget(index)
            if page is capture or page.isAncestorOf(capture):
                tabs.setCurrentIndex(index)
                break
        expected = image_digest(self.image)
        yield ex.wait(lambda: image_digest(ex.canvas.image_source.image) == expected,
                      "На холсте открыт снимок Проводника", 20)
        ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
        self.framing = FullSourceFraming(ex, (self.image.width(), self.image.height()))
        self.framing.fit()
        self.framing.install()
        self.capture_scope.set_framing(self.framing)
        yield ex.wait(self.framing.visible, "Проводник целиком виден на холсте", 10)
        ex.final_evidence["explorer_automation"] = dict(
            performed_in_this_show=False, action_recording_started=False,
            status="screenshot_and_native_controls", screenshot=str(target),
            screenshot_sha256=receipt["sha256"], windows_metadata_collected=False)

    def canvas(self):
        ex = self.ex
        yield from ex.presentation.panel_focus.restore()
        # The point is in the reviewed image's Search box, mapped by the Canvas.
        yield from ex.presentation.point(ex.scene.view,
            position=lambda: ex.scene.point(1210, 82))
        return [ex.final_evidence["explorer_automation"]]

    def mode(self):
        combo = self.ex.selector.program_mode_combo
        yield from self.ex.presentation.choose(combo, "gui_automation")
        yield self.ex.wait(lambda: combo.currentData() == "gui_automation",
                          "Выбран режим автоматизации интерфейсов", 10)
        return [dict(program_mode=combo.currentData())]

    def settings(self):
        ex = self.ex
        view = ex.selector.screen_capture_widget.controller.view
        if view._advanced_settings_window is not None:
            raise RuntimeError("Настройки захвата уже открыты другим действием")
        yield from ex.presentation.click(view.ui_manager.advanced_settings_btn)
        yield ex.wait(lambda: view._advanced_settings_window is not None,
                      "Открыты настройки захвата", 10)
        self.dialog = view._advanced_settings_window
        ex.set_host(self.dialog)
        # This dialog stages changes; closing it discards the demonstration.
        yield from ex.presentation.choose(self.dialog.editor.source_type_combo, "screen")
        yield from ex.presentation.choose(self.dialog.recording_strategy_combo, "action_sequence")
        return [dict(source="screen", recording_strategy="action_sequence", settings_applied=False)]

    def context(self):
        ex = self.ex
        if self.dialog is None or not isValid(self.dialog):
            raise RuntimeError("Не открыта панель параметров записи")
        controls = self.dialog.automation_context_settings
        checkbox = controls.capture_windows_ui_checkbox
        if checkbox.isChecked():
            yield from ex.presentation.point(checkbox)
        else:
            yield from ex.presentation.click(checkbox)
        if not checkbox.isVisible() or not checkbox.isChecked():
            raise AssertionError("Переключатель контекста Windows UI не показан")
        if ex.parameters.get("screenshots"):
            ex.screenshot("windows-ui-context-control")
        yield ex.settle(ex.presentation.timing.result_hold)
        yield from ex.presentation.point(controls.agent_export_mode_combo)
        ex.final_evidence["explorer_automation"].update(
            native_capture_panel_shown=True, windows_ui_checkbox_shown=True,
            recording_strategy_shown="action_sequence", settings_applied=False)
        return [ex.final_evidence["explorer_automation"]]

    def finish(self):
        ex = self.ex
        if self.dialog is not None and isValid(self.dialog):
            # Detach the shared cursor before Qt deletes its former host.
            ex.set_host(ex.selector)
            self.dialog.reject()
            self.dialog = None
        if ex.selector.program_mode_combo.currentData() != self.original_mode:
            yield from ex.presentation.choose(ex.selector.program_mode_combo, self.original_mode)
        if self.capture_scope is not None:
            self.capture_scope.close()
        yield from ex.presentation.panel_focus.restore()

    def close(self):
        ex = self.ex
        if self.dialog is not None and isValid(self.dialog):
            ex.set_host(ex.selector)
            self.dialog.reject()
            self.dialog = None
        combo = ex.selector.program_mode_combo
        if combo.currentData() != self.original_mode:
            combo.setCurrentIndex(combo.findData(self.original_mode))


def select_photo(ex, index, *, dwell=True):
    """Click the native marker; then prove that Capture delivered its pixels."""
    from application_test_lab.applied_capture_demo.navigation import compact_marker_point
    from application_test_lab.journeys.timeline_layout import _move_desktop_pointer

    capture = ex.selector.screen_capture_widget
    if capture.get_frame_count() != 3:
        raise RuntimeError("На таймлайне нет трёх исходных фотографий")
    timeline = capture.get_timeline_presentation_host()
    strip = timeline.timeline_canvas
    viewport = ex.selector.active_scroll_area.viewport()
    _move_desktop_pointer(viewport, viewport.rect().center())
    yield ex.wait(lambda: strip.compact_navigation_snapshot()["collapsed"],
                  "Показана компактная полоса трёх кадров", 5)
    snapshot = strip.compact_navigation_snapshot()
    if snapshot["visible_start"] != 0 or snapshot["visible_end"] != 2:
        yield from ex.presentation.click(timeline.zoom_controls.fit_content_button)
    yield from ex.presentation.click(strip,
        position=lambda: compact_marker_point(strip, index, 3))
    expected = image_digest(QImage(str(ex.navigation.inputs[index].path)))
    yield ex.wait(lambda: image_digest(ex.canvas.image_source.image) == expected,
                  "Выбран исходный кадр " + str(index + 1), 15)
    ex.navigation.framing.fit()
    yield from ex.presentation.panel_focus.restore()
    if dwell:
        yield ex.settle(ex.presentation.timing.result_hold)
    row = dict(index=index, sha256=ex.navigation.inputs[index].sha256,
               navigation="native_timeline_marker_click")
    ex.final_evidence.setdefault("lighting_frame_selections", []).append(row)
    return [row]
