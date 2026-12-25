"""Real lighting dialog gestures shared by the lesson and the main guide."""
from copy import deepcopy
from hashlib import sha256

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from screen_selector.cv.lighting.dialog import LightingDialog
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
from ..demo_gestures import click_widget
from ..demo_timing import emit_timing
from ..guided_tour.recording import image_digest
from ..guided_tour.video_import import _ModalClick
from .roi_result import select_roi, saved_result_evidence


def pixels_digest(image):
    return sha256(np.ascontiguousarray(image).tobytes()).hexdigest()


class _ModalGestureOwner(QObject):
    """Adapt journey waits to the existing modal-opening gesture driver."""
    def __init__(self, ex):
        super().__init__(ex)
        self.ex, self.clock = ex, ex.clock

    def _click_widget(self, widget, *, feedback=True):
        for wait in self.ex.presentation.click(widget, feedback=feedback):
            yield wait.predicate, wait.label, wait.deadline


class LightingWalkthrough(QObject):
    def __init__(self, navigation):
        super().__init__(navigation.ex)
        self.nav, self.ex = navigation, navigation.ex
        self.panel = self.ex.selector.cv_panel_widget
        self.t = _ModalGestureOwner(self.ex)
        self.dialog = self.click = None
        self.result_window = None
        self.error = ""
        self.expecting = False
        self.finished = self.closed = False
        self.original_controls = {}
        self.original_lighting = None
        self.original_mode = self.panel.mode_box.currentData(MODE_KEY_ROLE)
        self.original_method = self.panel.single_method_box.currentData(MODE_KEY_ROLE)
        self.ex.defer(self.close)

    def eventFilter(self, widget, event):
        if (self.expecting and isinstance(event, QEvent) and isValid(event)
                and event.type() == QEvent.Type.Show and isinstance(widget, LightingDialog)
                and widget.parentWidget() is self.panel.method_params_editor):
            self.expecting = False
            self.dialog = widget
            QApplication.instance().removeEventFilter(self)
            self.ex.context.dialog_guard.defer_dialog(widget, 180)
        return False

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self, error):
        self.error = str(error)
        if self.dialog is not None and isValid(self.dialog):
            self.ex.set_host(self.ex.selector)
            self.dialog.reject()

    def prepare(self, surface):
        self.check()
        if surface == "lighting_open":
            if self.nav.descriptor is None:
                yield from self.nav._show_workspace()
            self.nav._select_capture_page(self.ex.selector.cv_panel_scroll)
            for name in ("auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk"):
                widget = getattr(self.panel, name)
                self.original_controls[name] = widget.isChecked()
                if name != "apply_to_full_image_chk":
                    widget.setChecked(False)
            self.panel.automatic_compute.invalidate()
            yield self.ex.wait(lambda: not self.panel.context_ports.jobs.is_running,
                               "Предыдущая обработка завершилась", 35)
            self.element = yield from select_roi(self.nav)
            yield from self.ex.presentation.point(self.panel.single_method_box)
        else:
            if self.dialog is None or not isValid(self.dialog) or not self.dialog.isVisible():
                raise RuntimeError("Окно освещения закрыто до завершения урока")
            self.ex.set_host(self.dialog)
            yield from self._preview()
            if surface == "lighting_apply":
                if not self.dialog._view_selection:
                    yield from self.ex.presentation.click(self.dialog.selection_button)
                    yield from self._preview()
                yield from self.ex.presentation.point(self.dialog.accept_button)
            elif surface == "lighting_compare":
                yield from self.ex.presentation.point(self.dialog.histogram)

    def present(self, surface):
        handlers = {
            "lighting_open": self.open,
            "lighting_tone": self.tone,
            "lighting_compare": self.compare,
            "lighting_auto": self.auto,
            "lighting_apply": self.apply,
        }
        return (yield from handlers[surface]())

    def _preview(self, *, expected=None):
        def ready():
            self.check()
            if self.dialog._status_kind in {"failed", "invalid"}:
                raise RuntimeError(self.dialog.status_label.text())
            return (self.dialog._preview_valid and self.dialog.accept_button.isEnabled()
                    and (expected is None or all(self.dialog.get_params()[key] == value
                                                for key, value in expected.items())))
        yield self.ex.wait(ready, "Актуальный предпросмотр освещения готов", 20)
        emit_timing(self.ex, "action_complete", action="lighting_preview_ready",
                    target="lightingDialog", params=self.dialog.get_params(),
                    output_sha256=pixels_digest(self.dialog._result_image))

    def open(self):
        p = self.ex.presentation
        yield from p.processing_method(self.panel, "Lighting")
        # The workbench shows the enclosing image without changing CV ROI scope.
        if self.panel.apply_to_full_image_chk.isChecked():
            yield from p.click(self.panel.apply_to_full_image_chk)
        if self.panel.apply_to_full_image_chk.isChecked():
            raise AssertionError("Не выбрана обработка выделенной области")
        editor = self.panel.method_params_editor
        self.original_lighting = deepcopy(editor.get_params())
        self.original_cv_mode = editor._cv_mode
        port = self.panel.context_ports.input
        full = port.capture_full_material(self.panel)
        selected = port.capture_selected_roi(self.panel)
        if full is None or selected is None:
            raise AssertionError("Учебный проект не предоставил полный кадр и выделенную область")
        x, y, width, height = selected.rect
        self.selection_rect = (int(x - full.rect[0]), int(y - full.rect[1]), int(width), int(height))
        self.roi_pixels = selected.image.copy()
        self.input_pixels = full.image.copy()
        self.input_digest = pixels_digest(self.input_pixels)
        self.expecting = True
        QApplication.instance().installEventFilter(self)
        self.click = _ModalClick(self, editor.lighting_editor_button)
        yield self.ex.wait(lambda: bool(self.error) or self.dialog is not None,
                           "Редактор освещения открылся через кнопку операции", 25)
        self.check()
        self.ex.set_host(self.dialog)
        yield self.ex.wait(self.dialog.isFullScreen, "Редактор открыт на полный экран", 8)
        yield from self._preview()
        if pixels_digest(self.dialog._image) != self.input_digest:
            raise AssertionError("Редактор показал другой вход")
        if (self.dialog._selection_rect != self.selection_rect
                or self.dialog.image_view.selection_rect is None
                or self.dialog.selection_button.isChecked()
                or self.panel.apply_to_full_image_chk.isChecked()):
            raise AssertionError("Полный кадр не показывает переданную область либо изменена область CV")
        for key, (_label, _slider, spin, *_rest) in self.dialog._rows.items():
            if spin.height() < max(spin.minimumSizeHint().height(), spin.fontMetrics().height()):
                raise AssertionError(f"Поле {key} сжато: {spin.geometry()}, "
                                     f"minimum={spin.minimumSizeHint()}, "
                                     f"row={spin.parentWidget().geometry()}")
        # Clear any recipe from an earlier lesson through the visible reset.
        yield from p.click(self.dialog.reset_button)
        yield from self._preview()
        yield from p.point(self.dialog.image_view)
        return [{"action": "open", "target": "cvLightingEditor", "fullscreen": True,
                 "source_sha256": self.input_digest, "selection_rect": list(self.selection_rect),
                 "full_image_view": True, "full_image_cv": False}]

    def _number(self, key, value):
        spin = self.dialog._rows[key][2]
        p = self.ex.presentation
        yield from p.click(spin)
        yield from p.key(spin, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(spin, spin.textFromValue(value))
        # Commit through a real focus change. A delivered Tab can leave the
        # spin's pending text untouched while its previous preview stays valid.
        fields = [row[2] for row in self.dialog._rows.values()]
        following = fields[fields.index(spin) + 1:] + fields[:fields.index(spin)]
        commit_target = next((field for field in following if field.isEnabled()),
                             self.dialog.fit_button)
        yield from p.click(commit_target)
        focus = QApplication.focusWidget()
        emit_timing(self.ex, "lighting_input_commit", parameter=key, requested=value,
                    text=spin.text(), editor_value=spin.value(),
                    draft_value=self.dialog.get_params()[key],
                    focus=(focus.objectName() or type(focus).__name__) if focus is not None else None,
                    preview_valid=self.dialog._preview_valid)
        yield from self._preview(expected={key: value})
        if self.dialog.get_params()[key] != value:
            raise AssertionError(f"Редактор не принял параметр {key}")
        emit_timing(self.ex, "action_complete", action="lighting_parameter", parameter=key, value=value)

    def tone(self):
        for key, value in (("brightness", -15), ("contrast", 1.25), ("gamma", 0.85)):
            yield from self._number(key, value)
        for key in ("clahe_strength", "denoise", "sharpen", "saturation"):
            yield from self.ex.presentation.point(self.dialog._rows[key][2])
        self.manual = self.dialog.get_params()
        if pixels_digest(self.dialog._result_image) == self.input_digest:
            raise AssertionError("Ручная настройка не изменила учебное изображение")
        return [{"action": "manual_tone", "params": self.manual}]

    def compare(self):
        p, dialog = self.ex.presentation, self.dialog
        params = dialog.get_params()
        for selected in (True, False):
            yield from p.click(dialog.selection_button)
            yield from self._preview()
            yield from p.point(dialog.image_view)
            expected = self.roi_pixels if selected else self.input_pixels
            if (dialog._view_selection is not selected
                    or not np.array_equal(dialog._image, expected)
                    or dialog.get_params() != params
                    or self.panel.apply_to_full_image_chk.isChecked()):
                raise AssertionError("Переключение просмотра изменило вход CV или параметры")
        for mode in ("original", "result", "wipe"):
            yield from p.choose(dialog.mode_box, mode)
            yield from p.point(dialog.image_view)
        yield from p.click(dialog.actual_button)
        yield from p.point(dialog.image_view.viewport())
        yield from p.click(dialog.fit_button)
        yield from p.point(dialog.histogram)
        before = pixels_digest(dialog._result_image)
        yield from p.click(dialog.clipping_box)
        yield from p.point(dialog.image_view)
        yield from p.click(dialog.clipping_box)
        if pixels_digest(dialog._result_image) != before:
            raise AssertionError("Подсветка изменила пиксели результата")
        return [{"action": "compare", "modes": ["original", "result", "wipe"],
                 "display_only_overlay": True, "roi_full_toggle": True, "full_image_cv": False}]

    def auto(self):
        p, dialog = self.ex.presentation, self.dialog
        yield from p.click(dialog.midtones_button)
        yield from self._preview()
        proposed = dialog.get_params()
        if proposed == self.manual or not dialog._recommendation or not dialog._recommendation["params"]:
            raise AssertionError("Учебное изображение не получило предложение гаммы")
        yield from p.click(dialog.undo_button)
        yield from self._preview()
        if dialog.get_params() != self.manual:
            raise AssertionError("Undo не вернул ручную настройку")
        yield from p.click(dialog.redo_button)
        yield from self._preview()
        if dialog.get_params() != proposed:
            raise AssertionError("Redo не вернул предложение")
        yield from p.point(dialog.image_view)
        return [{"action": "auto_midtones", "params": proposed, "undo_redo": True}]

    def apply(self):
        p, dialog = self.ex.presentation, self.dialog
        if not dialog._view_selection or not np.array_equal(dialog._image, self.roi_pixels):
            raise AssertionError("Перед запуском не показан точный вход выбранной области")
        params = dialog.get_params()
        preview = dialog._result_image.copy()
        previous_runs = {entry.cv_run_id for entry in self.element.image_series}
        yield from click_widget(
            p, dialog.accept_button, move=p.point,
            before_release=lambda: self.ex.set_host(self.ex.selector),
        )
        yield self.ex.wait(lambda: self.click.done, "Параметры перенесены, окно закрыто", 10)
        self.check()
        if self.panel.method_params_editor.get_params() != params:
            raise AssertionError("Параметры окна отличаются от параметров операции")
        outcomes = []
        connection = self.panel.context_ports.jobs.completed.connect(
            lambda request, result, publication: outcomes.append((request, result, publication)))
        try:
            yield from p.click(self.panel.apply_now_btn)
            yield self.ex.wait(lambda: bool(outcomes) and not self.panel.context_ports.jobs.is_running,
                               "Операция освещения завершена", 35)
        finally:
            QObject.disconnect(connection)
        request, result, publication = outcomes[-1]
        if (not result.ok or result.value is None or not publication or not publication.accepted
                or request.mode != "Lighting" or request.live_preview or request.is_full_image
                or not np.array_equal(result.value.frame.image, preview)):
            raise AssertionError("Обычный запуск не подтвердил пиксели предпросмотра")
        current = self.panel.context_ports.input.capture_full_material(self.panel)
        if pixels_digest(current.image) != self.input_digest:
            raise AssertionError("Обработка изменила исходник")
        # Canonical publication/history can replace domain objects. Resolve
        # the selected owner again instead of inspecting the opening snapshot.
        current_element = self.ex.selector.canvas_controller.elements_map.get(str(self.element.id))
        if current_element is None:
            raise AssertionError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Область освещения отсутствует после запуска операции"))
        emit_timing(self.ex, "lighting_publication_check", force_save=request.force_save,
                    auto_save_on_apply=request.auto_save_on_apply, accepted=publication.accepted,
                    execution_recipe_hash=request.execution_recipe_hash,
                    current_object_is_opening_object=current_element is self.element,
                    opening_series_count=len(self.element.image_series))
        saved = saved_result_evidence(
            current_element, request, preview, previous_runs,
            self.ex.selector.info_panel_controller._resolve_image_series_path,
            observe=lambda **fields: emit_timing(self.ex, "lighting_result_check", **fields),
        )
        yield from p.point(self.panel.preview)
        pixmap = self.panel.preview.pixmap()
        if pixmap is None or pixmap.isNull() or self.panel.preview.result_display is None:
            raise AssertionError("Результат вычислен, но не показан в панели компьютерного зрения")
        emit_timing(self.ex, "action_complete", action="lighting_run_accepted",
                    target="CVPanel", output_sha256=pixels_digest(preview), cv_run_id=saved["cv_run_id"])
        yield from p.click(self.panel.preview_selection_controls.open_button)
        self.result_window = self.panel.preview._preview_popup
        if self.result_window is None or not self.result_window.isVisible():
            raise AssertionError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Принятый результат освещения не открылся в большом предпросмотре"))
        self.ex.set_host(self.result_window)
        yield self.ex.settle(p.timing.feedback)
        selected_image = self.panel.preview.processing_preview.image
        shown = self.result_window.viewer._image
        if (not self.result_window.isFullScreen() or shown is None or selected_image is None
                or image_digest(shown) != image_digest(selected_image)):
            raise AssertionError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Большой предпросмотр освещения отличается от принятого результата"))
        yield from p.point(self.result_window.viewer)
        self.finished = True
        return [{"action": "apply_and_run", "preview_equals_result": True,
                 "source_unchanged": True, "result_visible": True, "params": params,
                 "saved_result": saved, "large_result_visible": True,
                 "output_sha256": pixels_digest(preview), "full_image_cv": False,
                 "selection_rect": list(self.selection_rect)}]

    def close(self):
        if self.closed:
            return
        self.closed = True
        QApplication.instance().removeEventFilter(self)
        self.ex.set_host(self.ex.selector)
        if self.result_window is not None and isValid(self.result_window):
            self.result_window.close()
        if self.dialog is not None and isValid(self.dialog):
            self.ex.context.dialog_guard.release_dialog(self.dialog)
            self.dialog.reject()
        if self.click is not None:
            self.click.stop()
        if self.original_lighting is not None:
            editor = self.panel.method_params_editor
            if editor.get_mode() == "Lighting" and editor._cv_mode == self.original_cv_mode:
                editor.update_params(self.original_lighting)
            else:
                # Scene teardown may have already restored another operation.
                from screen_selector.cv.methods.core.params_store import save_method_params
                save_method_params(self.panel, "Lighting", self.original_lighting,
                                   cv_mode=self.original_cv_mode)
        for combo, key in ((self.panel.single_method_box, self.original_method),
                           (self.panel.mode_box, self.original_mode)):
            index = combo.findData(key, MODE_KEY_ROLE)
            if index >= 0:
                combo.setCurrentIndex(index)
        for name, checked in self.original_controls.items():
            getattr(self.panel, name).setChecked(checked)
        self.panel.automatic_compute.invalidate()
