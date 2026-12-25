"""Native Controls → Canvas gesture → owner-published typed contour result."""
from copy import deepcopy
from dataclasses import dataclass
import json

import numpy as np
from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractButton

from application_test_lab.applied_cv_demo.navigation import AppliedCVNavigation
from application_test_lab.guided_tour.panel_focus import FullSourceFraming
from application_test_lab.guided_tour.recording import image_digest
from application_test_lab.journeys.save_context import preserve_save_context
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from .inputs import load_inputs
from .capture import PartsCaptureScope


PARAMS = dict(threshold1=20, threshold2=60, blur=5, aperture_size=3,
              l2gradient=False, contour_area_min=3000.0, contour_area_max=90000.0,
              contour_circ_min=0.0)


@dataclass(frozen=True)
class RegionContract:
    roi: tuple


class PartsNavigation(AppliedCVNavigation):
    def __init__(self, ex):
        self.ex, self.panel = ex, ex.panel
        self.inputs, receipt = load_inputs(ex.parameters["input_paths_file"])
        ex.final_evidence["parts_input_receipt"] = receipt
        self.original_mode = self.panel.mode_box.currentData(MODE_KEY_ROLE)
        self.original_method = self.panel.single_method_box.currentData(MODE_KEY_ROLE)
        self.original_params = deepcopy(self.panel.method_params_editor.get_params())
        self.checks = {name: getattr(self.panel, name).isChecked() for name in (
            "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk")}
        self.original_tabs = ex.selector.capture_tabs.currentIndex()
        self.original_info_visible = ex.selector.info_dock.isVisible()
        self.original_capture_visible = ex.selector.capture_dock.isVisible()
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        self.original_advanced = (advanced, advanced.isChecked()) if advanced else None
        self.links, self.runs, self.framing = [], {}, None
        self.asset = type("PartsPhoto", (), {"image": QImage(str(self.inputs[0].path))})()
        width, height = self.inputs[0].width, self.inputs[0].height
        left, top, right, bottom = int(width*.1), int(height*.16), int(width*.925), int(height*.86)
        self.contract = RegionContract((left, top, right-left, bottom-top))
        preserve_save_context(ex)
        ex.defer(self.close)

    def prepare(self):
        ex = self.ex
        ex.selector.ensure_capture_ui(show=True)
        for name in self.checks:
            getattr(self.panel, name).setChecked(False)
        self.panel.automatic_compute.invalidate()
        yield ex.wait(lambda: not self.panel.context_ports.jobs.is_running, "Предыдущая обработка завершилась", 35)

    def source(self, *, preview_frames=True):
        ex = self.ex
        self.capture_scope = PartsCaptureScope(ex, audit_name="intro_parts_capture")
        self.capture_scope.replace_images([item.path for item in self.inputs])
        capture = ex.selector.screen_capture_widget
        tabs = ex.selector.capture_tabs
        for index in range(tabs.count()):
            page = tabs.widget(index)
            if page is capture or page.isAncestorOf(capture):
                tabs.setCurrentIndex(index)
                break
        frames = []
        for index, item in enumerate(self.inputs):
            capture.go_to_frame(index)
            expected = image_digest(QImage(str(item.path)))
            def ready():
                source = ex.scene.canvas.image_source
                return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                    and bool(source.context.source_image_sha256) and image_digest(source.image) == expected)
            yield ex.wait(ready, "Таймлайн передал кадр " + str(index + 1), 35)
            source = ex.scene.canvas.image_source
            frames.append({"index": index, "file": str(item.path), "sha256": item.sha256,
                           "source_ref": source.source_ref, "frame_ref": source.frame_ref,
                           "source_image_sha256": source.context.source_image_sha256})
            if preview_frames:
                yield from ex.presentation.point(capture.get_timeline_presentation_host(), allow_disabled=True)
                yield ex.settle(ex.presentation.timing.feedback)
        capture.go_to_frame(0)
        expected = image_digest(self.asset.image)
        yield ex.wait(lambda: image_digest(ex.scene.canvas.image_source.image) == expected,
                      "Первый кадр выбран для настройки обработки", 35)
        ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
        self.framing = FullSourceFraming(ex, (self.inputs[0].width, self.inputs[0].height))
        self.framing.fit()
        self.framing.install()
        self.capture_scope.set_framing(self.framing)
        yield ex.wait(self.framing.visible, "Кадр целиком помещается в Canvas", 10)
        ex.final_evidence["parts_capture"] = {"frames": frames, "count": capture.get_frame_count(),
                                             "import_owner": "Capture.source_controller.replace_media_sources"}
        return [ex.final_evidence["parts_capture"]]

    def region(self, *, actions=None):
        result = yield from super().region(actions=actions)
        directory = self.ex.parameters.get("cv_recording_directory", "")
        if not directory:
            return result
        from pathlib import Path
        from application_test_lab.recorded_agent_demo.contracts import load_recording
        from .agent_recordings.annotation_contract import verify_inputs
        from .agent_recordings.inputs import bounded_json
        from application_test_lab.ros_film.roi_geometry import set_exact_roi_geometry
        root = Path(directory).resolve(strict=True)
        reply = load_recording("film-parts-cv", root=root)
        verify_inputs(list(reply.inputs), root)
        row, = [item for item in reply.inputs if item["kind"] == "cv_context"]
        context, _ = bounded_json(root / row["file"], limit=64000)
        if context["source_sha256"] != self.inputs[0].sha256:
            raise ValueError("Recorded ROI belongs to a different source image")
        rect = context["roi"]
        if any(float(value) != int(value) for value in rect):
            raise ValueError("Recorded ROI requires exact source-pixel bounds")
        rect = tuple(int(value) for value in rect)
        geometry = yield from set_exact_roi_geometry(self.ex, rect, actions=actions)
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        self.contract = RegionContract(rect)
        self.input_pixels, self.lineage = snapshot.image.copy(), snapshot.lineage
        self.ex.final_evidence["recorded_roi_geometry"] = geometry
        return [*result, geometry]

    def configure(self):
        yield from self.ex.presentation.processing_method(self.panel, "Contours")
        for name, value in PARAMS.items():
            if self.panel.method_params_editor.get_params().get(name) != value:
                yield from self.parameter(name, value)
        return [{"method": "Contours", "parameters": deepcopy(self.panel.method_params_editor.get_params())}]

    def apply(self, phase, expected_count=None, *, actions=None, present=True):
        ex, panel, jobs = self.ex, self.panel, self.panel.context_ports.jobs
        actions = actions or ex.presentation
        yield ex.wait(lambda: not jobs.is_running and panel.apply_now_btn.isEnabled(), "Обработка готова к запуску", 20)
        snapshot = panel.context_ports.input.capture_selected_roi(panel)
        if snapshot is None or snapshot.lineage != self.lineage or not np.array_equal(snapshot.image, self.input_pixels):
            raise AssertionError("Источник или ROI изменился перед запуском")
        expected_params = deepcopy(panel.method_params_editor.get_params())
        packet = []
        connection = jobs.completed.connect(lambda *args: packet.append(args), Qt.ConnectionType.DirectConnection)
        try:
            yield from actions.click(panel.apply_now_btn)
            yield ex.wait(lambda: bool(packet), "Владелец опубликовал результат обработки", 35)
        finally:
            QObject.disconnect(connection)
        if len(packet) != 1:
            raise AssertionError("Вместо одной публикации получено несколько")
        request, result, publication = packet[0]
        if (not result.ok or result.value is None or result.value.request is not request
                or not publication or not publication.accepted or not request.force_save or request.live_preview
                or request.mode != "Contours" or request.ui_mode != "single_method"
                or tuple(request.roi_rect) != tuple(snapshot.rect)
                or request.execution_recipe().lineage != snapshot.lineage
                or not np.array_equal(request.image, snapshot.image)
                or json.loads(request.params_json) != expected_params
                or publication.execution_recipe_hash != request.execution_recipe_hash):
            raise AssertionError("CV publication does not match the current native request")
        frame = result.value.frame
        contours = frame.contours
        count = len(contours) if contours is not None else 0
        metrics = dict(frame.metrics)
        if count != int(metrics.get("contours_count", -1)) or (expected_count is not None and count != expected_count):
            raise AssertionError("Contours geometry and expected teaching count differ")
        yield ex.wait(lambda: not jobs.is_running, "Worker обработки завершил запуск", 10)
        from screen_selector.cv.deferred_binding import element_binding
        element = ex.scene.canvas.elements_map[self.element_id]
        binding = element_binding(element)
        if binding is None or binding["mode"] != "Contours" or binding["params"] != expected_params:
            raise AssertionError("Native CV owner did not persist the exact recipe binding")
        entries = [item for item in element.image_series if item.cv_run_id]
        if not entries:
            raise AssertionError("Native publication has no object-bound saved result")
        evidence = {"phase": phase, "job_id": result.request.job_id, "accepted_publication": True,
                    "recipe_sha256": request.execution_recipe_hash, "contours_count": count,
                    "metrics": metrics, "roi": list(snapshot.rect), "parameters": expected_params,
                    "run_id": entries[-1].cv_run_id,
                    "contours_roi_px": [np.asarray(value).reshape(-1, 2).tolist() for value in contours]}
        self.runs[phase] = evidence
        ex.final_evidence.setdefault("parts_cv_runs", []).append(evidence)
        if present:
            yield from ex.presentation.point(panel.preview)
            yield ex.settle(ex.presentation.timing.result_hold)
        return [evidence]

    def first(self):
        return (yield from self.apply("before_filter"))

    def agent_advice(self):
        from pathlib import Path
        from application_test_lab.recorded_agent_demo.contracts import load_recording
        from application_test_lab.recorded_agent_demo.presentation import show_verified_reply
        from .agent_recordings.inputs import IDS
        from .agent_recordings.annotation_contract import verify_inputs
        if "before_filter" not in self.runs:
            raise RuntimeError("Первый результат обработки ещё не получен")
        root = Path(self.ex.parameters["cv_recording_directory"]).resolve(strict=True)
        reply = load_recording(IDS["13"], root=root)
        verify_inputs(list(reply.inputs), root)
        from .localized_replies import translated_reply
        display = translated_reply(self.ex, reply)
        return (yield from show_verified_reply(self.ex, reply, narrate=False, show_origin=False,
            **({"display": display} if display is not None else {})))

    def adjust(self):
        yield from self.parameter("contour_circ_min", .8)
        return (yield from self.apply("round_parts", self.inputs[0].expected_count))

    def save(self):
        from .save import PartsProjectSave
        self._save_presenter = PartsProjectSave(self)
        return (yield from self._save_presenter.run())

    def recover_scene(self, key, error):
        """Release transient route operations before the shared error notice."""
        self.panel.automatic_compute.invalidate()
        if self.panel.context_ports.jobs.is_running:
            self.panel.context_ports.jobs.cancel("Introductory film scene failed: " + key)
        if key == "parts-save":
            presenter = getattr(self, "_save_presenter", None)
            if presenter is not None:
                presenter.close()
        # ROI gestures already release held input in their own finally block.
        # Returning from a dialog restores the shared cursor's native host.
        self.ex.set_host(self.ex.selector)

    def batch(self):
        from .batch import execute_batch
        from application_test_lab.journeys.local_tasks import worker
        from screen_selector.cv.programmable.runtime_selection import selected_cv_python
        frozen = self.ex.final_evidence["parts_saved_project"]
        python = selected_cv_python(panel=self.panel)
        result = yield from worker(self.ex, lambda: execute_batch(frozen, self.inputs,
            self.ex.output / "batch", python,
            should_stop=lambda: self.ex.cancel_requested), operation="intro-film.batch", timeout_seconds=100)
        self.ex.final_evidence["parts_batch"] = result
        return [result]
