"""Reviewed local PythonCode demonstration through the real processing panel controls."""

from __future__ import annotations

import hashlib
from time import monotonic

import numpy as np
from PySide6.QtCore import QTimer, Qt, QT_TRANSLATE_NOOP
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QWidget,
)
from shiboken6 import isValid

from application_test_lab.narration import finish_speaking
from application_test_lab.demo_timing import emit_timing
from application_test_lab.guided_tour.overlay import CanvasTarget
from application_test_lab.guided_tour.visibility import input_point
from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog
from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget

from .base import LiveJourneyExecution
from .cv import apply, configure, jobs, run_ids, source


def prepare_code_runtime(ex):
    """Verify the explicitly configured Lab Python and restore its CV policy later."""
    from pathlib import Path
    from runtime.dependencies import RuntimeDependencyService
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python
    from .explorer_items_runtime import require_disposable_settings, probe_cv_python
    from .llm_services import worker
    settings = require_disposable_settings(ex)
    probe = yield from worker(ex, lambda: probe_cv_python(
        ex.context.python_executable, ex.output / "cv-runtime-preflight",
        should_stop=lambda: ex.cancel_requested), operation="custom_code.cv_runtime_preflight")
    service = RuntimeDependencyService(settings_manager=settings)
    ex.preserve_setting("runtime_dependencies.components", service.load_policy())
    service.set_component_custom_path("cv.runtime", probe["python_executable"])
    service.set_component_enabled("cv.runtime", True)
    actual = selected_cv_python(panel=ex.panel)
    if Path(actual).resolve() != Path(probe["python_executable"]).resolve():
        raise RuntimeError("CV owner did not select the verified Lab Python")
    ex.final_evidence["cv_runtime_preflight"] = dict(
        probe, runtime_id="cv.runtime", owner_python_executable=actual,
        restoration_registered=True)


def frame_source(ex):
    """Fit the real raster after dock layout settles, before drawing on it."""
    from types import SimpleNamespace
    from application_test_lab.guided_tour.panel_focus import FullSourceFraming
    state = ex.scene.view.raster_surface_state()
    framing = FullSourceFraming(SimpleNamespace(
        selector=ex.selector, scene=ex.scene, panel_focus=ex.presentation.panel_focus),
        (state.width, state.height))
    yield ex.settle()
    framing.fit()
    yield ex.wait(framing.visible, "Entire custom operation source is visible in Canvas")
    return framing


CODE_DESCRIPTIONS = (
    ('code.source', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Вход: тёплый цвет и белый участок'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'На изображении есть цветная деталь и белый участок. Обведём область обработки. Этот пример проверяет порог красного канала, а не распознаёт красные предметы.')),
    ('code.contract', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Маска и число пикселей'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Оставляем два выхода: маску и текст с числом выбранных пикселей. Входное изображение поступает в формате BGR; красный канал находится на третьей позиции. В этом примере используем подготовленный код. Для своей операции его можно написать вручную или отдельно запросить генерацию и проверить результат.')),
    ('code.editor', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Что делает условие в коде'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Условие выбирает пиксели, у которых красный канал выше 180. Белый пиксель тоже проходит: у него все три канала высокие. Значение маски — 255 для выбранного пикселя и 0 для остальных.')),
    ('code.library', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Сохранить и загрузить операцию'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Сохраняем операцию и выбираем её из библиотеки. Проверяем сохранность кода. После загрузки разрешение на выполнение нужно дать заново; одна запись в библиотеке не разрешает запуск.')),
    ('code.run', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Разрешить и выполнить просмотренный код'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'После просмотра разрешаем явное выполнение и запускаем расчёт. Пользовательский Python выполняется с вашими правами; отдельный процесс не делает его защитной песочницей. Проверим маску по фактическому входу и сравним число пикселей с текстовым выходом.')),
    ('code.result', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Проверить белый участок в маске'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Белый участок вошёл в маску вместе с цветной деталью. Это ожидаемый результат порога одного канала. Рассматриваем результат в панели компьютерного зрения и сохранённую маску у той же области Canvas.')),
)


