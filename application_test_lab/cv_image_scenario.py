"""Bundled-photo CV workflow through the real application and saved delivery."""
from __future__ import annotations

from application_test_lab.selector_readiness import selector_ready

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json

import cv2
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox

from .cv_workflow_base import LiveCVWorkflowExecution


class CVImageWorkflowExecution(LiveCVWorkflowExecution):
    def __init__(self, context, *, image_id, parent=None):
        if image_id not in {"coffee", "camera"}:
            raise ValueError("Only the bundled workflow fixtures are allowlisted")
        super().__init__(context, image_id=image_id, parent=parent)

    def _workflow(self):
        from screen_selector.cv.demo_images import get_demo_image, load_demo_image_bgr, resolve_demo_image
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR
        from screen_selector.selector.application.qimage_array import qimage_rgba_view

        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.show()
        self.panel = self.selector.cv_panel_widget
        controller = self.selector.canvas_controller
        # Restore the project before importing the scenario's source.

        yield self._wait(
            lambda: selector_ready(self.selector),
            "Selector startup did not finish", 45,
        )
        yield self._settle()
        if controller.elements_map:
            raise RuntimeError("Run this workflow with a fresh Test Lab configuration (existing markup is preserved)")
        from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
        if not self.selector.settings_manager.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, False):
            raise RuntimeError("Could not disable voice annotation autostart in the isolated CV test profile")
        self.original_profile = self.selector.action_handler.get_save_profile()
        profile = replace(
            self.original_profile,
            open_code_tool_after_save=False,
            result_project=replace(
                self.original_profile.result_project,
                python_environment=replace(
                    self.original_profile.result_project.python_environment,
                    enabled=False, allow_network=False, sync_dependencies=False,
                ),
            ),
        )
        self.selector.action_handler.set_save_profile(profile, persist_user_settings=False)
        self.panel.auto_recalculate_result_chk.setChecked(False)
        self.panel.auto_apply_future_chk.setChecked(False)
        self.panel.apply_to_full_image_chk.setChecked(False)
        self.demo = get_demo_image(self.image_id)
        self.source_image = load_demo_image_bgr(self.image_id)
        self.progress.emit(5, f"Importing bundled {self.image_id} through the live Capture source controller")
        capture = self.selector.screen_capture_widget.controller
        # Same import command reached by Capture's source-manager dialog.
        if not capture.source_controller.open_media_sources([str(resolve_demo_image(self.image_id))]):
            raise RuntimeError("The Capture import command rejected the demo image")
        yield self._wait(
            lambda: capture.model.get_frame_count() == 1 and not capture.source_controller.is_media_update_pending,
            "Capture did not import exactly one frame",
        )
        self.selector.screen_capture_widget.go_to_frame(0)
        yield self._wait(
            lambda: controller.image_source is not None
            and (controller.image_source.image.width(), controller.image_source.image.height())
            == (self.source_image.shape[1], self.source_image.shape[0]),
            "Imported frame did not reach the canonical Canvas",
        )
        rgba = controller.image_source.image.convertToFormat(QImage.Format.Format_RGBA8888)
        np.testing.assert_array_equal(qimage_rgba_view(rgba)[:, :, :3][:, :, ::-1], self.source_image)
        if controller.image_source.context.raw_size_px != {"w": self.source_image.shape[1], "h": self.source_image.shape[0]}:
            raise RuntimeError("Imported image inherited dimensions from the previous Canvas source")
        self.selector.fit_image_action.trigger()
        yield self._settle()
        # Teaching frames surround the complete visible subject, rather than
        # cutting its silhouette: cup including handle; photographer, camera
        # and tripod up to the boundaries of the original photograph.
        self.roi = (168, 15, 247, 300) if self.image_id == "coffee" else (0, 59, 405, 453)
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        yield self._settle()

        for case, method, parameters in (
            ("canny", "Edges", {"threshold1": 45, "threshold2": 135, "blur": 3}),
            ("threshold", "AdaptiveThreshold", {"block_size": 21, "c_value": 4}),
            ("pipeline", "Pipeline", {}),
        ):
            self.progress.emit(15 + 20 * len(self.records), f"Drawing ROI and configuring {case}")
            before = set(controller.elements_map)
            intent = self.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
            self._choose(intent, "element")
            self.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect").click()
            view = self.selector.active_canvas_view
            x, y, width, height = self.roi
            mapper = view.coordinate_mapper()
            start = mapper.canvas_to_widget(QPointF(x, y)).toPoint()
            end = mapper.canvas_to_widget(QPointF(x + width, y + height)).toPoint()
            # Each method owns a distinct frame at the same object bounds.
            # Use the normal create-over gesture so the next pass does not
            # grab a resize handle of the previously processed frame.
            QTest.keyPress(view, Qt.Key.Key_C)
            try:
                QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
                QTest.mouseMove(view, end, 100)
                QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
            finally:
                QTest.keyRelease(view, Qt.Key.Key_C)
            yield self._wait(lambda: len(set(controller.elements_map) - before) == 1, "Canvas drag did not create exactly one ROI")
            # Selection commits the model before queued panel/layout updates.
            # Let that UI transition finish before issuing the next user action.
            yield self._settle(0.5)
            element_id = (set(controller.elements_map) - before).pop()
            self.element = controller.elements_map[element_id]
            bounds = self.element.geometry_v1.bounds
            actual = tuple(int(round(v)) for v in (bounds.left, bounds.top, bounds.width, bounds.height))
            if max(abs(a - b) for a, b in zip(actual, self.roi)) > 2:
                raise RuntimeError(f"Canvas ROI mismatch: requested={self.roi}, actual={actual}")
            yield self._settle(0.5)
            if method == "Pipeline":
                from screen_selector.cv.pipeline.models import PipelineSpec, new_step
                from screen_selector.cv.pipeline.registry import merge_params_with_defaults
                editor = self.panel.pipeline_linear_editor
                # The same mutation authority used by the editor's Import action.
                # Execution below still goes through the live Apply button/worker.
                editor.import_spec(PipelineSpec(
                    cv_mode=editor.get_spec().cv_mode,
                    steps=[new_step(step, merge_params_with_defaults(step, {}))
                           for step in ("preprocess_grayscale", "canny")],
                ))
                from screen_selector.cv.panel.constants import set_current_algo_ui_mode
                set_current_algo_ui_mode(self.panel, UI_MODE_PIPELINE_LINEAR)
                yield self._settle()
                if [step.type for step in editor.get_spec().steps] != ["preprocess_grayscale", "canny"]:
                    raise RuntimeError("Pipeline import did not preserve the requested steps")
                parameters = {"steps": [{"type": step.type, "params": dict(step.params)}
                                         for step in editor.get_spec().steps]}
            else:
                self._configure_processing_method(self.panel, method)
                for key, value in parameters.items():
                    widget = self.panel.method_params_editor._widgets[key]
                    primary = widget.primary_widget() if hasattr(widget, "primary_widget") else widget
                    primary.setValue(value)
                for key, value in parameters.items():
                    if self.panel.method_params_editor.get_params()[key] != value:
                        raise RuntimeError(f"Parameter editor failed to commit {key}={value}")
            yield self._settle()
            snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
            if snapshot is None:
                raise RuntimeError("The drawn ROI is not available to the processing panel")
            (self.output / f"{case}-input-context.json").write_text(json.dumps({
                "roi_token": snapshot.roi_input_token_payload(),
                "canvas_source_sha256": controller.image_source.context.source_image_sha256,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            rx, ry, rw, rh = map(int, snapshot.rect)
            np.testing.assert_array_equal(snapshot.image, self.source_image[ry:ry + rh, rx:rx + rw])
            previous_count = len(self.element.image_series)
            previous_recipe = str(getattr(self.panel, "_last_execution_recipe_hash", ""))
            self.panel.apply_now_btn.click()
            yield self._wait(
                # Publishing a result replaces the element with its updated copy.
                lambda: len(controller.elements_map[element_id].image_series) > previous_count
                and str(getattr(self.panel, "_last_execution_recipe_hash", "")) != previous_recipe,
                f"{case}: Apply did not persist a new result (metrics={self.panel.last_metrics})",
            )
            self.element = controller.elements_map[element_id]
            mask = np.asarray(self.panel.last_mask)
            if mask.shape != (rh, rw) or mask.dtype != np.uint8:
                raise RuntimeError(f"{case}: result mask has wrong geometry or dtype")
            foreground = int(np.count_nonzero(mask))
            if not 0 < foreground < mask.size:
                raise RuntimeError(f"{case}: mask is empty or uniformly filled")
            entry = self.element.image_series[-1]
            if not entry.cv_run_id:
                raise RuntimeError("Apply created an image without a durable CV run reference")
            if not cv2.imwrite(str(self.output / f"{case}-mask.png"), mask):
                raise RuntimeError(f"Could not save the {case} result mask")
            self.records.append({
                "case": case, "method": method, "parameters": parameters,
                "element_id": element_id, "roi": [rx, ry, rw, rh],
                "mask_shape": list(mask.shape), "foreground_pixels": foreground,
                "mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(),
                "run_id": entry.cv_run_id, "recipe_sha256": self.panel._last_execution_recipe_hash,
                "screenshot": self._screenshot(case),
            })

        self.panel.findChild(QAbstractButton, "CVDeliveryCode").click()
        from screen_selector.selector.application.project_save_flow_service import save_with_current_profile
        self.project_root = self.output / "project"
        name = f"{self.image_id}_cv"
        self.progress.emit(78, "Saving the source project and executable CV delivery through the normal save flow")
        ok = save_with_current_profile(
            self.selector.action_handler,
            default_project_dir=str(self.output),
            default_project_name=name,
            destination=(str(self.project_root), name, str(self.project_root / f"{name}.json")),
        )
        if not ok:
            raise RuntimeError("The normal project save flow failed: " + "\n".join(self.modal_errors))
        self.descriptor = self.project_root / f"{name}.json"
        self._screenshot("saved-project")
        from .cv_workflow_artifacts import prepare_demo_execution, prepare_verifications, verify_delivered_methods
        self.verifications = prepare_verifications(
            self.descriptor, self.source_image, self.context.python_executable,
            self.output, self.records, self.demo.provenance(),
        )
        self.demo_execution = prepare_demo_execution(self.descriptor, self.context.python_executable)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cv-test-verification")
        self.future = self.pool.submit(verify_delivered_methods, self.verifications, self.demo_execution)
        self.progress.emit(88, "Executing the saved Python modules against the original source image")
        yield self._wait(self.future.done, "CV code verification did not finish", 90)
        self.verification_reports = self.future.result()
        if len(self.verification_reports) != len(self.records):
            raise RuntimeError("The result project did not deliver every applied method")
