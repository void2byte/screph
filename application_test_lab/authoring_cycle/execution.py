"""Actual Canvas/CV/save/Run and inspect workflow with a separate oracle."""
from application_test_lab.selector_readiness import selector_ready

from dataclasses import replace
from contextlib import ExitStack
import hashlib
from uuid import uuid4

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox

from ..cv_workflow_base import LiveCVWorkflowExecution
from .fixture import DESCRIPTION, SEARCH_DESCRIPTION, make_cases, write_cases


class SyntheticObjectWorkflowExecution(LiveCVWorkflowExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, image_id="synthetic-object", parent=parent)
        # Keep the canonical project's deep artifact paths below Windows limits.
        self.output = context.workspace_root / f"authoring-{uuid4().hex[:8]}"
        self.parameters = parameters
        self.timer.setInterval(parameters["step_delay_ms"])
        self.scene = None
        self.runtime_session = None
        self.cursor_fixture = None

    def _workflow(self):
        from ..canvas.scene import CanvasScene
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
        from screen_selector.selector.ui.info_panel.views.element_properties_widget import ElementPropertiesWidget

        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.showNormal()
        controller = self.selector.canvas_controller

        yield self._wait(lambda: selector_ready(self.selector)
                         and not self.selector.isMinimized(), "Selector did not finish startup", 45)
        self.scene = CanvasScene(self.selector, self.context)
        self.scene.suspend_voice_autostart()
        self.original_profile = self.selector.action_handler.get_save_profile()
        self.panel = self.selector.cv_panel_widget
        self.old_cv_options = {name: getattr(self.panel, name).isChecked() for name in (
            "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk")}
        self.panel.auto_recalculate_result_chk.setChecked(False)
        self.panel.auto_apply_future_chk.setChecked(False)
        self.panel.apply_to_full_image_chk.setChecked(False)
        self.cases = make_cases()
        write_cases(self.output / "images", self.cases)
        capture = self.selector.screen_capture_widget.controller
        if not capture.source_controller.replace_media_sources([str(self.output / "images/original.png")]):
            raise RuntimeError("Capture rejected the synthetic scene")
        yield self._wait(lambda: capture.model.get_frame_count() == 1 and not capture.source_controller.is_media_update_pending,
                         "Capture did not import the synthetic image")
        self.selector.screen_capture_widget.go_to_frame(0)
        yield self._wait(lambda: controller.image_source is not None
                         and (controller.image_source.image.width(), controller.image_source.image.height()) == (768, 512),
                         "Synthetic scene did not reach Canvas")
        self.selector.fit_image_action.trigger()
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        yield self._settle()
        view = self.scene.view
        # Use an unscaled image for reproducible pointer coordinates.
        view.set_scale_factor(min(1.0, (view.width()-32)/768, (view.height()-32)/512))
        self.progress.emit(10, "Синтетическое изображение открыто: разметка области поиска и объекта")
        # Leave an inset because the right/bottom image boundary is outside the widget.
        # The search region and object template use the same authored method.
        # Their exported run(image) contracts stay intact; no CV implementation is replaced.
        for case, roi, description in (("search", (4, 4, 760, 504), SEARCH_DESCRIPTION),
                                        ("template", self.cases[0].expected_roi, DESCRIPTION)):
            intent = self.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
            self._choose(intent, "element")
            QTest.mouseClick(self.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect"), Qt.MouseButton.LeftButton)
            # A shape click under Universal only changes its pending creation spec.
            # The template lies inside the search region, so a drag in that mode
            # edits the existing region and opens GeometryChangeDialog instead.
            self.scene.tool("create")
            if controller.mode.value != "create":
                raise AssertionError("Canvas did not activate region creation")
            before = set(controller.elements_map)
            x,y,w,h = roi
            self.scene.press(x,y)
            self.scene.move(x+w,y+h,held=True)
            self.scene.release(x+w,y+h)
            yield self._wait(lambda: len(set(controller.elements_map)-before) == 1, "Canvas did not create the region")
            yield self._settle(0.5)
            element = controller.elements_map[next(iter(set(controller.elements_map)-before))]
            properties = self.selector.findChild(ElementPropertiesWidget)
            if not properties.main_annotation_edit.isEnabled():
                raise AssertionError("The selected region has no editable description")
            properties.main_annotation_edit.setPlainText(description)
            yield self._wait(lambda: element.description_human == description, "Region description was not committed")

            yield self._settle()
            self._configure_processing_method(self.panel, "Edges")
            params = {"threshold1": self.parameters["threshold1"], "threshold2": self.parameters["threshold2"], "blur": 3}
            for key,value in params.items():
                widget = self.panel.method_params_editor._widgets[key]
                primary = widget.primary_widget() if hasattr(widget,"primary_widget") else widget
                primary.setValue(value)
            if any(self.panel.method_params_editor.get_params()[key] != value for key,value in params.items()):
                raise AssertionError("The live processing panel changed the requested Canny parameters")
            yield self._settle()
            element_id = element.id
            before_runs = {entry.cv_run_id for entry in controller.elements_map[element_id].image_series}
            self.panel.apply_now_btn.click()
            yield self._wait(lambda: any(entry.cv_run_id and entry.cv_run_id not in before_runs
                                        for entry in controller.elements_map[element_id].image_series),
                             "Canny result was not attached to the region")
            element = controller.elements_map[element_id]
            snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
            mask = np.asarray(self.panel.last_mask)
            if not np.count_nonzero(mask):
                raise AssertionError("Canny produced an empty template/search mask")
            self.records.append({"case": case, "element_id": element.id, "roi": list(map(int,snapshot.rect)),
                "run_id": element.image_series[-1].cv_run_id, "parameters": params,
                "mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(), "screenshot": self._screenshot(case)})
            self.progress.emit(25 + 20*len(self.records), f"Размечена область {case}; описание и Canny применены")

        profile = replace(self.original_profile, open_code_tool_after_save=False,
            result_project=replace(self.original_profile.result_project,
                python_environment=replace(self.original_profile.result_project.python_environment,
                    enabled=False, allow_network=False, sync_dependencies=False)))
        self.selector.action_handler.set_save_profile(profile, persist_user_settings=False)
        self.panel.findChild(QAbstractButton, "CVDeliveryCode").click()
        from screen_selector.selector.application.project_save_flow_service import save_with_current_profile
        self.project_root = self.output / "project"
        self.descriptor = self.project_root / "object_search.json"
        if not save_with_current_profile(self.selector.action_handler,
                default_project_dir=str(self.output), default_project_name="object_search",
                destination=(str(self.project_root), "object_search", str(self.descriptor))):
            raise RuntimeError("Saving the project and configured CV code failed")
        from .artifacts import prepare_agent_task, check_program_output
        self.submission = prepare_agent_task(self.descriptor, self.records, self.cases,
                                            coding_backend=self.parameters.get("coding_backend", "controller"),
                                            cursor_backend=self.parameters.get("cursor_backend", "disabled"))
        self.entry = self.submission.script
        self._screenshot("saved-project")
        if self.parameters.get("coding_backend") == "codex":
            from concurrent.futures import ThreadPoolExecutor
            from .native_agent import NativeAuthoringAgent
            self.native_agent = NativeAuthoringAgent(self)
            self.pool = ThreadPoolExecutor(max_workers=1)
            self.native_future = self.pool.submit(self.native_agent.start)
            self.progress.emit(70, "Codex создаёт программу по изображению и настроенной схеме обработки")
            yield self._wait(self.native_future.done, "Native Codex did not acknowledge the task", 90)
            from llm.core.errors import LLMError
            from ..journeys.base import PrerequisiteUnavailable
            try:
                self.native_future.result()
            except LLMError as error:
                if error.code == "coding_workspace_unavailable":
                    raise PrerequisiteUnavailable(str(error)) from error
                raise
            from ide_interaction.codex_session_ui import show_coding_session
            self.native_dialog = show_coding_session(self.selector, self.project_root)
            yield self._wait(lambda: self.native_agent.done, "Native Codex did not finish the coding turn",
                             self.context.model_budget.limits.native_request_seconds + 10)
            self.native_agent.publish()
        else:
            self.progress.emit(70, f"Ожидается код агента по изображению: {self.project_root / 'AGENT_TASK.md'}")
        yield self._wait(self.submission.ready, "Agent did not submit the image-based program (agent-submission.json)", 600)
        self.progress.emit(75, "Программа агента получена; открываем окно «Запуск и проверка»")
        from .runtime import RuntimeSearchSession
        self.runtime_session = RuntimeSearchSession(self.selector, self.context.python_executable, self.entry,
                                                    expected_digest=self.submission.digest)
        from ..runtime_cleanup import register_runtime_cleanup
        register_runtime_cleanup(self, self.runtime_session)
        self.runtime_session.open()
        yield self._wait(self.runtime_session.ready, "Run and inspect did not open", 60)
        self.runtime_session.select_target()
        yield self._settle()
        if self.parameters.get("cursor_backend", "disabled") != "disabled":
            from .cursor_fixture import CursorFixture
            self.cursor_fixture = CursorFixture(self.project_root, self.cases[1],
                                                 backend=self.parameters["cursor_backend"])
            self.cursor_fixture.open()
            yield self._settle(0.5)
        self.runtime_session.start()
        yield self._wait(self.runtime_session.terminal, "Object search did not finish in Run and inspect", 60)
        self.verification_reports = check_program_output(self.project_root, self.records, self.cases)
        self.verification_reports.append({"automation_runtime": self.runtime_session.evidence})
        if self.cursor_fixture is not None:
            self.final_evidence["cursor"] = self.cursor_fixture.verify()
        self.runtime_session.window.grab().save(str(self.output / "automation-runtime.png"))
        self.progress.emit(100, "«Запуск и проверка»: объект найден на исходном и сдвинутом кадре; пустой кадр отклонён")

    def _cleanup(self):
        # Every owner gets its restoration even if another owner's close fails.
        with ExitStack() as cleanup:
            if hasattr(self, "old_cv_options"):
                for name, checked in self.old_cv_options.items():
                    cleanup.callback(getattr(self.panel, name).setChecked, checked)
            if hasattr(self, "original_profile"):
                cleanup.callback(self.selector.action_handler.set_save_profile,
                                 self.original_profile, persist_user_settings=False)
            if self.scene is not None:
                cleanup.callback(self.scene.close)
            if self.cursor_fixture is not None:
                cleanup.callback(self.cursor_fixture.close)
            if self.runtime_session is not None:
                cleanup.callback(self.runtime_session.close)
            if getattr(self, "native_dialog", None) is not None:
                cleanup.callback(self.native_dialog.close)
            # Stop model work before restoring settings and the Canvas fixture.
            if hasattr(self, "native_agent"):
                cleanup.callback(self.native_agent.close)