CODE_SOURCE = """import numpy as np


def process(inputs):
    mask = (inputs[\"image\"][:, :, 2] > 180).astype(np.uint8) * 255
    return {\"mask\": mask, \"text\": str(int(np.count_nonzero(mask)))}
"""


_DESCRIPTION_BY_KEY = {key: (title, text) for key, title, text in CODE_DESCRIPTIONS}


def _describe(ex: LiveJourneyExecution, key: str):
    describe = getattr(ex, "describe", None)
    if callable(describe):
        result = describe(key)
        if result is not None:
            yield from result
        return
    title, text = _DESCRIPTION_BY_KEY[key]
    presentation = getattr(ex, "presentation", None)
    if presentation is not None:
        presentation.present(title, text)
    yield ex.settle(0.2 * 100 / ex.parameters.get("speed_percent", 100))


def _finish_description(ex):
    finish = getattr(ex, "finish_description", None)
    if callable(finish):
        yield from finish()
    else:
        yield from finish_speaking(ex)


def _fill_text(ex: LiveJourneyExecution, editor, text: str):
    presentation = ex.presentation
    yield from presentation.point(editor)
    QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=input_point(editor, presentation.host))
    editor.selectAll()
    if hasattr(editor, "insertPlainText"):
        editor.insertPlainText(text)
    else:
        editor.insert(text)
    yield ex.settle(presentation.timing.feedback)
    actual = editor.toPlainText() if hasattr(editor, "toPlainText") else editor.text()
    ex.check("Demo text was entered into the visible editor", text, actual,
             matches=actual == text)
    emit_timing(ex, "typing_end", target=editor.objectName(), length=len(text))


def prepare_subject(
    ex: LiveJourneyExecution,
    bounds: tuple[int, int, int, int] = (10, 10, 620, 340),
):
    """Create one real Canvas region with the guided-tour cursor and gesture."""

    from PySide6.QtWidgets import QComboBox

    presentation = ex.presentation
    if presentation.panel_focus is not None:
        yield from presentation.panel_focus.restore()
    intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    shape = ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
    if intent is None or shape is None:
        raise RuntimeError("Canvas rectangle controls are unavailable")
    yield from presentation.choose(intent, "element")
    if intent.currentData(Qt.ItemDataRole.UserRole) != "element":
        raise RuntimeError("Canvas element intent was not selected")
    emit_timing(ex, "select", target="Canvas creation intent", value="element")
    yield from presentation.click(shape)

    yield from frame_source(ex)

    before = set(ex.canvas.elements_map)
    start, end = bounds[:2], bounds[2:]
    target = CanvasTarget(ex.scene, *start)
    travel_s = presentation.cursor.point(
        lambda: target,
        round(presentation.timing.pointer_move * 1000),
        reduced_motion=ex.parameters.get("reduced_motion", False),
    ) / 1000
    yield ex.settle(travel_s)
    held_point = [float(start[0]), float(start[1])]
    presentation.cursor.click_pulse()
    ex.scene.press(*start)
    try:
        def move(progress: float) -> None:
            held_point[:] = [
                start[0] + (end[0] - start[0]) * progress,
                start[1] + (end[1] - start[1]) * progress,
            ]
            ex.scene.move(*held_point, held=True)

        presentation.cursor.trace(
            lambda progress: CanvasTarget(ex.scene, *(
                a + (b-a)*progress for a, b in zip(start, end, strict=True))),
            round(presentation.timing.drag * 1000),
            on_progress=move,
            reduced_motion=ex.parameters.get("reduced_motion", False),
        )
        yield ex.wait(
            lambda: not presentation.cursor.tracing,
            "Cursor finished drawing the PythonCode ROI",
            presentation.timing.drag + 5,
        )
        if presentation.cursor.trace_error:
            raise RuntimeError(presentation.cursor.trace_error)
        ex.scene.release(*end)
        held_point = None
    finally:
        if presentation.cursor.tracing:
            presentation.cursor.stop()
        if held_point is not None:
            ex.scene.key(Qt.Key.Key_Escape)
            ex.scene.release(*held_point)
    yield ex.wait(
        lambda: len(set(ex.canvas.elements_map) - before) == 1,
        "Animated Canvas gesture created the PythonCode ROI",
    )
    identity = next(iter(set(ex.canvas.elements_map) - before))
    emit_timing(ex, "drag_end", target="Canvas ROI", element_id=identity)
    return ex.scene.subject("ordinary", identity)


