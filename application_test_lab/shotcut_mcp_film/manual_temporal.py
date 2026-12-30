"""Real scoped Qt gestures and CV jobs, optionally captured over their full duration."""
from hashlib import sha256
from pathlib import Path
import json

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QApplication, QMessageBox, QMenu
from shiboken6 import isValid

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.recording import TourRecording, image_digest
from application_test_lab.guided_tour.overlay import CanvasTarget
from application_test_lab.journeys import cv
from application_test_lab.cnc_vision.popup_presentation import ProcessingPresentation
from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
from application_test_lab.journeys.shotcut_project_edit import select
from screen_selector.selector.domain.selection_subject import SelectionSubject
from .presentation import close_recording


MINIMUM_SECONDS = {"reopen_result": 20., "manual_region": 14., "ocr_language": 14., "roi_change": 13., "threshold": 20.}


def host(ex, widget):
    ex.host = widget
    if ex.presentation is not None:
        ex.presentation.set_host(widget)


def click(ex, widget, *, position=None):
    if ex.presentation is not None:
        if isinstance(widget, QMenu):
            # Like the existing popup presentation owner: cursor hit testing
            # uses the independent native popup, while capture retains Selector.
            from application_test_lab.demo_gestures import click_widget
            previous = ex.presentation.cursor.parentWidget()
            try:
                yield from click_widget(ex.presentation, widget, move=lambda target: ex.presentation.point(
                    target, position=position), host=widget, position=position, feedback=False,
                    before_release=lambda: ex.presentation.cursor.set_host(previous))
            finally:
                if isValid(previous):
                    ex.presentation.cursor.set_host(previous)
        else:
            yield from ex.presentation.click(widget, position=position)
    else:
        if position is None:
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        else:
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position())
        yield ex.settle()


def select_bound(ex, element):
    """Use the existing frame-menu action, which restores its bound recipe."""
    center = ((element.x1+element.x2)/2, (element.y1+element.y2)/2)
    if ex.presentation is not None:
        yield from ex.presentation.point(ex.scene.view, position=lambda: ex.scene.point(*center))
    yield from select(ex, element)
    before = cv.run_ids(ex, SelectionSubject.element(element.id))
    ex.scene.click(*center, button=Qt.MouseButton.RightButton)
    yield ex.wait(lambda: isinstance(QApplication.activePopupWidget(), QMenu), "Открыто меню области")
    menu = QApplication.activePopupWidget()
    action = next((item for item in menu.actions() if item.objectName() == "calculateAndApplyDeferredCV"), None)
    if action is None or not action.isEnabled():
        raise AssertionError("The actual frame menu has no enabled bound-CV action")
    yield from click(ex, menu, position=lambda: menu.actionGeometry(action).center())
    yield ex.wait(lambda: not cv.jobs(ex).is_running and bool(
        cv.run_ids(ex, SelectionSubject.element(element.id))-before), "Меню восстановило и рассчитало схему области", 90)


def choose(ex, widget, value):
    index = widget.findData(value)
    if index < 0:
        raise AssertionError("Missing exact Qt choice: " + str(value))
    if ex.presentation is not None:
        yield from ex.presentation.choose(widget, value)
    else:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        yield ex.wait(lambda: widget.view().isVisible(), "Открыт настоящий список выбора")
        model_index = widget.model().index(index, widget.modelColumn(), widget.rootModelIndex())
        widget.view().scrollTo(model_index)
        yield ex.settle()
        QTest.mouseClick(widget.view().viewport(), Qt.MouseButton.LeftButton,
                         pos=widget.view().visualRect(model_index).center())
        yield ex.settle()
    ex.check("Qt выбрал точное значение", value, widget.currentData(), matches=widget.currentData() == value)


def drag(ex, start, end):
    """The same real Canvas mouse events; only recording interpolates their travel."""
    if ex.presentation is not None:
        duration = ex.presentation.cursor.point(lambda: CanvasTarget(ex.scene, *start),
            round(ex.presentation.timing.pointer_move * 1000), reduced_motion=False) / 1000
        yield ex.settle(duration)
        ex.presentation.cursor.finish_point()
    ex.scene.move(*start)
    ex.scene.press(*start, immediate=True)
    if ex.presentation is None:
        ex.scene.move(*end, held=True)
    else:
        def position(progress):
            return tuple(a + (b-a)*progress for a, b in zip(start, end))
        ex.presentation.cursor.trace(lambda p: CanvasTarget(ex.scene, *position(p)),
            round(ex.presentation.timing.drag * 1000),
            on_progress=lambda p: ex.scene.move(*position(p), held=True), reduced_motion=False)
        yield ex.wait(lambda: not ex.presentation.cursor.tracing, "Qt drag завершён", 10)
        if ex.presentation.cursor.trace_error:
            raise RuntimeError(ex.presentation.cursor.trace_error)
    ex.scene.release(*end, immediate=True)
    yield ex.settle()


