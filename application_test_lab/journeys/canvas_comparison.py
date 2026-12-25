"""One live route: two Canvases, a personal Canny and display-only inversion."""
from hashlib import sha256
from time import monotonic

import numpy as np
from PySide6.QtCore import QPoint, QTimer, Qt, QCoreApplication
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDialogButtonBox
from shiboken6 import isValid

from ..guided_tour.clock import ActiveClock
from ..guided_tour.fixtures import make_images
from ..guided_tour.introduction import show_introduction
from ..guided_tour.recording import TourRecording, image_digest
from ..guided_tour.visibility import clipped_rect
from ..narration import finish_speaking
from ..demo_timing import emit_timing
from .agent_demo_presentation import DemoPresentation
from .base import PrerequisiteUnavailable
from .custom_method_demo import CustomMethodDemoExecution
from .canvas_comparison_content import DESCRIPTIONS


def mask_digest(mask):
    return sha256(np.ascontiguousarray(mask).tobytes()).hexdigest()


def require_success(outcome):
    if not outcome.ok:
        raise RuntimeError(outcome.primary_issue.message)


class CanvasComparisonExecution(CustomMethodDemoExecution):
    """Reuse the Lab lifecycle; additionally drain the personal CV worker."""
    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        scene = getattr(self, "comparison", None)
        panel = scene.panel if scene is not None else None
        if panel is not None and isValid(panel) and panel.context_ports.jobs.is_running:
            self.timer.stop()
            voice = getattr(self, "demo_narration", None)
            if voice is not None:
                voice.stop()
            if not hasattr(self, "_comparison_stop_at"):
                self._comparison_stop_at = monotonic() + 8
                panel.context_ports.jobs.cancel("Canvas comparison finished")
            if monotonic() < self._comparison_stop_at:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            error = (error + "; personal CV worker did not stop").lstrip("; ")
            blocked = False
        super()._finish(error, details, blocked=blocked)

    def screenshot(self, name):
        host = getattr(self, "host", None)
        host = host if host is not None and isValid(host) else self.selector
        path = self.output / (name + ".png")
        if not host.grab().save(str(path)):
            raise RuntimeError("Could not capture the comparison surface")
        return str(path)