def _close_owned_editor(ex: LiveJourneyExecution, settings: ProgrammableOperationSettingsWidget) -> None:
    if not isValid(settings):
        return
    for modal in QApplication.topLevelWidgets():
        if (
            isinstance(modal, CodeMethodEditorDialog)
            and isValid(modal)
            and (modal.parentWidget() is settings or settings.isAncestorOf(modal))
        ):
            modal.reject()


def _editor_timer(ex: LiveJourneyExecution, settings: ProgrammableOperationSettingsWidget, screenshot_path, *, on_ready=None):
    """Present the owned modeless editor until its asynchronous save completes."""

    timer = QTimer(ex)
    timer.setInterval(20)
    return_host = ex.presentation.host
    editor_hold = 3.0 * 100 / ex.parameters.get("speed_percent", 100)
    # Voice length is independent of pointer speed. Keep the normal UI lease
    # bounded, but do not close the code after a three-second display hold.
    maximum_seconds = 180.0 if ex.parameters.get("narration_enabled", False) else max(15.0, editor_hold + 12.0)
    deadline = monotonic() + maximum_seconds
    outcome = {
        "dialog": None,
        "leased_dialog": None,
        "error": "",
        "diagnostics": {},
        "filled": False,
        "fill_operation": None,
        "render_after": 0.0,
        "ready_at": 0.0,
        "finished": False,
        "accept_requested": False,
        "maximum_seconds": maximum_seconds,
    }

    def release_dialog() -> None:
        dialog = outcome["leased_dialog"]
        if dialog is None:
            return
        outcome["leased_dialog"] = None
        guard = getattr(ex.context, "dialog_guard", None)
        release = getattr(guard, "release_dialog", None)
        if callable(release):
            release(dialog)

    def stop() -> None:
        if isValid(timer):
            timer.stop()
        release_dialog()

    def finished(result) -> None:
        # The modeless owner schedules deleteLater on finished. Move both
        # overlays out before its QObject children (including cursor timer)
        # are destroyed; the outer generator resumes on a later event.
        ex.host = return_host
        ex.presentation.set_host(return_host)
        outcome["finished"] = True
        if result != int(QDialog.DialogCode.Accepted) and not outcome["error"]:
            outcome["error"] = "Code method editor closed without publishing its source"
        stop()

    def publication_finished(token, result) -> None:
        outcome["diagnostics"]["publication"] = dict(result)
        if token == outcome["fill_operation"] and result.get("state") == "completed":
            outcome["filled"] = True
        elif (token == outcome["fill_operation"] or outcome["accept_requested"]) and result.get("state") != "completed":
            outcome["error"] = "Code source publication failed: " + str(result.get("error_code") or result.get("state"))
            _close_owned_editor(ex, settings)
            stop()

    def edit() -> None:
        if ex.done or ex.cancel_requested:
            _close_owned_editor(ex, settings)
            stop()
            return
        modal = outcome["dialog"]
        if modal is None:
            modal = next((widget for widget in QApplication.topLevelWidgets()
                          if isinstance(widget, CodeMethodEditorDialog) and isValid(widget)
                          and widget.isVisible()
                          and (widget.parentWidget() is settings or settings.isAncestorOf(widget))), None)
        if modal is None:
            if monotonic() >= deadline:
                outcome["error"] = "Code method editor did not open before its deadline"
                _close_owned_editor(ex, settings)
                stop()
            return
        if not isValid(modal):
            outcome["error"] = "Code method editor was destroyed before publishing its source"
            stop()
            return
        if outcome["dialog"] is None:
            outcome["dialog"] = modal
            modal.finished.connect(finished)
            owner = getattr(modal, "_document_owner", None)
            if owner is not None:
                owner.port.finished.connect(publication_finished)
        if outcome["leased_dialog"] is None:
            guard = getattr(ex.context, "dialog_guard", None)
            defer_dialog = getattr(guard, "defer_dialog", None)
            if not callable(defer_dialog):
                outcome["error"] = "The live dialog guard cannot lease the PythonCode editor"
                modal.reject()
                stop()
                return
            try:
                defer_dialog(modal, min(180.0, maximum_seconds))
                outcome["leased_dialog"] = modal
            except Exception as exc:
                outcome["error"] = f"Could not lease the PythonCode editor: {exc}"
                modal.reject()
                stop()
                return
        host = getattr(modal, "_host", None)
        if host is None:
            outcome["error"] = modal._message.text() or "Screph Code editor is unavailable"
            modal.reject()
            stop()
            return
        try:
            if monotonic() >= deadline:
                raise RuntimeError("Code editor presentation exceeded its deadline: " + modal._message.text())
            if outcome["accept_requested"]:
                return
            bridge = getattr(host, "bridge", None)
            diagnostics_getter = getattr(host, "readiness_diagnostics", None)
            diagnostics = (
                dict(diagnostics_getter())
                if callable(diagnostics_getter)
                else {
                    "bridge_ready": bool(getattr(bridge, "is_ready", False)),
                    "configuration_applied": (
                        getattr(bridge, "applied_configuration", None) is not None
                    ),
                }
                if bridge is not None
                else {"host_without_bridge": True}
            )
            outcome["diagnostics"].update(diagnostics)
            if bridge is not None and not bool(
                diagnostics.get("bridge_ready")
                and diagnostics.get("configuration_applied")
            ):
                if monotonic() >= deadline:
                    detail = ", ".join(
                        f"{key}={value}"
                        for key, value in sorted(diagnostics.items())
                    )
                    raise RuntimeError(
                        "Screph Code editor frontend did not become ready"
                        + (f" ({detail})" if detail else "")
                    )
                return
            if not outcome["filled"]:
                if outcome["fill_operation"] is not None:
                    return
                ex.host = modal
                ex.presentation.set_host(modal)
                # set_text opens another virtual document. The CV owner is
                # bound to the original one: replace its text through the
                # acknowledged native editor port, preserving that identity.
                owner = modal._document_owner
                request = owner.port.execute("replace", owner.document_id, text=CODE_SOURCE)
                outcome["fill_operation"] = request["operation_ref"]
                return
            if host.current_text() != CODE_SOURCE:
                if monotonic() >= deadline:
                    raise RuntimeError("Screph Code editor did not accept the reviewed source")
                return
            if not outcome["render_after"]:
                # The acknowledged editor model precedes WebEngine painting.
                # Yield native timer turns before describing the shown code.
                outcome["render_after"] = monotonic() + ex.presentation.timing.feedback
                return
            if not outcome["ready_at"]:
                if monotonic() < outcome["render_after"]:
                    return
                ready_screenshot = screenshot_path.with_stem(screenshot_path.stem + "-ready")
                if not modal.grab().save(str(ready_screenshot), "PNG"):
                    raise RuntimeError("Could not retain the code before its explanation")
                outcome["diagnostics"]["source_ready_screenshot"] = str(ready_screenshot)
                outcome["ready_at"] = monotonic() + editor_hold
                emit_timing(ex, "typing_end", target="PythonCode editor", length=len(CODE_SOURCE))
                if on_ready is not None:
                    on_ready()
                return
            voice = getattr(ex, "demo_narration", None)
            if voice is not None:
                if voice.error:
                    raise RuntimeError(voice.error)
                if voice.busy:
                    return
            if getattr(getattr(ex, "clock", None), "paused", False):
                return
            if monotonic() < outcome["ready_at"]:
                return
            if not modal.grab().save(str(screenshot_path), "PNG"):
                raise RuntimeError("Could not save the PythonCode editor screenshot")
            button = modal._buttons.button(QDialogButtonBox.StandardButton.Ok)
            if button is None or not button.isEnabled():
                raise RuntimeError("PythonCode editor confirmation is unavailable")
            outcome["accept_requested"] = True
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        except Exception as exc:
            outcome["error"] = str(exc)
            modal.reject()
            stop()

    timer.timeout.connect(edit)
    ex.defer(stop)
    ex.defer(_close_owned_editor, ex, settings)
    return timer, outcome


