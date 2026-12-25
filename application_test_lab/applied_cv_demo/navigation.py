"""Real Capture, Canvas gestures, parameter controls and production Apply steps."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from shutil import copyfile

import numpy as np
from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QCheckBox, QComboBox, QLineEdit
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from ..guided_tour.cv_methods import ApplyWatch
from ..guided_tour.mask_focus import _mask_tile, _tile_preview
from ..guided_tour.overlay import CanvasTarget
from ..guided_tour.panel_focus import FullSourceFraming
from ..guided_tour.recording import image_digest
from .assets import load_photo
from .content import DEFINITIONS
from .evidence import digest, verify_photo, verify_publication
from .photo_contracts import photo_contract


class AppliedCVNavigation:
    def __init__(self, ex):
        self.ex, self.panel = ex, ex.panel
        self.definition = DEFINITIONS[ex.scenario_id]
        self.asset = load_photo(self.definition.asset_key)
        self.contract = photo_contract(self.asset)
        self.prepared = False
        self.links, self.runs = [], {}
        self.framing = None
        self.original_mode = self.panel.mode_box.currentData(MODE_KEY_ROLE)
        self.original_method = self.panel.single_method_box.currentData(MODE_KEY_ROLE)
        self.original_params = deepcopy(self.panel.method_params_editor.get_params())
        self.checks = {name: getattr(self.panel, name).isChecked() for name in (
            "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk")}
        self.original_tabs = ex.selector.capture_tabs.currentIndex()
        self.original_info_visible = ex.selector.info_dock.isVisible()
        self.original_capture_visible = ex.selector.capture_dock.isVisible()
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        self.original_advanced = (advanced, advanced.isChecked()) if advanced is not None else None
        from ..journeys.save_context import preserve_save_context
        preserve_save_context(ex)
        ex.defer(self.close)

    def prepare(self, surface):
        if surface not in {scene.surface for scene in self.definition.scenes}:
            raise ValueError("Неизвестная сцена прикладного CV")
        if not self.prepared:
            self.ex.selector.ensure_capture_ui(show=True)
            for name in self.checks:
                getattr(self.panel, name).setChecked(False)
            self.panel.automatic_compute.invalidate()
            yield self.ex.wait(lambda: not self.panel.context_ports.jobs.is_running,
                               "Предыдущая обработка завершилась", 35)
            self.prepared = True
        self.surface = surface
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def present(self, surface):
        if surface != self.surface:
            raise RuntimeError("Сцена не подготовлена")
        action = surface.rsplit(".", 1)[1]
        handlers = {"source": self.source, "region": self.region,
                    "configure": self.configure, "first": self.first,
                    "adjust": self.adjust, "result": self.result}
        return (yield from handlers[action]())

    def source(self):
        ex, selector = self.ex, self.ex.selector
        from .capture_scope import OwnedPhotoCaptureScope
        self.capture_scope = OwnedPhotoCaptureScope(ex)
        path = ex.output / self.asset.path.name
        copyfile(self.asset.path, path)
        capture = selector.screen_capture_widget.controller
        if not self.capture_scope.replace_photo(path):
            raise RuntimeError("Capture отклонил учебную фотографию")
        yield ex.wait(lambda: capture.model.get_frame_count() == 1
                      and not capture.source_controller.is_media_update_pending,
                      "Capture импортировал фотографию", 35)
        selector.screen_capture_widget.go_to_frame(0)
        expected = image_digest(self.asset.image)

        def ready():
            source = ex.scene.canvas.image_source
            return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                    and bool(source.context.source_image_sha256) and image_digest(source.image) == expected)

        yield ex.wait(ready, "Canvas получил фотографию с исходной идентичностью", 30)
        ex.timing = ex.presentation.timing
        ex.panel_focus = ex.presentation.panel_focus
        self.framing = FullSourceFraming(ex, (self.asset.image.width(), self.asset.image.height()))
        self.framing.fit()
        self.framing.install()
        self.capture_scope.set_framing(self.framing)
        ex.defer(self.framing.close)
        yield ex.wait(self.framing.visible, "Фотография целиком помещается в Canvas", 10)
        source = ex.scene.canvas.image_source
        evidence = {**self.asset.provenance, "source_ref": source.source_ref,
                    "frame_ref": source.frame_ref, "source_image_sha256": source.context.source_image_sha256,
                    "imported_file": str(path), "annotation_source_sha256": self.contract.sha256}
        ex.final_evidence["applied_cv_photo"] = evidence
        return [evidence]

    def point_canvas(self, x, y):
        ex = self.ex
        target = CanvasTarget(ex.scene, x, y)
        ex.overlay.avoid(target.rect().translated(target.mapTo(ex.host, QPoint())))
        duration = ex.cursor.point(lambda: target, round(ex.presentation.timing.pointer_move*1000),
                                   reduced_motion=ex.parameters["reduced_motion"])/1000
        yield ex.settle(duration)

    def region(self, *, actions=None):
        ex, canvas = self.ex, self.ex.scene.canvas
        presenting = actions is None
        actions = actions or ex.presentation
        yield from (ex.presentation.panel_focus if presenting else ex.panel_focus).restore()
        # Explicit create mode avoids editing a region under Universal.
        intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if intent is not None and not intent.isVisible() and advanced is not None and not advanced.isChecked():
            yield from actions.click(advanced)
        universal = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_universal")
        if universal is not None and universal.isChecked():
            yield from actions.click(ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select"))
            yield ex.wait(lambda: canvas.mode.value == "select", "Canvas перешёл из Universal к Select", 5)
        yield from actions.choose(intent, "element")
        # Like CanvasScene.tool('create'), activate the actual rect shape
        # after leaving Universal. There is no separate create-mode button.
        shape = ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
        if shape is None:
            raise RuntimeError("Canvas не предоставил прямоугольную форму")
        if not shape.isVisible() and advanced is not None and not advanced.isChecked():
            yield from actions.click(advanced)
        yield from actions.click(shape)
        yield ex.wait(lambda: canvas.mode.value == "create", "Canvas включил создание области", 5)
        x, y, w, h = self.contract.roi
        start, end = (x, y), (x+w, y+h)
        before = set(canvas.elements_map)
        if presenting:
            with ex.cursor.intent("drag", action_seconds=ex.presentation.timing.drag):
                yield from self.point_canvas(*start)
        held, released = list(start), False
        ex.scene.press(*start)
        try:
            def move(progress):
                held[:] = [a+(b-a)*progress for a, b in zip(start, end, strict=True)]
                ex.scene.move(*held, held=True)
            if presenting:
                ex.cursor.trace(lambda _p: CanvasTarget(ex.scene, *held),
                                round(ex.presentation.timing.drag*1000), on_progress=move,
                                reduced_motion=ex.parameters["reduced_motion"])
                yield ex.wait(lambda: not ex.cursor.tracing, "Рамка области нарисована", ex.presentation.timing.drag+5)
                if ex.cursor.trace_error:
                    raise RuntimeError(ex.cursor.trace_error)
            else:
                move(1.)
            ex.scene.release(*end)
            released = True
        finally:
            if presenting:
                ex.cursor.stop()
            if not released:
                ex.scene.key(Qt.Key.Key_Escape)
                ex.scene.release(*held)
        yield ex.wait(lambda: len(set(canvas.elements_map)-before) == 1, "Canvas создал одну область", 10)
        self.element_id = next(iter(set(canvas.elements_map)-before))
        yield ex.wait(lambda: self.panel.context_ports.input.capture_selected_roi(self.panel) is not None,
                      "Панель получила выбранную область", 10)
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        requested_roi = self.contract.roi
        actual_roi = tuple(map(int, snapshot.rect))
        # A fitted source is larger than the viewport. Real mouse coordinates
        # round to the source pixel grid; keep annotations in source pixels.
        tolerance = max(2, int(np.ceil(2/ex.scene.view.scale_factor)))
        if any(abs(a-b) > tolerance for a,b in zip(actual_roi, requested_roi, strict=True)):
            raise AssertionError("Реальный жест создал область с другими координатами")
        self.contract = replace(self.contract, roi=actual_roi)
        x,y,w,h = actual_roi
        rgb = self.asset.image.convertToFormat(QImage.Format.Format_RGB888)
        pixels = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
        pixels = pixels[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3)
        expected = np.ascontiguousarray(pixels[y:y+h, x:x+w, ::-1])
        if not np.array_equal(snapshot.image, expected):
            raise AssertionError("CV input содержит другой фрагмент фотографии")
        self.input_pixels, self.lineage = expected, snapshot.lineage
        ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
        return [{"element_id": self.element_id, "roi": list(snapshot.rect),
                 "requested_roi": list(requested_roi), "gesture_rounding_tolerance_px": tolerance,
                 "input_sha256": digest(expected), "gesture": "continuous_mouse_drag"}]

    def parameter(self, name, value, *, actions=None):
        widget = self.panel.method_params_editor.parameter_widget(name)
        if widget is None:
            raise RuntimeError("Отсутствует параметр операции: " + name)
        presentation = actions or self.ex.presentation
        if isinstance(widget, QComboBox):
            yield from presentation.choose(widget, value)
        elif isinstance(widget, QCheckBox):
            if widget.isChecked() != value:
                yield from presentation.click(widget)
        elif isinstance(widget, (QAbstractSpinBox, QLineEdit)):
            yield from presentation.click(widget)
            yield from presentation.key(widget, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
            from PySide6.QtTest import QTest
            # Send typing through the spinbox so it owns interpretation; use
            # its locale (e.g. a decimal comma) and commit by leaving the field.
            text = str(value) if isinstance(widget, QLineEdit) else widget.textFromValue(value)
            QTest.keyClicks(widget, text)
            yield from presentation.key(widget, Qt.Key.Key_Tab)
        else:
            raise RuntimeError("Не поддержан настоящий контрол параметра: " + name)
        yield self.ex.wait(lambda: self.panel.method_params_editor.get_params().get(name) == value,
                           "Принят параметр " + name, 5)

    def configure(self):
        p = self.ex.presentation
        yield from p.processing_method(self.panel, self.definition.method_id)
        # All values shown here are authored task parameters, never injected masks.
        for name, value in self.contract.initial_params.items():
            yield from self.parameter(name, value)
        # Choose the real mask output, including when this method was last
        # used with a cutout-only output selection by another route.
        editor = self.panel.method_params_editor
        binary = editor.findChild(QCheckBox, "cvParam_output_mode_binary")
        if binary is None:
            raise RuntimeError("Операция не предоставила выбор маски")
        if not binary.isChecked():
            yield from p.click(binary)
        for mode in ("grayscale", "cutout"):
            checkbox = editor.findChild(QCheckBox, "cvParam_output_mode_"+mode)
            if checkbox is not None and checkbox.isChecked():
                yield from p.click(checkbox)
        self.params = deepcopy(self.panel.method_params_editor.get_params())
        return [{"method": self.definition.method_id, "parameters": self.params}]

    def apply(self, key):
        ex, panel = self.ex, self.panel
        jobs = panel.context_ports.jobs
        yield ex.wait(lambda: not jobs.is_running, "CV owner готов к запуску", 10)
        snapshot = panel.context_ports.input.capture_selected_roi(panel)
        if snapshot is None or snapshot.lineage != self.lineage or not np.array_equal(snapshot.image, self.input_pixels):
            raise AssertionError("Источник или область изменились перед запуском")
        expected = dict(method=self.definition.method_id, params=deepcopy(panel.method_params_editor.get_params()),
                        image=self.input_pixels.copy(), rect=tuple(snapshot.rect), lineage=snapshot.lineage,
                        token=snapshot.roi_input_token_payload(), owner=panel.execution_context.owner_id,
                        context=panel.current_selection_context_token().stable_key)
        watch = ApplyWatch(jobs)
        def completed(request, result, publication):
            try:
                watch.completed((request, result, publication, panel.current_result_receipt(),
                                 np.array(panel.last_mask, copy=True)))
            except Exception as error:
                watch.error = str(error)
        self.links.append(jobs.completed.connect(completed, Qt.ConnectionType.DirectConnection))
        self.links.append(panel.apply_now_btn.clicked.connect(watch.clicked, Qt.ConnectionType.DirectConnection))
        try:
            yield from ex.presentation.click(panel.apply_now_btn)
            yield ex.wait(lambda: watch.packet is not None or bool(watch.error), "Опубликован актуальный результат CV", 30)
            watch.require()
            mask = verify_publication(expected, watch.packet)
        finally:
            self.detach()
        yield ex.wait(lambda: not jobs.is_running, "CV owner завершил запуск", 5)
        receipt = watch.packet[3]
        if panel.current_result_receipt() != receipt or any(run["receipt"].job_id == receipt.job_id for run in self.runs.values()):
            raise AssertionError("Результат устарел или повторно использован предыдущий запуск")
        metrics = dict(watch.packet[1].value.frame.metrics)
        checks = verify_photo(mask, self.contract, final=key == "adjusted",
                              previous=self.runs.get("initial", {}).get("mask"), metrics=metrics)
        element = ex.scene.canvas.elements_map[self.element_id]
        entries = [entry for entry in element.image_series if entry.cv_run_id]
        if not entries:
            raise AssertionError("Область не содержит сохранённого результата")
        self.runs[key] = dict(mask=mask, receipt=receipt, run_id=entries[-1].cv_run_id, checks=checks)
        from screen_selector.cv.utils.roi import numpy_mask_to_qimage
        path = ex.output / (key + "-mask.png")
        if not numpy_mask_to_qimage(mask).save(str(path), "PNG"):
            raise OSError("Не сохранена настоящая маска результата")
        evidence = {"phase": key, "accepted_publication": True, "receipt": asdict(receipt),
                    "cv_run_id": entries[-1].cv_run_id, "method": self.definition.method_id,
                    "parameters": expected["params"], "metrics": metrics, "independent_checks": checks,
                    "mask_file": str(path), "source_file_sha256": self.asset.provenance["sha256"]}
        ex.final_evidence.setdefault("applied_cv_runs", []).append(evidence)
        (ex.output / "applied-cv-evidence.json").write_text(json.dumps(ex.final_evidence["applied_cv_runs"],
                            ensure_ascii=False, indent=2), encoding="utf-8")
        yield from ex.presentation.point(panel.preview)
        self.verify_preview(mask)
        yield ex.settle(ex.presentation.timing.result_hold)
        return [evidence]

    def verify_preview(self, mask):
        preview = self.panel.preview
        pixmap = preview.pixmap()
        selection = getattr(preview, "processing_preview", None)
        image = getattr(selection, "image", None)
        if pixmap is None or pixmap.isNull() or image is None or image.isNull():
            raise AssertionError("Панель не показывает актуальную маску")
        grayscale = image.convertToFormat(QImage.Format.Format_Grayscale8)
        pixels = np.frombuffer(grayscale.constBits(), dtype=np.uint8).reshape(
            grayscale.height(), grayscale.bytesPerLine())[:, :grayscale.width()]
        if not np.array_equal(pixels, mask):
            raise AssertionError("Показанные пиксели превью отличаются от принятой маски")

    def first(self):
        return (yield from self.apply("initial"))

    def adjust(self):
        yield from self.parameter(self.contract.changed_parameter, self.contract.changed_value)
        return (yield from self.apply("adjusted"))

    def result(self):
        ex = self.ex
        run = self.runs["adjusted"]
        if self.panel.current_result_receipt() != run["receipt"]:
            raise AssertionError("Показ результата относится к устаревшему запуску")
        self.verify_preview(run["mask"])
        yield from ex.presentation.point(self.panel.preview)
        yield ex.settle(ex.presentation.timing.result_hold)
        ex.selector.info_dock_tabs.show_information()
        yield ex.wait(lambda: _tile_preview(_mask_tile(ex.selector, run["run_id"])) is not None,
                      "InfoPanel показывает маску текущего запуска", 10)
        yield from ex.presentation.point(_tile_preview(_mask_tile(ex.selector, run["run_id"])))
        yield ex.settle(ex.presentation.timing.result_hold)
        return [{"current_mask_digest": run["receipt"].mask_digest, "info_panel_run_id": run["run_id"]}]

    def detach(self):
        for connection in self.links:
            QObject.disconnect(connection)
        self.links.clear()

    def close(self):
        self.detach()
        if self.framing is not None:
            self.framing.close()
        if isValid(self.panel):
            for name, value in self.checks.items():
                getattr(self.panel, name).setChecked(False)
            for combo, value in ((self.panel.mode_box, self.original_mode),
                                 (self.panel.single_method_box, self.original_method)):
                index = combo.findData(value, MODE_KEY_ROLE)
                if index >= 0:
                    combo.setCurrentIndex(index)
            self.panel.method_params_editor.apply_external_params(self.original_params)
            for name, value in self.checks.items():
                getattr(self.panel, name).setChecked(value)
            self.ex.selector.capture_tabs.setCurrentIndex(self.original_tabs)
            self.ex.selector.info_dock.setVisible(self.original_info_visible)
            self.ex.selector.capture_dock.setVisible(self.original_capture_visible)
            if self.original_advanced is not None and isValid(self.original_advanced[0]):
                self.original_advanced[0].setChecked(self.original_advanced[1])
