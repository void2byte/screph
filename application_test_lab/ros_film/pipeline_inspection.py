"""Show real per-step CV images on the existing ROS photograph, then return."""
from __future__ import annotations

from copy import deepcopy
from contextlib import nullcontext
from hashlib import sha256
import json

import numpy as np
from PySide6.QtCore import QObject, QPoint, Qt, QCoreApplication

MEDIAN = "preprocess_median_blur"
CONTOURS = "contours_detect"


def hold_contours_until_speech_end(ex, popup, measurements):
    """Keep the computed Contours image/table until the shared audio barrier."""
    from application_test_lab.narration import finish_speaking

    def visible():
        return popup.isVisible() and measurements.isVisible() and measurements.table.isVisible()

    if not visible():
        raise AssertionError("Contours preview and measurements must be visible during narration")
    yield from finish_speaking(ex)
    if not visible():
        raise AssertionError("Contours preview closed before narration completed")


def verify_steps(payload, contours_params):
    steps = payload.get("steps", [])
    if (len(steps) != 2 or [row.get("type") for row in steps] != [MEDIAN, CONTOURS]
            or len({row.get("id") for row in steps}) != 2
            or any(not row.get("id") or row.get("enabled") is not True for row in steps)
            or steps[0].get("params") != {"kernel": 3}
            or steps[1].get("params") != contours_params):
        raise AssertionError("Expected Median(3) followed by the unchanged Contours operation")
    return [(row["id"], row["type"]) for row in steps]


def verify_publication(expected, request, result, publication):
    """Verify the owner result, never synthesise trace rows or stage images."""
    if (not result.ok or result.value is None or result.value.request is not request
            or not publication or not publication.accepted or not request.force_save
            or request.live_preview or request.is_full_image or request.method_flow_json
            or request.mode != "Pipeline" or request.ui_mode != "pipeline_linear"
            or request.owner_id != expected["owner"] or request.context_revision != expected["context"]
            or tuple(request.roi_rect) != expected["rect"]
            or request.execution_recipe().lineage != expected["lineage"]
            or not np.array_equal(request.image, expected["image"])
            or request.roi_input_token() != expected["token"]
            or json.loads(request.pipeline_json) != expected["pipeline"]
            or publication.execution_recipe_hash != request.execution_recipe_hash):
        raise AssertionError("Pipeline publication does not match the ROS source and selected recipe")
    frame = result.value.frame
    trace = frame.metrics.get("pipeline_steps", [])
    stages = verify_steps(expected["pipeline"], expected["contours_params"])
    if (str(frame.normalized_status()) not in {"ok", "CVResultStatus.OK"}
            or [(row.get("id"), row.get("type")) for row in trace] != stages
            or any(row.get("status") != "ok" or row.get("stop_pipeline")
                   or row.get("source_identity_stable") is not True for row in trace)):
        raise AssertionError("Both expected pipeline steps must have accepted successful runtime results")
    return {"job_id": result.request.job_id, "accepted_publication": True,
            "recipe_sha256": request.execution_recipe_hash, "stage_ids": [row[0] for row in stages],
            "stage_types": [row[1] for row in stages], "roi": list(request.roi_rect),
            "input_sha256": sha256(np.ascontiguousarray(request.image).tobytes()).hexdigest(),
            "contours_count": len(frame.contours) if frame.contours is not None else None,
            "input_token": request.roi_input_token(), "pipeline": expected["pipeline"]}