def _result_tile(selector, cv_run_id: str) -> QWidget | None:
    info = getattr(selector, "info_panel_widget", None)
    image_series = getattr(info, "image_series", None)
    if image_series is None:
        return None
    for tile in image_series.findChildren(QWidget, "InfoPanelOutputTile"):
        data = getattr(tile, "_output_data", {})
        if (
            str(data.get("cv_run_id") or "") == cv_run_id
            and str(data.get("kind") or "").lower() == "mask"
        ):
            return tile
    return None


def _tile_preview(tile: QWidget | None) -> QLabel | None:
    preview = getattr(tile, "_preview_label", None)
    if not isinstance(preview, QLabel):
        return None
    pixmap = preview.pixmap()
    return preview if pixmap is not None and not pixmap.isNull() else None


def _present_result(ex: LiveJourneyExecution, cv_run_id: str, mask_digest: str):
    preview = getattr(ex.panel, "preview", None)
    pixmap = preview.pixmap() if isinstance(preview, QLabel) else None
    current_mask = np.asarray(getattr(ex.panel, "last_mask", None))
    current_digest = (
        hashlib.sha256(np.ascontiguousarray(current_mask).tobytes()).hexdigest()
        if current_mask.ndim == 2
        else ""
    )
    if (
        not isinstance(preview, QLabel)
        or pixmap is None
        or pixmap.isNull()
        or current_digest != mask_digest
        or jobs(ex).is_running
    ):
        raise RuntimeError("Processing panel does not show the accepted PythonCode mask")
    yield from ex.presentation.point(preview)
    yield ex.settle(ex.presentation.timing.result_hold)
    cv_screenshot = ex.screenshot("code-method-cv-result")

    side = getattr(ex.selector, "info_dock_tabs", None)
    if side is None:
        raise RuntimeError("Selector InfoPanel is unavailable")
    side.show_information()
    yield ex.wait(
        lambda: _tile_preview(_result_tile(ex.selector, cv_run_id)) is not None,
        "InfoPanel displayed the mask from the accepted PythonCode run",
        10,
    )
    tile_preview = _tile_preview(_result_tile(ex.selector, cv_run_id))
    if tile_preview is None:
        raise RuntimeError("The accepted PythonCode mask is absent from InfoPanel")
    yield from ex.presentation.point(tile_preview)
    yield ex.settle(ex.presentation.timing.result_hold)
    return cv_screenshot