class ComparisonScene:
    def __init__(self, ex):
        self.ex, self.selector = ex, ex.selector
        self.workspace = ex.selector.canvas_workspace
        self.presentations = ex.selector.canvas_presentation_controller
        self.panel = self.dialog = None
        self.presentation_id = ""
        self.pane_id = ""
        self.closed = False
        self.shell_state = self.selector.saveState()
        self.initial_specs = {spec.presentation_id for spec in self.presentations.specs()}
        if self.workspace.layout_mode != "single" or len(self.workspace.panes()) != 1:
            raise PrerequisiteUnavailable("Для этого показа нужен чистый учебный Canvas с одним окном.")
        if self.presentations.assignment("primary") != "source":
            raise PrerequisiteUnavailable("Левое учебное окно должно показывать исходник.")
        ex.audit.watch("comparison_workspace", self.workspace_signature)
        ex.defer(self.close)

    def workspace_signature(self):
        return (self.workspace.layout_mode,
                tuple((p.pane_id, self.presentations.assignment(p.pane_id))
                      for p in self.workspace.panes()),
                tuple(sorted(s.presentation_id for s in self.presentations.specs())))

    def host(self, widget):
        self.ex.host = widget
        self.ex.presentation.set_host(widget)

    def source(self):
        from screen_selector.selector.domain.image_source import CanvasImageSource
        rgba = make_images()["original"]
        image = QImage(rgba.data, rgba.shape[1], rgba.shape[0], rgba.strides[0],
                       QImage.Format.Format_RGBA8888).copy()
        self.source_digest = image_digest(image)
        self.selector.canvas_controller.set_image_source(CanvasImageSource.from_qimage(image))
        self.selector.capture_dock.hide()
        self.selector.info_dock.hide()
        yield from self.ex.presentation.click(self.workspace.fit_all_button)
        yield from self.ex.presentation.point(self.workspace.pane("primary").scroll_area.viewport())

    def explain_source(self):
        # Point to the contour, hole and inner lines described by the voice.
        for x, y in ((260, 164), (280, 194), (356, 225)):
            yield from self.ex.presentation.point(
                self.ex.scene.view, position=lambda x=x, y=y: self.ex.scene.point(x, y))
            yield self.ex.settle(self.ex.presentation.timing.region_dwell)

    def split(self):
        button, menu = self.workspace.layout_button, self.workspace.layout_menu
        yield from self.ex.presentation.point(button)
        action = self.workspace.layout_actions["split_vertical"]
        if not action.isEnabled():
            raise PrerequisiteUnavailable("Расположение двух окон недоступно.")
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))
        menu.setActiveAction(action)
        try:
            yield self.ex.settle(self.ex.presentation.timing.before_click)
            yield from self.ex.presentation.key(menu, Qt.Key.Key_Return)
        finally:
            menu.hide()
        yield self.ex.wait(lambda: len(self.workspace.panes()) == 2, "Два окна появились")
        self.pane_id = next(p.pane_id for p in self.workspace.panes() if p.pane_id != "primary")
        yield from self.ex.presentation.click(self.workspace.fit_all_button)

    def open_settings(self):
        self.host(self.selector)
        yield from self.ex.presentation.click(self.workspace.pane(self.pane_id).settings_button)
        self.dialog = self.selector.canvas_duplicate_settings_controller.dialog_for(self.pane_id)
        if self.dialog is None:
            raise RuntimeError("Настройки правого окна не открылись")
        self.host(self.dialog)
        # Use the actual dialog, sized to the available screen; no substitute UI.
        available = self.selector.screen().availableGeometry()
        self.dialog.resize(min(1060, available.width() - 80), min(720, available.height() - 80))
        self.dialog.move(available.center() - self.dialog.rect().center())
        yield self.ex.settle(0.3)

    def choose(self, box, value, role=Qt.ItemDataRole.UserRole):
        index = box.findData(value, role)
        if index < 0:
            raise PrerequisiteUnavailable(f"Недоступен вариант {value}")
        # Use the shared popup gesture so the recorded choice is visible and
        # cancellation restores the cursor before the temporary popup closes.
        yield from self.ex.presentation.choose(box, value, role=role, index=index)

    def close_settings(self):
        buttons = self.dialog.findChild(QDialogButtonBox)
        yield from self.ex.presentation.click(
            buttons.button(QDialogButtonBox.StandardButton.Close),
            after_click=lambda: self.host(self.selector),
        )

    def configure(self):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE
        yield from self.open_settings()
        bar = self.dialog.tabs.tabBar()
        yield from self.ex.presentation.click(bar,
            position=lambda: bar.tabRect(self.dialog.processing_tab_index).center())
        yield from self.ex.presentation.click(self.dialog.processing_create_button)
        self.presentation_id = self.presentations.assignment(self.pane_id)
        if self.presentation_id in self.initial_specs:
            raise RuntimeError("Не создано отдельное рабочее представление")
        self.panel = self.selector.presentation_processing_stack.panel_for(self.presentation_id)
        if self.panel is None:
            raise RuntimeError("Персональная панель компьютерного зрения не появилась")
        yield from self.choose(self.panel.mode_box, "single_method", MODE_KEY_ROLE)
        yield from self.choose(self.panel.single_method_box, "Edges", MODE_KEY_ROLE)

    def calculate(self):
        for key, value in (("threshold1", 45), ("threshold2", 135), ("blur", 3)):
            widget = self.panel.method_params_editor.parameter_widget(key)
            yield from self.ex.presentation.point(widget)
            widget.setValue(value)
            yield self.ex.settle(self.ex.presentation.timing.feedback)
            emit_timing(self.ex, "select", target=key, value=value)
        yield from self.ex.presentation.click(self.panel.apply_btn)
        yield self.ex.wait(self.result_ready, "Canny опубликовал маску правого окна", 35)
        self.mask = np.asarray(self.presentations.frame(self.presentation_id).material_payload).copy()
        self.mask_sha = mask_digest(self.mask)
        emit_timing(self.ex, "action_complete", action="calculate_canny_result")
        # Keep the threshold controls visible until their explanation ends.
        yield from finish_speaking(self.ex)
        yield from self.close_settings()

    def result_ready(self):
        frame = self.presentations.frame(self.presentation_id)
        return (frame is not None and frame.status.value == "ready"
                and frame.material_kind == "mask" and bool(frame.execution_recipe_hash)
                and not self.panel.context_ports.jobs.is_running)

    def compare(self):
        yield from self.ex.presentation.click(self.workspace.fit_all_button)
        if self.mask.shape != (512, 768) or not np.any(self.mask):
            raise AssertionError("Маска пуста или имеет неверную геометрию")
        if not set(np.unique(self.mask)) <= {0, 255}:
            raise AssertionError("Получен не бинарный результат Canny")
        self.assert_source_and_material()
        capture = self.presentations.presentation_capture_for_pane(self.pane_id)
        if capture is None:
            raise AssertionError("Правая маска не доступна для просмотра")
        view = self.workspace.pane(self.pane_id).canvas_view
        if view.presentation_id != self.presentation_id or view.display_pixmap is None:
            raise AssertionError("Маска не смонтирована в правом Canvas")
        expected = QImage(self.mask.data, 768, 512, self.mask.strides[0], QImage.Format.Format_Grayscale8).copy()
        if image_digest(capture.image) != image_digest(expected):
            raise AssertionError("Правое окно показывает не вычисленную маску")
        self.result_image = capture.image.copy()
        self.material_revision = capture.material_revision
        self.recipe_hash = capture.execution_recipe_hash
        yield from self.point_pair()
        self.ex.final_evidence["comparison"] = {
            "source_sha256": self.source_digest, "mask_sha256": self.mask_sha,
            "presentation_id": self.presentation_id, "geometry": [768, 512],
            "material_revision": self.material_revision, "recipe_hash": self.recipe_hash,
            "nonzero_pixels": int(np.count_nonzero(self.mask)), "markup_created": False,
        }
        self.ex.screenshot("source-and-mask")

    def assert_source_and_material(self):
        image = self.selector.canvas_controller.image_source.image
        if image_digest(image) != self.source_digest:
            raise AssertionError("Сравнение изменило исходные пиксели")
        frame = self.presentations.frame(self.presentation_id)
        if frame is None or mask_digest(frame.material_payload) != self.mask_sha:
            raise AssertionError("Изменились данные вычисленной маски")
        canvas = self.selector.canvas_controller
        current = (tuple(canvas.elements_map), tuple(canvas.features_map), tuple(canvas.edges_map))
        if current != self.markup_before:
            raise AssertionError("Просмотр неожиданно создал разметку")

    def point_pair(self):
        # Opening personal settings can rebuild the workspace split with the
        # previous primary pane width. Frame both owned presentations equally.
        for splitter in self.workspace.splitters():
            if splitter.orientation() == Qt.Orientation.Horizontal and splitter.count() == 2:
                total = sum(splitter.sizes())
                splitter.setSizes([total // 2, total - total // 2])
        yield self.ex.settle()
        yield from self.ex.presentation.click(self.workspace.fit_all_button)
        for pane in self.workspace.panes():
            viewport = pane.scroll_area.viewport()
            yield from self.ex.presentation.point(viewport)
            yield self.ex.settle(0.5)
        panes = self.workspace.panes()
        rectangles = [clipped_rect(p.scroll_area.viewport(), self.selector) for p in panes]
        visible = len(rectangles) == 2 and all(not r.isEmpty() for r in rectangles)
        self.ex.check("Исходник и маска одновременно видимы", True, visible, matches=visible)
        self.ex.final_evidence["comparison_viewport_widths"] = [r.width() for r in rectangles]

    def invert(self):
        yield from self.open_settings()
        self.dialog.tabs.setCurrentIndex(0)
        yield from self.choose(self.dialog.display_combo, "inverted")
        yield from self.close_settings()
        self.check_display(inverted=True)
        yield from self.point_pair()
        self.ex.screenshot("display-inverted")

    def check_display(self, *, inverted):
        self.assert_source_and_material()
        capture = self.presentations.presentation_capture_for_pane(self.pane_id)
        expected = self.result_image.copy()
        if inverted:
            expected.invertPixels(QImage.InvertMode.InvertRgb)
        if capture is None or image_digest(capture.image) != image_digest(expected):
            raise AssertionError("Показ не соответствует выбранной инверсии")
        if (capture.material_revision != self.material_revision
                or capture.execution_recipe_hash != self.recipe_hash):
            raise AssertionError("Инверсия неожиданно создала новый расчёт")
        self.ex.final_evidence["display_inversion_preserved_material"] = True

    def restore(self):
        yield from self.open_settings()
        self.dialog.tabs.setCurrentIndex(0)
        yield from self.choose(self.dialog.display_combo, "result")
        yield from self.close_settings()
        self.check_display(inverted=False)
        yield from self.point_pair()

    def close_comparison(self):
        yield from self.ex.presentation.click(self.workspace.pane(self.pane_id).close_button)
        yield self.ex.wait(lambda: len(self.workspace.panes()) == 1, "Закрыто только правое окно")
        if image_digest(self.selector.canvas_controller.image_source.image) != self.source_digest:
            raise AssertionError("Закрытие окна изменило исходник")
        self.ex.final_evidence["secondary_closed_source_retained"] = True
        self.ex.screenshot("source-retained")

    def close(self):
        if self.closed:
            return
        if self.panel is not None and isValid(self.panel) and self.panel.context_ports.jobs.is_running:
            raise RuntimeError("Нельзя закрыть сравнение до остановки персонального расчёта")
        self.closed = True
        if self.dialog is not None and isValid(self.dialog):
            self.dialog.close()
        self.host(self.selector)
        if self.pane_id and self.workspace.pane(self.pane_id) is not None:
            require_success(self.workspace.close_pane(self.pane_id))
        if self.presentation_id and self.presentations.spec(self.presentation_id) is not None:
            require_success(self.presentations.remove(self.presentation_id))
        self.selector.restoreState(self.shell_state)


def canvas_comparison(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", "Сравнение изображений"))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.descriptions = {key: (QCoreApplication.translate("ApplicationTestLabCatalog", title),
                            QCoreApplication.translate("ApplicationTestLabCatalog", text))
                       for key, title, text in DESCRIPTIONS}
    ex.comparison = scene = ComparisonScene(ex)
    canvas = ex.selector.canvas_controller
    scene.markup_before = (tuple(canvas.elements_map), tuple(canvas.features_map), tuple(canvas.edges_map))
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"), comparison_scenes=[])
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)
    # The opening sentence describes this fixture, not the previous project.
    yield from scene.source()
    actions = (scene.explain_source, scene.split, scene.configure, scene.calculate,
               scene.compare, scene.invert, scene.restore, scene.close_comparison)
    for (key, _title, _text), action in zip(DESCRIPTIONS, actions, strict=True):
        from application_test_lab.demo_errors import SceneFailure
        outcome = yield from ex.present_scene(key, action)
        if isinstance(outcome, SceneFailure):
            ex.recording.end_step()
            continue
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(max(4, len(_text.split()) / 2.5) * 100 / ex.parameters["speed_percent"])
        ex.final_evidence["comparison_scenes"].append(key)
        ex.recording.end_step()
    ex.recording.close()