class RosPipelineInspection:
    """Temporary preset scope with native Apply, gallery and preview gestures."""

    def __init__(self, ex, parts_navigation, *, actions=None):
        self.ex, self.parts, self.panel = ex, parts_navigation, ex.panel
        self.actions = actions or ex.presentation
        self.presenting = actions is None
        self.workspace = self.panel.pipeline_editor
        self.editor = self.workspace.linear_editor
        self.jobs = self.panel.context_ports.jobs
        self.saved = None
        self.expanded = None
        self.restored = False
        self.connection = None
        self.payload = None
        self.preset = QCoreApplication.translate("CVPanel", "Учебный: сглаживание и поиск контуров")
        # Narration suppresses generic reading holds. These are deliberate image
        # inspection holds, so they remain visible while the voice is playing.
        self.inspection_timing = ex.presentation.timing.with_overrides(
            reason="Introduce the visible gallery with narration, then compare real thumbnails and expanded images",
            chapter_lead=0.0, region_dwell=0.6, result_hold=2.0) if self.presenting else None
        ex.defer(self.close)

    def _source(self):
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        if (snapshot is None or snapshot.lineage != self.parts.lineage
                or not np.array_equal(snapshot.image, self.parts.input_pixels)):
            raise AssertionError("Pipeline inspection changed the ROS photograph or selected ROI")
        return snapshot

    def _assert_single(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
        if (get_current_algo_mode_key(self.panel) != "Contours"
                or get_current_algo_ui_mode(self.panel) != "single_method"
                or self.panel.method_params_editor.get_params() != self.saved["params"]):
            raise AssertionError("Original single Contours controls were not restored")
        snapshot = self._source()
        if snapshot.roi_input_token_payload() != self.saved["input_token"]:
            raise AssertionError("ROS source identity changed during pipeline inspection")

    def _prepare(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
        from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
        from screen_selector.cv.pipeline.registry import merge_params_with_defaults
        ex, panel, workspace, editor = self.ex, self.panel, self.workspace, self.editor
        yield ex.wait(lambda: not self.jobs.is_running and not editor._pipeline_save_pending
                      and not workspace._method_flow_save_pending, "Редактор обработки готов к просмотру шагов", 15)
        if (get_current_algo_mode_key(panel) != "Contours" or get_current_algo_ui_mode(panel) != "single_method"
                or workspace.get_draft_relationship().has_graph_local_edits or editor._step_settings_windows
                or any(getattr(panel, key).isChecked() for key in (
                    "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk"))):
            raise AssertionError("Pipeline lesson requires idle single Contours and explicit calculation")
        source = self._source()
        self.store = panel.context_ports.settings.parameter_store
        self.saved = {"spec": deepcopy(workspace.get_spec()),
                      "cv_panel": deepcopy(self.store.get_setting("cv_panel", {}, expected_type=dict)),
                      "repository": panel.pipeline_artifact_repository,
                      "params": deepcopy(panel.method_params_editor.get_params()),
                      "method_cache": deepcopy(getattr(panel, "_method_params_by_mode", None)),
                      "preset_expanded": editor.presets_group.isExpanded(),
                      "preset_data": deepcopy(editor.preset_box.currentData()),
                      "input_token": source.roi_input_token_payload()}
        root = ex.output / "ros-pipeline-inspection"
        root.mkdir(exist_ok=False)
        mode = workspace.get_spec().cv_mode
        self.contours_params = merge_params_with_defaults(CONTOURS, self.saved["params"], cv_mode=mode)
        preset = PipelineSpec(cv_mode=mode, steps=[
            StepSpec("film-median", MEDIAN, params={"kernel": 3}),
            StepSpec("film-contours", CONTOURS, params=self.contours_params)])
        verify_steps(serialize_pipeline_spec(preset), self.contours_params)
        library = NamedPipelineRepository(root / "preset-library")
        library.save(self.preset, preset, overwrite=False)
        panel.pipeline_artifact_repository = library
        editor._reload_presets()

    def configure_run(self):
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        ex, panel, editor = self.ex, self.panel, self.editor
        yield from self._prepare()
        yield from self.actions.processing_view(panel, "pipeline_linear")
        if not editor.presets_group.isExpanded():
            yield from self.actions.click(editor.presets_group._toggle)
        yield from self.actions.choose(editor.preset_box, {"name": self.preset, "builtin": False})
        self.payload = serialize_pipeline_spec(self.workspace.get_spec())
        verify_steps(self.payload, self.contours_params)
        if self.presenting:
            yield from ex.presentation.point(editor.steps_list)
        source = self._source()
        expected = {"image": source.image.copy(), "lineage": source.lineage, "rect": tuple(source.rect),
                    "token": source.roi_input_token_payload(), "owner": panel.execution_context.owner_id,
                    "context": panel.current_selection_context_token().stable_key,
                    "pipeline": deepcopy(self.payload), "contours_params": self.contours_params}
        packets = []
        yield ex.wait(lambda: not self.jobs.is_running and panel.apply_now_btn.isEnabled(),
                      "Последовательность готова к явному запуску", 15)
        self.connection = self.jobs.completed.connect(lambda *packet: packets.append(packet),
                                                       Qt.ConnectionType.DirectConnection)
        from .action_speech import ActionSpeech
        with (ActionSpeech(ex, "04c") if self.presenting else nullcontext()) as speech:
            try:
                yield from self.actions.click(panel.apply_now_btn)
                yield ex.wait(lambda: bool(packets), "Получены настоящие результаты двух шагов", 35)
            finally:
                self._disconnect()
            if len(packets) != 1:
                raise AssertionError("Expected one owner publication for the visible Apply")
            self.run = verify_publication(expected, *packets[0])
            yield ex.wait(lambda: not self.jobs.is_running, "Вычисление последовательности завершено", 10)
            if panel._last_execution_recipe_hash != self.run["recipe_sha256"]:
                raise AssertionError("Pipeline results became stale before inspection")
            self._source()
            if speech is not None:
                yield from speech.finish()
        self.run.update(preset=self.preset, selection_route="native_preset_combo",
                        preset_prepared_before_selection=True, user_authored_during_show=False,
                        source_replaced=False, final_ros_recipe=False)
        ex.final_evidence["ros_pipeline_inspection"] = self.run
        if self.presenting:
            yield from ex.presentation.point(panel.preview)
        yield from self._expand()
        thumbnails = []
        for stage in self.payload["steps"]:
            yield from self._leave_hover_preview()
            card, item = self._stage(stage)
            if self.presenting:
                yield from ex.presentation.point(card.preview_label)
                yield ex.settle(self.inspection_timing.region_dwell)
            thumbnails.append({"stage_id": stage["id"], "title": item.title,
                               "image_size": [item.image.width(), item.image.height()],
                               "thumbnail_matches": True})
        yield from self._leave_hover_preview()
        self.run.update(gallery_open=True, thumbnails=thumbnails)
        return [self.run]

    def _leave_hover_preview(self):
        if not self.presenting:
            if self.expanded._hover_popup.isVisible():
                if self.expanded._pinned_hover_index is None:
                    yield from self.actions.move(self.expanded.close_button)
                else:
                    yield from self.actions.key(self.expanded, Qt.Key.Key_Escape)
            yield self.ex.wait(lambda: not self.expanded._hover_popup.isVisible(),
                               "Большой просмотр закрыт перед следующим шагом", 5)
            return
        # The native hover window can cover the next thumbnail. Leave through
        # the persistent sidebar before targeting another card; Escape is only
        # appropriate for a pinned preview and otherwise closes the gallery.
        yield from self.ex.presentation.point(self.expanded.close_button)
        yield self.ex.wait(lambda: not self.expanded._hover_popup.isVisible(),
                           "Просмотр по наведению закрыт перед следующим шагом", 5)

    def _expand(self):
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        ex, panel, editor = self.ex, self.panel, self.editor
        if self.payload is None or panel._last_execution_recipe_hash != self.run["recipe_sha256"]:
            raise AssertionError("Step inspection requires the accepted current pipeline run")
        self.editor_parent = editor.parentWidget()
        self.graph_before = serialize_graph_spec(self.workspace.get_graph_spec())
        yield from self.actions.click(editor.stage_gallery_btn)
        self.expanded = getattr(panel, "_pipeline_stage_gallery_window", None)
        if self.expanded is None:
            raise AssertionError("Native expand control did not create the stage gallery")
        window = self.expanded
        yield ex.wait(lambda: window.isVisible() and window._attached_editor is editor,
                      "Редактор с результатами шагов открыт отдельно", 10)
        ex.set_host(window)
        if self.presenting:
            yield ex.settle(ex.presentation.timing.feedback)
        yield ex.wait(lambda: len(window._hover_targets) == len(self.payload["steps"]),
                      "Миниатюры шагов готовы к открытию", 10)

    def _stage(self, stage):
        from application_test_lab.guided_tour.recording import image_digest
        card = self.editor._step_cards[stage["id"]]
        item = next((item for item in self.expanded._items if item.stage_id == stage["id"]), None)
        thumbnail = getattr(card, "_runtime_preview", None)
        if (item is None or item.image is None or item.image.isNull() or thumbnail is None
                or thumbnail.isNull() or not card.preview_label.isVisible()
                or image_digest(thumbnail) != image_digest(item.image)):
            raise AssertionError("Step card lacks its actual computed thumbnail")
        return card, item

    def inspect_restore(self):
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        from application_test_lab.guided_tour.recording import image_digest
        ex, panel, editor, window = self.ex, self.panel, self.editor, self.expanded
        if window is None or not window.isVisible() or window._attached_editor is not editor:
            raise AssertionError("The previous scene must leave the computed stage gallery open")
        ex.set_host(window)
        if self.presenting:
            yield ex.settle(self.inspection_timing.chapter_lead)
        rows = []
        for stage in self.payload["steps"]:
            yield from self._leave_hover_preview()
            card, item = self._stage(stage)
            yield from self.actions.click(card, position=lambda card=card: card.title_lbl.mapTo(
                card, QPoint(8, card.title_lbl.height() // 2)))
            popup = window._hover_popup
            yield ex.wait(popup.isVisible, "Открыт большой просмотр результата шага", 5)
            displayed = popup.image_view.image
            if (popup.title_label.text() != f"{item.index}. {item.title}"
                    or popup.result_inspector.selected_stage_id != stage["id"]
                    or displayed is None or displayed.isNull()
                    or image_digest(displayed) != image_digest(item.image)):
                raise AssertionError("Expanded preview belongs to another step")
            measurements = None
            if stage["type"] == CONTOURS:
                measurement_view = popup.result_inspector.contour_measurements
                material = next((value for value in item.result.materials
                                 if value.direction == "output" and value.kind == "contours"), None)
                if (material is None or not measurement_view.isVisible()
                        or not measurement_view.table.isVisible()
                        or measurement_view.measurements != material.table
                        or measurement_view.table.rowCount() != material.table["shown_count"]
                        or material.table["total_count"] != self.run["contours_count"]
                        or not measurement_view.summary.text()):
                    raise AssertionError("Actual contour measurements are not visible with their numbered preview")
                if any(measurement_view.table.item(index, 0).data(Qt.ItemDataRole.UserRole) != row["id"]
                       for index, row in enumerate(material.table["rows"])):
                    raise AssertionError("Displayed measurement IDs do not match the contour result")
                measurements = deepcopy(material.table)
                if self.presenting:
                    yield from ex.presentation.point(measurement_view.summary)
                    yield from ex.presentation.point(measurement_view.table)
            rows.append({"stage_id": stage["id"], "stage_type": stage["type"], "title": item.title,
                         "image_size": [item.image.width(), item.image.height()],
                         "image_sha256": image_digest(item.image), "thumbnail_matches": True,
                         "expanded_preview_shown": True,
                         **({"contour_measurements": measurements, "measurements_visible": True}
                            if measurements is not None else {}),
                         "inspection_hold_seconds": self.inspection_timing.result_hold if self.presenting else 0})
            if self.presenting:
                yield ex.settle(self.inspection_timing.result_hold)
            if self.presenting and stage["type"] == CONTOURS:
                yield from hold_contours_until_speech_end(ex, popup, measurement_view)
                rows[-1]["narration_completed_before_preview_close"] = True
            yield from self.actions.key(window, Qt.Key.Key_Escape)
        from .window_transition import close_recorded_window
        if self.presenting:
            yield from close_recorded_window(ex, window.close_button)
        else:
            ex.set_host(ex.selector)
            yield from self.actions.click(window.close_button)
        yield ex.wait(lambda: not window.isVisible() and editor.parentWidget() is self.editor_parent,
                      "Редактор вернулся в панель обработки", 10)
        self.expanded = None
        if (serialize_pipeline_spec(self.workspace.get_spec()) != self.payload
                or serialize_graph_spec(self.workspace.get_graph_spec()) != self.graph_before):
            raise AssertionError("Inspection changed the authored pipeline or graph")
        # A single operation is selected through the operation picker; the view
        # tabs expose only linear/graph and cannot select single_method.
        yield from self.actions.processing_method(panel, "Contours")
        self._restore()
        self._assert_single()
        self.run.update(stages=rows, editor_restored=True, single_contours_restored=True,
                        original_params_retained=True, original_source_token_retained=True)
        return [self.run]

    def _disconnect(self):
        if self.connection is not None:
            QObject.disconnect(self.connection)
            self.connection = None

    def _restore(self):
        from screen_selector.cv.panel.params import explicit_parameter_edit
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        if self.saved is None or self.restored:
            return
        if self.jobs.is_running:
            self.ex.context.session_tainted = True
            raise RuntimeError("Cannot restore the temporary pipeline while its CV job is active")
        panel, workspace, editor = self.panel, self.workspace, self.editor
        def stop_saves():
            editor._pipeline_save_timer.stop()
            workspace._method_flow_save_timer.stop()
            editor._pipeline_save_pending = workspace._method_flow_save_pending = False
        with explicit_parameter_edit(panel):
            stop_saves()
            workspace.hydrate_spec(self.saved["spec"], silent=True)
            panel.pipeline_artifact_repository = self.saved["repository"]
            panel._method_params_by_mode = deepcopy(self.saved["method_cache"] or {})
            self.store.set_setting("cv_panel", deepcopy(self.saved["cv_panel"]))
            workspace.restore_persisted_state()
            editor._reload_presets()
            editor.presets_group.setExpanded(self.saved["preset_expanded"])
            index = editor.preset_box.findData(self.saved["preset_data"])
            if index >= 0:
                blocked = editor.preset_box.blockSignals(True)
                try:
                    editor.preset_box.setCurrentIndex(index)
                finally:
                    editor.preset_box.blockSignals(blocked)
            stop_saves()
            if self.saved["method_cache"] is None:
                del panel._method_params_by_mode
            else:
                panel._method_params_by_mode = deepcopy(self.saved["method_cache"])
        if (serialize_pipeline_spec(workspace.get_spec()) != serialize_pipeline_spec(self.saved["spec"])
                or panel.pipeline_artifact_repository is not self.saved["repository"]
                or self.store.get_setting("cv_panel", {}, expected_type=dict) != self.saved["cv_panel"]):
            self.ex.context.session_tainted = True
            raise AssertionError("Temporary pipeline state was not fully restored")
        self.restored = True

    def close(self):
        self._disconnect()
        if self.expanded is not None:
            self.ex.set_host(self.ex.selector)
            self.expanded.close()
            self.expanded = None
        # JourneyExecution drains the CV owner before deferred callbacks.
        self._restore()