def _remove_demo_preset(title: str) -> None:
    from screen_selector.cv.programmable.library import ProgrammableOperationLibrary

    library = ProgrammableOperationLibrary()
    preset = next((item for item in library.list_presets() if item.title == title), None)
    if preset is not None:
        library.delete(preset.id)


def _threshold_source(ex):
    """A white counterexample makes the single-channel contract observable."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainter
    from screen_selector.selector.domain.image_source import CanvasImageSource
    image = source(ex)
    painter = QPainter(image)
    painter.fillRect(510, 80, 60, 60, Qt.GlobalColor.white)
    painter.end()
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    return image


def code_method_steps(ex: LiveJourneyExecution):
    """Configure, save, reload, authorize and execute one reviewed PythonCode."""

    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    from screen_selector.cv.programmable.contracts import validate_published_source
    from screen_selector.cv.programmable.library import ProgrammableOperationLibrary

    if not isinstance(ex, LiveJourneyExecution):
        raise TypeError("Code method demonstrations require LiveJourneyExecution")
    if getattr(ex, "presentation", None) is None:
        raise RuntimeError("The PythonCode demonstration requires DemoPresentation")

    source_path = ex.output / "reviewed_code_method.py"
    source_path.write_text(CODE_SOURCE, encoding="utf-8", newline="\n")
    source_digest = hashlib.sha256(CODE_SOURCE.encode("utf-8")).hexdigest()
    title = f"Порог красного канала {ex.output.name}"
    ex.defer(_remove_demo_preset, title)

    yield from prepare_code_runtime(ex)
    yield from configure(ex)
    _threshold_source(ex)
    if ex.presentation.panel_focus is not None:
        yield from ex.presentation.panel_focus.restore()
    yield from ex.presentation.point(ex.selector.active_scroll_area.viewport())
    yield from _describe(ex, "code.source")
    subject = yield from prepare_subject(ex)
    ex.scene.click(300, 170)
    yield ex.settle()
    ex.check(
        "PythonCode ROI is selected",
        subject.id,
        ex.canvas.selection_subject.id,
        matches=ex.canvas.selection_subject == subject,
    )
    emit_timing(ex, "select", target="Canvas ROI", element_id=subject.id)

    yield from _finish_description(ex)
    yield from ex.presentation.processing_method(ex.panel, "PythonCode")
    yield ex.settle()
    settings = ex.panel.method_params_editor._programmable_widget
    if not isinstance(settings, ProgrammableOperationSettingsWidget) or settings._operation_type != "python_code":
        raise RuntimeError("The shared PythonCode settings widget was not created")
    emit_timing(ex, "select", target="CV operation", value="PythonCode")
    yield from ex.presentation.point(settings.output_ports.rows["mask"][0])
    yield from _describe(ex, "code.contract")
    yield from _fill_text(ex, settings.title_edit, title)
    yield from _fill_text(
        ex,
        settings.instruction_edit,
        "Выделить пиксели с красным каналом выше 180 и вернуть число пикселей маски.",
    )
    for kind, checked in (("image", False), ("mask", True), ("text", True)):
        control = settings.output_ports.rows[kind][0]
        if control.isChecked() != checked:
            yield from ex.presentation.click(control)
    contract = settings.get_params()["contract"]
    ex.check(
        "PythonCode declares mask and text outputs",
        ["mask", "text"],
        [port["kind"] for port in contract["outputs"]],
        matches=[port["kind"] for port in contract["outputs"]] == ["mask", "text"],
    )

    yield from _finish_description(ex)
    yield from ex.presentation.point(settings.edit_source_button)
    editor_screenshot = ex.output / "code-method-editor.png"
    def describe_visible_source():
        begin = getattr(ex, "begin_description", None)
        if callable(begin):
            begin("code.editor")
        else:
            ex.presentation.present(*_DESCRIPTION_BY_KEY["code.editor"])
    timer, editor_outcome = _editor_timer(ex, settings, editor_screenshot, on_ready=describe_visible_source)
    timer.start()
    ex.presentation.cursor.click_pulse()
    try:
        QTest.mouseClick(
            settings.edit_source_button,
            Qt.MouseButton.LeftButton,
            pos=input_point(settings.edit_source_button, ex.presentation.host),
        )
        yield ex.wait(lambda: editor_outcome["finished"] or bool(editor_outcome["error"]),
                      "Code method editor published its source",
                      editor_outcome["maximum_seconds"] + 1)
    finally:
        timer.stop()
        ex.host = ex.selector
        ex.presentation.set_host(ex.selector)
    if editor_outcome["error"]:
        raise RuntimeError(editor_outcome["error"])
    if editor_outcome["dialog"] is None:
        raise RuntimeError("Code method editor did not publish its source")
    yield ex.settle()
    published = settings.get_params()
    validate_published_source(published)
    ex.check(
        "Editor published the reviewed source hash",
        source_digest,
        published.get("source_digest"),
        matches=published.get("source_digest") == source_digest,
    )
    emit_timing(ex, "action_complete", target="PythonCode editor", action="source accepted")

    yield from ex.presentation.point(settings.save_button)
    yield from _describe(ex, "code.library")
    if not settings.trusted_code.isChecked():
        yield from ex.presentation.click(settings.trusted_code)
    yield from ex.presentation.click(settings.save_button)
    preset = next((item for item in ProgrammableOperationLibrary().list_presets() if item.title == title), None)
    if preset is None:
        raise RuntimeError("The saved PythonCode preset did not appear in the library")
    index = settings._load_preset.findData(preset.id)
    ex.check(
        "Saved PythonCode appears in the shared preset picker",
        preset.id,
        settings._load_preset.itemData(index) if index >= 0 else None,
        matches=index >= 0,
    )
    yield from ex.presentation.choose(settings._load_preset, settings._load_preset.itemData(index), index=index)
    yield ex.settle()
    reloaded = settings.get_params()
    validate_published_source(reloaded)
    ex.check(
        "Reloaded preset requires fresh local authorization",
        False,
        reloaded.get("trusted_code"),
        matches=reloaded.get("trusted_code") is False,
    )
    ex.check(
        "Reloaded preset preserves the reviewed source hash",
        source_digest,
        reloaded.get("source_digest"),
        matches=reloaded.get("source_digest") == source_digest,
    )
    emit_timing(ex, "select", target="PythonCode preset", preset_id=preset.id)

    yield from _finish_description(ex)
    yield from ex.presentation.point(settings.trusted_code)
    yield from _describe(ex, "code.run")
    yield from ex.presentation.click(settings.trusted_code)
    ex.check(
        "Reviewed local code is explicitly authorized",
        True,
        settings.get_params().get("trusted_code"),
        matches=settings.get_params().get("trusted_code") is True,
    )
    created_run_ids = yield from apply(ex, subject)
    ex.check(
        "One explicit PythonCode result is saved on the ROI",
        "one new run id",
        sorted(created_run_ids),
        matches=len(created_run_ids) == 1 and bool(run_ids(ex, subject)),
    )
    yield ex.wait(lambda: not jobs(ex).is_running, "PythonCode worker released its execution lane")

    yield from _finish_description(ex)
    yield from ex.presentation.point(ex.panel.preview)
    yield from _describe(ex, "code.result")
    captured = np.asarray(ex.panel.last_roi)
    actual_mask = np.asarray(ex.panel.last_mask)
    if captured.ndim != 3 or captured.shape[2] < 3:
        raise AssertionError(f"Unexpected captured PythonCode input shape: {captured.shape}")
    expected_mask = ((captured[:, :, 2] > 180).astype(np.uint8) * 255)
    white = np.all(captured[:, :, :3] == 255, axis=2)
    ex.check("White counterexample passes the actual channel threshold", True,
             bool(np.count_nonzero(white) and np.all(actual_mask[white] == 255)),
             matches=bool(np.count_nonzero(white) and np.all(actual_mask[white] == 255)))
    expected_text = str(int(np.count_nonzero(expected_mask)))
    ex.check(
        "PythonCode mask matches the captured input exactly",
        hashlib.sha256(expected_mask.tobytes()).hexdigest(),
        hashlib.sha256(actual_mask.tobytes()).hexdigest(),
        matches=np.array_equal(actual_mask, expected_mask),
    )
    ex.check(
        "PythonCode text reports the exact mask pixel count",
        expected_text,
        ex.panel.last_text,
        matches=ex.panel.last_text == expected_text and bool(expected_text != "0"),
    )
    metrics_digest = str((ex.panel.last_metrics or {}).get("custom_method_source_digest") or "")
    ex.check(
        "Executed result retains the published source hash",
        source_digest,
        metrics_digest,
        matches=metrics_digest == source_digest,
    )
    accepted_run_id = next(iter(created_run_ids))
    mask_digest = hashlib.sha256(np.ascontiguousarray(actual_mask).tobytes()).hexdigest()
    cv_screenshot = yield from _present_result(ex, accepted_run_id, mask_digest)
    emit_timing(ex, "action_complete", target="PythonCode result", run_id=accepted_run_id)
    result_screenshot = ex.screenshot("code-method-result")
    ex.final_evidence.update(
        method="PythonCode",
        source_path=str(source_path),
        source_sha256=source_digest,
        source_input_sha256=hashlib.sha256(np.ascontiguousarray(captured).tobytes()).hexdigest(),
        mask_sha256=mask_digest,
        nonzero_pixels=int(np.count_nonzero(actual_mask)),
        result_text=str(ex.panel.last_text or ""),
        run_ids=sorted(created_run_ids),
        editor_screenshot=str(editor_screenshot),
        cv_result_screenshot=cv_screenshot,
        result_screenshot=result_screenshot,
        saved_preset_id=preset.id,
    )


def code_method_demo(ex: LiveJourneyExecution):
    """Stable journey entry point used by the demonstration registry wrapper."""

    yield from code_method_steps(ex)


__all__ = [
    "CODE_DESCRIPTIONS",
    "code_method_demo",
    "code_method_steps",
    "prepare_subject",
]