def parameter(ex, step_id, key, value):
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode
    editor = ex.panel.pipeline_editor.linear_editor
    single = get_current_algo_ui_mode(ex.panel) == "single_method"
    if single:
        dialog = None
        control = ex.panel.method_params_editor._widgets[key]
        ex.selector.cv_panel_scroll.ensureWidgetVisible(control)
    else:
        editor.reveal_step(step_id)
        card = editor.step_presentation_widget(step_id)
        ex.selector.cv_panel_scroll.ensureWidgetVisible(card.settings_btn)
        yield from click(ex, card.settings_btn)
        yield ex.wait(lambda: step_id in editor._step_settings_windows, "Открыты настоящие параметры CV")
        dialog = editor._step_settings_windows[step_id]
        control = dialog._widgets[key]
        host(ex, dialog)
    widget = control.primary_widget() if hasattr(control, "primary_widget") else control
    if dialog is not None:
        dialog._scroll.ensureWidgetVisible(widget)
    if isinstance(widget, QComboBox):
        yield from choose(ex, widget, value)
    else:
        yield from click(ex, widget)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        for character in str(value):
            QTest.keyClicks(widget, character)
            if ex.presentation is not None:
                ex.presentation.cursor.key_pulse(character)
                yield ex.settle(ex.presentation.timing.typing_character)
    QTest.keyClick(widget, Qt.Key.Key_Tab)
    yield ex.settle()
    actual = (ex.panel.method_params_editor.get_params()[key] if single else
              next(step for step in editor.get_spec().steps if step.id == step_id).params[key])
    ex.check("События ввода изменили рецепт владельца", value, actual, matches=actual == value)
    if ex.presentation is not None:
        yield ex.settle(ex.presentation.timing.feedback)
    host(ex, ex.selector)
    if dialog is not None:
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        yield ex.wait(lambda: not isValid(dialog) or not dialog.isVisible(), "Редактор параметров закрыт")
    yield ex.settle()


def compute(ex, element, label):
    before = cv.run_ids(ex, SelectionSubject.element(element.id))
    yield ex.wait(lambda: not cv.jobs(ex).is_running and ex.panel.apply_now_btn.isEnabled(), "CV готов к Apply")
    ex.selector.cv_panel_scroll.ensureWidgetVisible(ex.panel.apply_now_btn)
    packets = []
    def completed(request, result, publication):
        packets.append((request, result, publication))
    cv.jobs(ex).completed.connect(completed)
    try:
        yield from click(ex, ex.panel.apply_now_btn)
        yield ex.wait(lambda: not cv.jobs(ex).is_running and bool(
            cv.run_ids(ex, SelectionSubject.element(element.id))-before), "Настоящий CV сохранил новый результат", 90)
    finally:
        cv.jobs(ex).completed.disconnect(completed)
    observation = ex.panel._published_result_observation
    packet = next((item for item in packets if item[1].request.job_id == observation.job_id), None)
    if packet is None or not packet[2].accepted:
        raise AssertionError("No accepted exact CV publication")
    request, result, publication = packet
    mask = np.array(ex.panel.last_mask, copy=True) if ex.panel.last_mask is not None else None
    row = {"job_id": observation.job_id, "recipe_hash": request.execution_recipe_hash,
           "source": request.execution_recipe().lineage.to_dict(), "accepted": publication.accepted,
           "text": str(result.value.frame.text or ""),
           "nonzero": int(np.count_nonzero(mask)) if mask is not None else None}
    ex.final_evidence.setdefault("manual_runs", {})[label] = row
    ex.screenshot(label)
    return mask


def begin(ex, stage):
    ex._manual_stage_started = ex.clock.elapsed()
    if ex.recording is not None:
        ex.recording.start_step({"id": stage}, stage, record=True)


def end(ex, stage):
    host(ex, ex.selector)
    if ex.recording is not None:
        # The narration takes 14, 14, 13 and 20 seconds. Keep the real
        # completed state visible after the actual gestures, never fake input.
        remaining = MINIMUM_SECONDS[stage] - (ex.clock.elapsed()-ex._manual_stage_started)
        if remaining > 0:
            yield ex.settle(remaining)
        ex.recording.check()
        ex.recording.end_step()
    ex.screenshot(stage + "-completed")


