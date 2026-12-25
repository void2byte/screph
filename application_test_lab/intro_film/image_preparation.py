"""Native lighting and GrabCut scenes on the film's unchanged source.

The correction is demonstrated as a separate image-producing operation. It is
not silently substituted for the input of the later segmentation or Contours.
GrabCut authors a distinct small region; the large counting region is preserved.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass

import numpy as np
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QAbstractButton, QCheckBox
from shiboken6 import isValid

from application_test_lab.applied_cv_demo.evidence import verify_publication
from application_test_lab.applied_cv_demo.navigation import AppliedCVNavigation
from application_test_lab.guided_tour.mask_focus import _mask_tile, _tile_preview
from application_test_lab.lighting_demo.navigation import LightingWalkthrough, pixels_digest
from application_test_lab.narration import finish_speaking
from screen_selector.cv.methods.core.params_store import save_method_params
from screen_selector.cv.panel.constants import MODE_KEY_ROLE


LIGHTING_PARAMS = {"brightness": 10, "contrast": 1.15, "gamma": 0.85}
SEGMENTATION_PARAMS = {
    "iterations": 5, "rect_margin_pct": 5.0,
    "open_k": 0, "close_k": 0, "erode_k": 0, "dilate_k": 0,
    "contour_area_min": 0.0, "contour_area_max": 999999.0, "contour_circ_min": 0.0,
}
# Reviewed source-pixel patches in parts-01.png. The background check is inside
# GrabCut's initialization rectangle, so its answer is not forced by the seed.
# These are assertions, never mask generators.
SEGMENTATION_PATCHES = (
    ("upper_bushing_metal", (300, 215, 25, 20), .90, 1.0),
    ("workbench_beside_bushing", (395, 210, 20, 20), 0.0, .10),
)
SEGMENTATION_ROI = (195, 185, 240, 245)


@dataclass(frozen=True)
class _SegmentationRegion:
    roi: tuple


def segmentation_evidence(mask, roi, metrics):
    """Require a useful binary split and independent named photographic patches."""
    x0, y0, width, height = map(int, roi)
    if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
            or mask.shape != (height, width) or not np.isin(mask, (0, 255)).all()):
        raise AssertionError("Seg-GrabCut не вернул бинарную маску выбранной области")
    foreground = int(np.count_nonzero(mask))
    if not 0 < foreground < mask.size:
        raise AssertionError("Seg-GrabCut не отделил передний план от фона")
    if int(metrics.get("fg_pixels", -1)) != foreground:
        raise AssertionError("Метрика переднего плана отличается от пикселей маски")
    patches = {}
    for name, (x, y, w, h), minimum, maximum in SEGMENTATION_PATCHES:
        x, y = x-x0, y-y0
        if min(x, y) < 0 or x+w > width or y+h > height:
            raise AssertionError("Контрольный участок вне области: " + name)
        fraction = float(np.count_nonzero(mask[y:y+h, x:x+w]) / (w*h))
        if not minimum <= fraction <= maximum:
            raise AssertionError("Маска не подтвердила участок: " + name)
        patches[name] = {"foreground_fraction": fraction, "expected_range": [minimum, maximum]}
    return {"foreground_pixels": foreground, "background_pixels": int(mask.size-foreground),
            "foreground_fraction": foreground/mask.size, "patches": patches,
            "mask_sha256": pixels_digest(mask), "qualified_factory_inspection": False}


class PartsImagePreparation:
    """Seven yielding hooks; each complete section restores its temporary settings."""

    def __init__(self, navigation):
        self.nav, self.ex, self.panel = navigation, navigation.ex, navigation.panel
        self.lighting = None
        self.state = None
        self.segmentation = None
        self.preview_connection = None
        self.preview_packet = None
        self.region_navigation = None
        self.ex.defer(self.close)

    def _input(self):
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        if (snapshot is None or snapshot.lineage != self.nav.lineage
                or not np.array_equal(snapshot.image, self.nav.input_pixels)):
            raise AssertionError("Подготовка изменила исходное изображение или выбранную область")
        return snapshot

    def _remember(self):
        if self.state is not None:
            raise RuntimeError("Предыдущая сцена подготовки не восстановлена")
        self._input()
        self.state = {
            "mode": self.panel.mode_box.currentData(MODE_KEY_ROLE),
            "method": self.panel.single_method_box.currentData(MODE_KEY_ROLE),
            "params": deepcopy(self.panel.method_params_editor.get_params()),
            "controls": {name: getattr(self.panel, name).isChecked() for name in (
                "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk")},
            "info_visible": self.ex.selector.info_dock.isVisible(),
            "methods": {},
        }
        for name in self.state["controls"]:
            getattr(self.panel, name).setChecked(False)
        self.panel.automatic_compute.invalidate()

    def _remember_method(self, method):
        editor = self.panel.method_params_editor
        self.state["methods"][method] = (deepcopy(editor.get_params()), editor._cv_mode)

    def lighting_open(self):
        self._remember()
        yield self.ex.wait(lambda: not self.panel.context_ports.jobs.is_running,
                           "Предыдущая обработка завершилась", 35)
        owner = self.lighting = LightingWalkthrough(self.nav)
        owner.original_controls = dict(self.state["controls"])
        owner.element = self.ex.scene.canvas.elements_map[self.nav.element_id]
        result = yield from owner.open()
        self._remember_method("Lighting")
        self.preview_connection = owner.dialog.controller.ready.connect(self._preview_ready)
        return result

    def _preview_ready(self, packet):
        self.preview_packet = packet

    def _verify_lighting_preview(self):
        dialog, packet = self.lighting.dialog, self.preview_packet
        if (packet is None or packet["revision"] != dialog.controller._revision
                or packet["params"] != dialog.get_params() or not dialog._preview_valid
                or not np.array_equal(packet["image"], dialog._result_image)):
            raise AssertionError("Показан устаревший предпросмотр освещения")
        return {"preview_revision": packet["revision"], "params": dialog.get_params(),
                "output_sha256": pixels_digest(dialog._result_image)}

    def lighting_tone(self):
        stages = []
        for key, value in LIGHTING_PARAMS.items():
            yield from self.lighting._number(key, value)
            stages.append({"changed_parameter": key, **self._verify_lighting_preview()})
        self.lighting.manual = self.lighting.dialog.get_params()
        if pixels_digest(self.lighting.dialog._result_image) == self.lighting.input_digest:
            raise AssertionError("Коррекция не изменила пиксели учебного изображения")
        yield from self.ex.presentation.point(self.lighting.dialog.image_view)
        return [{"lighting_stages": stages, "source_unchanged": True}]

    def lighting_compare(self):
        # Comparison controls affect inspection only; the actual CV scope stays ROI.
        dialog, presentation = self.lighting.dialog, self.ex.presentation
        params, before = dialog.get_params(), pixels_digest(dialog._result_image)
        yield from presentation.choose(dialog.mode_box, "wipe")
        yield from presentation.point(dialog.image_view)
        yield self.ex.settle(presentation.timing.result_hold)
        if dialog.get_params() != params or pixels_digest(dialog._result_image) != before:
            raise AssertionError("Сравнение изменило параметры или пиксели обработки")
        self._input()
        return [{"comparison_modes": ["wipe"],
                 "comparison_changes_pixels": False, "cv_input_is_original": True,
                 **self._verify_lighting_preview()}]

    def lighting_apply_restore(self):
        # Finish the explanation while its comparison is still visible.
        yield from finish_speaking(self.ex)
        try:
            yield from self.lighting.prepare("lighting_apply")
            result = yield from self.lighting.apply()
            self._input()
            evidence = {"operation": "Lighting", "actual_run": result,
                        "following_operations_input": "unchanged_source_roi"}
            self.ex.final_evidence["parts_lighting"] = evidence
        finally:
            self._restore()
        yield from self.ex.presentation.panel_focus.restore()
        return [evidence]

    def segmentation_configure(self):
        self._remember()
        self.segmentation = None
        ex, p = self.ex, self.ex.presentation
        yield ex.wait(lambda: not self.panel.context_ports.jobs.is_running,
                      "Панель готова к сегментации", 35)
        yield from p.processing_method(self.panel, "Seg-GrabCut")
        self._remember_method("Seg-GrabCut")
        for key, value in SEGMENTATION_PARAMS.items():
            if self.panel.method_params_editor.get_params().get(key) != value:
                yield from self.nav.parameter(key, value)
        editor = self.panel.method_params_editor
        for mode, wanted in (("binary", True), ("grayscale", False), ("cutout", False)):
            checkbox = editor.findChild(QCheckBox, "cvParam_output_mode_"+mode)
            if checkbox is None and wanted:
                raise RuntimeError("Seg-GrabCut не предоставил бинарный выход")
            if checkbox is not None and checkbox.isChecked() != wanted:
                yield from p.click(checkbox)
        self.segmentation_params = deepcopy(editor.get_params())
        # A distinct temporary element avoids changing either the authored large
        # rectangle or the PartsNavigation fields used by the later Contours.
        region = self.region_navigation = AppliedCVNavigation.__new__(AppliedCVNavigation)
        region.ex, region.panel, region.asset = ex, self.panel, self.nav.asset
        region.contract = _SegmentationRegion(SEGMENTATION_ROI)
        from .parameter_decision import discard_transient_parameters
        with discard_transient_parameters(ex):
            region_evidence = yield from region.region()
        self._segmentation_input()
        return [{"method": "Seg-GrabCut", "params": self.segmentation_params,
                 "input_sha256": pixels_digest(region.input_pixels),
                 "temporary_region": region_evidence}]

    def _segmentation_input(self):
        region = self.region_navigation
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        if (region is None or snapshot is None or snapshot.lineage != region.lineage
                or not np.array_equal(snapshot.image, region.input_pixels)):
            raise AssertionError("Изменился исходник или малая область Seg-GrabCut")
        return snapshot

    def segmentation_run(self):
        ex, panel, jobs = self.ex, self.panel, self.panel.context_ports.jobs
        yield ex.wait(lambda: not jobs.is_running and panel.apply_now_btn.isEnabled(),
                      "Seg-GrabCut готов к запуску", 20)
        snapshot = self._segmentation_input()
        expected = {"method": "Seg-GrabCut", "params": deepcopy(self.segmentation_params),
                    "image": snapshot.image.copy(), "rect": tuple(snapshot.rect),
                    "lineage": snapshot.lineage, "token": snapshot.roi_input_token_payload(),
                    "owner": panel.execution_context.owner_id,
                    "context": panel.current_selection_context_token().stable_key}
        element = ex.scene.canvas.elements_map[self.region_navigation.element_id]
        previous_runs = {entry.cv_run_id for entry in element.image_series if entry.cv_run_id}
        packets = []
        connection = jobs.completed.connect(lambda request, result, publication: packets.append(
            (request, result, publication, panel.current_result_receipt(),
             np.array(panel.last_mask, copy=True))), Qt.ConnectionType.DirectConnection)
        try:
            yield from ex.presentation.click(panel.apply_now_btn)
            yield ex.wait(lambda: bool(packets) and not jobs.is_running,
                          "Владелец опубликовал маску Seg-GrabCut", 35)
        finally:
            QObject.disconnect(connection)
        if len(packets) != 1:
            raise AssertionError("Seg-GrabCut требует ровно одну публикацию")
        request, worker_result, publication, observed_receipt, _ = packets[0]
        raw_receipt = getattr(panel, "_accepted_apply_receipt", None)
        current_input = panel.context_ports.input.capture_selected_roi(panel)
        ex.final_evidence["parts_segmentation_publication"] = {
            "accepted": bool(publication and publication.accepted),
            "reason": getattr(publication, "reason", ""),
            "receipt": asdict(observed_receipt) if observed_receipt else None,
            "raw_receipt": asdict(raw_receipt) if raw_receipt else None,
            "selection_status": getattr(panel, "_selection_context_status", ""),
            "current_context": panel.current_selection_context_token().stable_key,
            "current_parameters": panel.method_params_editor.get_params(),
            "current_parameter_revision": panel.automatic_compute.revision,
            "current_recipe_hash": getattr(panel, "_last_execution_recipe_hash", ""),
            "current_input": current_input.roi_input_token_payload() if current_input else None,
        }
        mask = verify_publication(expected, packets[0])
        request, result, _publication, receipt, _mask = packets[0]
        checks = segmentation_evidence(mask, snapshot.rect, result.value.frame.metrics)
        self._segmentation_input()
        # Canonical publication replaces the domain object; read its current
        # owner rather than the pre-run snapshot retained above.
        current_element = ex.scene.canvas.elements_map[self.region_navigation.element_id]
        if current_element.uuid_val != element.uuid_val:
            raise AssertionError("Segmentation target identity changed during publication")
        run_ids = {entry.cv_run_id for entry in current_element.image_series if entry.cv_run_id}-previous_runs
        if len(run_ids) != 1:
            raise AssertionError("InfoPanel не содержит единственный новый запуск сегментации")
        run_id = run_ids.pop()
        from screen_selector.cv.utils.roi import numpy_mask_to_qimage
        mask_path = ex.output / "parts-grabcut-mask.png"
        if not numpy_mask_to_qimage(mask).save(str(mask_path), "PNG"):
            raise OSError("Не сохранена фактическая маска Seg-GrabCut")
        evidence = {"method": request.mode, "accepted_publication": True,
                    "receipt": asdict(receipt), "cv_run_id": run_id,
                    "parameters": expected["params"], "roi": list(snapshot.rect),
                    "source_file_sha256": self.nav.inputs[0].sha256,
                    "metrics": dict(result.value.frame.metrics), "independent_checks": checks,
                    "mask_file": str(mask_path), "input_is_original": True}
        self.segmentation = {"mask": mask, "receipt": receipt, "run_id": run_id}
        ex.final_evidence["parts_segmentation"] = evidence
        self.nav.verify_preview(mask)
        yield from ex.presentation.point(panel.preview)
        yield ex.settle(ex.presentation.timing.result_hold)
        return [evidence]

    def segmentation_result_restore(self):
        if self.segmentation is None:
            raise RuntimeError("Публикация Seg-GrabCut ещё не получена")
        ex, run = self.ex, self.segmentation
        try:
            if self.panel.current_result_receipt() != run["receipt"]:
                raise AssertionError("Маска Seg-GrabCut устарела до показа результата")
            self.nav.verify_preview(run["mask"])
            ex.selector.info_dock_tabs.show_information()
            yield ex.wait(lambda: _tile_preview(_mask_tile(ex.selector, run["run_id"])) is not None,
                          "InfoPanel показывает маску текущего Seg-GrabCut", 10)
            yield from ex.presentation.point(self.panel.preview)
            yield ex.settle(ex.presentation.timing.result_hold)
            yield from finish_speaking(ex)
            evidence = {"current_mask_digest": run["receipt"].mask_digest,
                        "info_panel_run_id": run["run_id"]}
            yield from self._return_to_parts_region()
        finally:
            self._restore()
        yield from ex.presentation.panel_focus.restore()
        return [evidence]

    def _return_to_parts_region(self):
        ex, region = self.ex, self.region_navigation
        select = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if select is not None and not select.isVisible() and advanced is not None and not advanced.isChecked():
            yield from ex.presentation.click(advanced)
        yield from ex.presentation.click(select)
        yield ex.wait(lambda: ex.scene.canvas.mode.value == "select", "Canvas вернулся к выбору областей", 5)
        subject = ex.scene.canvas.elements_map[region.element_id]
        if ex.scene.canvas.selection_subject.id != subject.id:
            raise AssertionError("Перед удалением выбрана другая область")
        from .parameter_decision import discard_transient_parameters
        with discard_transient_parameters(ex), ex.scene.confirm_delete(subject):
            yield from ex.presentation.click(ex.selector.tools_panel.delete_btn)
        yield ex.wait(lambda: subject.id not in ex.scene.canvas.elements_map,
                      "Учебная область сегментации удалена владельцем Canvas", 10)
        x, y, width, height = self.nav.contract.roi
        with discard_transient_parameters(ex):
            yield from ex.presentation.click(ex.scene.view,
                                             position=lambda: ex.scene.point(x+width/2, y+height/2))
        yield ex.wait(lambda: ex.scene.canvas.selection_subject.id == self.nav.element_id,
                      "Выбрана исходная большая область деталей", 10)
        self._input()
        self.region_navigation = None
        ex.final_evidence["parts_segmentation"]["temporary_region_removed"] = True
        ex.final_evidence["parts_segmentation"]["parts_input_restored"] = True

    def _restore(self):
        # Cleanup/recovery uses the same owner transaction, never map mutation.
        # Normal success already demonstrated Delete and re-selection by input.
        region = self.region_navigation
        if region is not None:
            from screen_selector.selector.domain.selection_subject import SelectionSubject
            canvas = self.ex.scene.canvas
            element_id = getattr(region, "element_id", "")
            if element_id and element_id in canvas.elements_map:
                canvas.clear_selection_set(reason="intro_film_segmentation_cleanup")
                canvas.set_selection_subject(SelectionSubject.element(element_id))
                canvas.element_controller.delete_selected_element()
            if self.nav.element_id in canvas.elements_map:
                canvas.set_selection_subject(SelectionSubject.element(self.nav.element_id))
            self.region_navigation = None
        if self.preview_connection is not None:
            QObject.disconnect(self.preview_connection)
            self.preview_connection = None
        if self.lighting is not None:
            self.lighting.close()
            self.lighting = None
        if self.state is None or not isValid(self.panel):
            return
        state, self.state = self.state, None
        self.panel.automatic_compute.invalidate()
        for name in state["controls"]:
            getattr(self.panel, name).setChecked(False)
        for method, (params, cv_mode) in state["methods"].items():
            save_method_params(self.panel, method, params, cv_mode=cv_mode)
        for combo, key in ((self.panel.mode_box, state["mode"]),
                           (self.panel.single_method_box, state["method"])):
            index = combo.findData(key, MODE_KEY_ROLE)
            if index >= 0:
                combo.setCurrentIndex(index)
        self.panel.method_params_editor.apply_external_params(state["params"])
        for name, value in state["controls"].items():
            getattr(self.panel, name).setChecked(value)
        self.panel.automatic_compute.invalidate()
        self.ex.selector.info_dock.setVisible(state["info_visible"])
        self.ex.set_host(self.ex.selector)

    def recover(self):
        """Call after the route's CV cancellation on a failed transient scene."""
        self._restore()
        self.ex.presentation.panel_focus.close()

    def close(self):
        self._restore()