def empty_owned_project(ex):
    """Normal New Project lifecycle, solely for the disposable starting state."""
    timer = QTimer(ex)
    timer.setInterval(25)
    def discard_owned_setup():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QMessageBox) and dialog.parentWidget() is ex.selector:
            buttons = [button for button in dialog.buttons()
                       if dialog.buttonRole(button) == QMessageBox.ButtonRole.DestructiveRole]
            if len(buttons) == 1:
                QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    timer.timeout.connect(discard_owned_setup)
    timer.start()
    try:
        ex.selector.action_handler.initiate_new_project()
    finally:
        timer.stop()
        timer.deleteLater()
    if ex.canvas.elements_map:
        raise AssertionError("Normal New Project did not prepare an empty owned Canvas")


def manual_journey(ex):
    from i18n.translation_manager import get_translation_manager
    actual_platform = QGuiApplication.platformName()
    ex.final_evidence["qt_platform"] = actual_platform
    if actual_platform != ex.parameters["manual_platform"]:
        raise RuntimeError("Explicit capture platform mismatch: expected " + ex.parameters["manual_platform"]
                           + ", actual " + actual_platform)
    path = Path(ex.parameters["project_path"]).resolve(strict=True)
    if not path.is_relative_to(ex.context.workspace_root) or sha256(path.read_bytes()).hexdigest() != ex.parameters["project_sha256"]:
        raise ValueError("Disposable manual project integrity mismatch")
    ex.parameters["narration_enabled"] = False
    yield from prepare_cv_runtime(ex)
    ex.preserve_setting("cv.ocr.tesseract_path", str(Path(ex.parameters["tesseract_path"]).resolve(strict=True)))
    manager = get_translation_manager()
    ex.defer(manager.change_language, manager.get_current_language(), persist=False)
    if not manager.change_language("ru_RU", persist=False):
        raise RuntimeError("Russian interface unavailable")
    if not ex.canvas.load_project(str(path)):
        raise RuntimeError("Cannot load real Shotcut project")
    ex.selector.showNormal()
    ex.selector.resize(1760, 1000)
    ex.selector.resizeDocks([ex.selector.capture_dock], [450], Qt.Orientation.Vertical)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    yield ex.settle()
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    elements = {element.name: element for element in ex.canvas.elements_map.values()}
    ex.check("Исходные объекты открыты", 3, len(elements), matches=set(elements) == set(NAMES))
    pixels = image_digest(ex.canvas.image_source.image)
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.recording, ex.presentation = None, None
    ex.final_evidence.update(workflow_route="manual_temporal", platform=actual_platform,
        input_provenance="injected QWidget/QTest events in a real isolated Qt composition",
        os_input=False, physical_input_qualified=False, original_project_sha256=ex.parameters["project_sha256"])
    empty_owned_project(ex)
    if ex.parameters["record_video"]:
        ex.presentation = ProcessingPresentation(ex, ex.selector)
        ex.recording = TourRecording(ex, video=True, viewport=(1920, 1080), fps=12)
        ex.defer(close_recording, ex.recording)

    begin(ex, "reopen_result")
    if ex.presentation is not None:
        ex.presentation.overlay.badge.setText("Сохранённый проект встроенного агента")
        ex.presentation.overlay.badge.show()
    if not ex.canvas.load_project(str(path)):
        raise RuntimeError("Recorded result could not reopen through its current owner")
    yield ex.settle()
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    elements = {element.name: element for element in ex.canvas.elements_map.values()}
    from screen_selector.cv.deferred_binding import element_binding
    bindings = {}
    for name in NAMES:
        element = elements[name]
        if ex.presentation is not None:
            yield from ex.presentation.point(ex.scene.view, position=lambda e=element: ex.scene.point(
                (e.x1+e.x2)/2, (e.y1+e.y2)/2))
        yield from select_bound(ex, element)
        binding = element_binding(element)
        ex.check("Сохранённая схема доступна у объекта", True, bool(binding), matches=bool(binding))
        bindings[name] = binding
        if ex.presentation is not None:
            visible_editor = (ex.panel.pipeline_editor if binding["mode"] == "Pipeline"
                              else ex.panel.method_params_editor)
            ex.selector.cv_panel_scroll.ensureWidgetVisible(visible_editor)
            yield ex.settle()
            yield from ex.presentation.point(visible_editor)
            yield ex.settle(ex.presentation.timing.feedback)
    ex.final_evidence["recorded_result"] = {
        "provenance": "recorded-result", "model_requests": 0, "creation_replayed": False,
        "owner": "Canvas.load_project", "label": "Сохранённый проект встроенного агента",
        "source_project": str(path), "source_sha256": ex.parameters["project_sha256"], "bindings": bindings}
    yield from end(ex, "reopen_result")
    if ex.presentation is not None:
        ex.presentation.overlay.badge.hide()

    begin(ex, "manual_region")
    intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    yield from choose(ex, intent, "element")
    yield from click(ex, ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect"))
    before = set(ex.canvas.elements_map)
    yield from drag(ex, (560, 210), (686, 242))
    yield ex.wait(lambda: len(set(ex.canvas.elements_map)-before) == 1, "Рамка создана настоящим drag")
    added = ex.canvas.elements_map[next(iter(set(ex.canvas.elements_map)-before))]
    # Canvas→widget coordinates are integer pixels after fit-to-image scaling.
    # Preserve the actual owner geometry; do not rewrite it to the requested box.
    ex.check("Геометрия созданной рамки", [560,210,686,242], [added.x1,added.y1,added.x2,added.y2],
        matches=all(abs(actual-expected) <= 1 for actual, expected in
                    zip([added.x1,added.y1,added.x2,added.y2], [560,210,686,242])))
    ex.final_evidence["manual_region"] = {"id": added.id, "name": added.name, "bounds": [added.x1,added.y1,added.x2,added.y2]}
    yield from end(ex, "manual_region")

    export = elements["export_button"]
    yield from select_bound(ex, export)
    ocr_step = next(step for step in ex.panel.pipeline_editor.get_spec().steps if step.type == "text_ocr")
    yield from parameter(ex, ocr_step.id, "language", "eng")
    yield from compute(ex, export, "ocr-before")
    begin(ex, "ocr_language")
    yield from parameter(ex, ocr_step.id, "language", "rus+eng")
    yield from compute(ex, export, "ocr-russian")
    text = ex.final_evidence["manual_runs"]["ocr-russian"]["text"]
    ex.check("Выбранный язык прочитал Экспорт", "Экспорт", text, matches="экспорт" in text.casefold())
    yield from end(ex, "ocr_language")

    green = elements["green_scene"]
    yield from select_bound(ex, green)
    begin(ex, "roi_change")
    ex.scene.tool("universal")
    bounds = [green.x1,green.y1,green.x2,green.y2]
    middle = (green.y1+green.y2)/2
    with ex.scene.accept_geometry_change():
        yield from drag(ex, (green.x1,middle), (green.x1-20,middle))
        ex.scene.click(30,30)
    green = ex.canvas.elements_map[green.id]
    ex.check("Граница ROI сдвинута мышью", [bounds[0]-20,*bounds[1:]], [green.x1,green.y1,green.x2,green.y2],
        matches=all(abs(actual-expected) <= 1 for actual, expected in
                    zip([green.x1,green.y1,green.x2,green.y2], [bounds[0]-20,*bounds[1:]])))
    yield from select(ex, green)
    normal = yield from compute(ex, green, "roi-expanded")
    yield from end(ex, "roi_change")

    begin(ex, "threshold")
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode
    if get_current_algo_ui_mode(ex.panel) == "single_method":
        step_id, original = "", ex.panel.method_params_editor.get_params()["v_min"]
    else:
        hsv = next(step for step in ex.panel.pipeline_editor.get_spec().steps if step.type == "hsv_mask")
        step_id, original = hsv.id, hsv.params["v_min"]
    yield from parameter(ex, step_id, "v_min", 255)
    empty = yield from compute(ex, green, "threshold-empty")
    ex.check("Порог 255 опустошил маску", 0, int(np.count_nonzero(empty)), matches=empty is not None and not np.count_nonzero(empty))
    yield from parameter(ex, step_id, "v_min", original)
    restored = yield from compute(ex, green, "threshold-restored")
    ex.check("Возврат порога воспроизвёл маску", True, np.array_equal(normal,restored), matches=np.array_equal(normal,restored))
    yield from end(ex, "threshold")
    ex.check("Исходный снимок не изменился", pixels, image_digest(ex.canvas.image_source.image),
        matches=pixels == image_digest(ex.canvas.image_source.image))
    if ex.recording is not None:
        close_recording(ex.recording)
        ex.final_evidence["movie_manifest"] = str(ex.output / "movie.json")


NAMES = ("green_scene", "source_controls", "export_button")
