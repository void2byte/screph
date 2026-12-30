"""User entry, ordinary Canvas edits and real CV jobs for the first exercise."""
from __future__ import annotations

from application_test_lab.selector_readiness import selector_ready

import hashlib
import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QMessageBox

from .cv_workflow_base import LiveCVWorkflowExecution


class CVEdgesPracticeExecution(LiveCVWorkflowExecution):
    def __init__(self, context, parent=None):
        super().__init__(context, image_id="edges-practice", parent=parent)
        self._restore = []

    def _workflow(self):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
        from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
        from vision.cv_algorithms.frame_operations import canny

        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.show()
        self.panel = panel = self.selector.cv_panel_widget
        canvas = self.selector.canvas_controller
        yield self._wait(lambda: selector_ready(self.selector),
                         "Selector did not finish startup", 45)
        if canvas.elements_map:
            raise RuntimeError("The exercise scenario requires a fresh Test Lab workspace")
        capture = self.selector.screen_capture_widget.controller
        if capture.model.get_frame_count():
            self._start_fresh_project()
            yield self._wait(
                lambda: selector_ready(self.selector)
                and capture.model.get_frame_count() == 0
                and canvas.image_source is None,
                "New Project did not clear the previous Capture timeline", 45,
            )
        self.selector.settings_manager.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, False)
        panel.auto_recalculate_result_chk.setChecked(False)
        panel.auto_apply_future_chk.setChecked(False)
        panel.apply_to_full_image_chk.setChecked(False)
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        before = (panel.method_params_editor.get_params(), canvas.source_revision, tuple(canvas.elements_map))
        main = self.context.application.main_window
        docs_index = next(i for i, spec in enumerate(main._page_specs) if spec["attr"] == "documentation_tab")
        docs = main._ensure_page_widget(docs_index)
        restore_help = docs.interactive_button if docs.interactive_button.isChecked() else docs.saved_button
        self._restore.append(restore_help.click)
        help_tab_index = docs.content_tabs.currentIndex()
        self._restore.append(lambda: docs.content_tabs.setCurrentIndex(help_tab_index))
        docs.saved_button.click()
        docs.content_tabs.setCurrentWidget(docs.help_page)
        main.pages.setCurrentWidget(docs)
        docs.nav_tree.setCurrentItem(docs._tree_items[("cv_gui_manual", None)])
        main.show()
        yield self._settle()
        docs.grab().save(str(self.output / "documentation-practice.png"))
        docs.practice_button.click()
        self.session = session = panel.cv_practice
        if not session.active or before != (panel.method_params_editor.get_params(), canvas.source_revision, tuple(canvas.elements_map)):
            raise RuntimeError("Opening help mutated the document or parameters")
        card = session.card
        card.buttons["close"].click()
        self._open_from_agent()
        if not session.active or before != (panel.method_params_editor.get_params(), canvas.source_revision, tuple(canvas.elements_map)):
            raise RuntimeError("Agent entry did not preserve the same document and session")
        card.buttons["example"].click()
        yield self._wait(lambda: session.pending_example is None and canvas.image_source.image.width() == 512,
                         "Camera fixture did not open through the product action")
        yield self._settle()
        self._draw_roi((90, 65, 330, 360))
        yield self._wait(lambda: bool(canvas.elements_map), "Drawing the ROI did not create an element")
        yield self._settle()

        self._configure_processing_method(panel, "Edges")
        yield self._settle()
        for index, params in enumerate(({"threshold1": 90, "threshold2": 220, "blur": 3},
                                        {"threshold1": 20, "threshold2": 60, "blur": 3})):
            for key, value in params.items():
                panel.method_params_editor.parameter_widget(key).setValue(value)
            yield self._settle()
            if index and panel.current_result_receipt() is not None:
                raise RuntimeError("Edited parameters incorrectly retained a current result")
            panel.apply_now_btn.click()
            yield self._wait(lambda: panel.current_result_receipt() is not None,
                             "The ordinary CV run did not publish a current receipt")
            yield self._settle()
            snapshot = panel.context_ports.input.capture_selected_roi(panel)
            expected = canny(snapshot.image, panel.method_params_editor.get_params())["mask"]
            np.testing.assert_array_equal(panel.last_mask, expected)
            receipt = panel.current_result_receipt()
            self.records.append(dict(case="guided", job_id=receipt.job_id,
                                     mask_sha256=hashlib.sha256(expected.tobytes()).hexdigest(),
                                     edge_pixels=int(np.count_nonzero(expected)),
                                     screenshot=self._screenshot(f"guided-{index}")))
        if card.step != "review":
            raise RuntimeError(f"Two different real masks did not reach review: {card.step}")
        from i18n.translation_manager import get_translation_manager
        manager = get_translation_manager()
        language = manager.get_current_language()
        main = self.context.application.main_window
        index = next(i for i, spec in enumerate(main._page_specs) if spec["attr"] == "settings_tab")
        main._ensure_page_widget(index)
        theme = main.settings_tab.theme_combo
        theme_index = theme.currentIndex()
        self._restore.extend((lambda: theme.setCurrentIndex(theme_index),
                              lambda: manager.change_language(language, persist=False)))
        current_job = panel.current_result_receipt().job_id
        self.presentation_evidence = []
        for locale, theme_value in (("ru_RU", 1), ("en_US", 1), ("zh_CN", 1), ("ru_RU", 2)):
            manager.change_language(locale, persist=False)
            theme.setCurrentIndex(theme_value)
            # Theme/retranslation can outlast a fixed pause while processing
            # queued work. Wait for actual geometry, without forcing a reflow.
            yield self._wait(lambda: all(not button.isVisible()
                                        or button.width() >= button.minimumSizeHint().width()
                                        for button in card.buttons.values()),
                             "Practice actions remained compressed after retranslation", 10)
            if panel.current_result_receipt() is None or panel.current_result_receipt().job_id != current_job:
                raise RuntimeError("Language/theme switch changed the accepted calculation")
            if session.scroll.horizontalScrollBar().maximum() > 0:
                raise RuntimeError("The practice card requires horizontal scrolling")
            for button in card.buttons.values():
                if button.isVisible() and button.width() < button.minimumSizeHint().width():
                    raise RuntimeError(f"Practice action is compressed: {button.objectName()} "
                                       f"size={button.size().toTuple()} hint={button.sizeHint().toTuple()} "
                                       f"minimum={button.minimumSizeHint().toTuple()} maximum={button.maximumSize().toTuple()}")
            self.presentation_evidence.append(self._screenshot(f"card-{locale}-{theme_value}"))
        theme.setCurrentIndex(theme_index)
        manager.change_language(language, persist=False)
        card.buttons["where"].click()
        yield self._settle()
        if session.highlight.band is None or not session.highlight.band.isVisible():
            raise RuntimeError("Where-is-it did not highlight the real preview")
        card.boundary.setChecked(True)
        card.noise.setChecked(True)
        card.buttons["review"].click()
        if card.step != "complete":
            raise RuntimeError("Explicit rubric review did not finish guided practice")
        card.buttons["practice"].click()
        if not card.buttons["where"].isHidden() or not card.comparison.isHidden():
            raise RuntimeError("Teaching aids leaked into the independent attempt")
        card.buttons["example"].click()
        yield self._wait(lambda: session.pending_example is None and canvas.image_source.image.width() == 600,
                         "Coffee transfer fixture did not open")
        yield self._settle()
        if self.selector.screen_capture_widget.controller.model.get_frame_count() != 2:
            raise RuntimeError("Opening the second sample replaced the original timeline")
        count = len(canvas.elements_map)
        previous_elements = set(canvas.elements_map)
        self._draw_roi((80, 55, 380, 285))
        yield self._wait(lambda: len(canvas.elements_map) == count + 1, "Transfer ROI was not authored")
        yield self._settle()

        self._configure_processing_method(panel, "Edges")
        for key, value in {"threshold1": 45, "threshold2": 135, "blur": 3}.items():
            panel.method_params_editor.parameter_widget(key).setValue(value)
        panel.apply_now_btn.click()
        yield self._wait(lambda: panel.current_result_receipt() is not None, "Independent CV run did not finish")
        yield self._settle()
        snapshot = panel.context_ports.input.capture_selected_roi(panel)
        np.testing.assert_array_equal(panel.last_mask, canny(snapshot.image, panel.method_params_editor.get_params())["mask"])
        card.boundary.setChecked(True)
        card.noise.setChecked(True)
        card.buttons["finish"].click()
        if card.step != "attempt_done" or session.state.transferred:
            raise RuntimeError("Independent self-assessment was not recorded distinctly")
        self.records.append(dict(case="independent", attempt=session.state.last_attempt,
                                 screenshot=self._screenshot("independent")))
        transfer_element = (set(canvas.elements_map) - previous_elements).pop()
        history = self.selector.project_undo_service.stack
        for _ in range(12):
            if transfer_element not in canvas.elements_map:
                break
            if not history.canUndo():
                raise RuntimeError("Project history ended before the authored transfer ROI was undone")
            previous_index = history.index()
            self.selector.active_canvas_view.setFocus(Qt.FocusReason.OtherFocusReason)
            self.selector.findChild(QAction, "selectorUndoAction").trigger()
            yield self._settle()
            if history.index() >= previous_index:
                raise RuntimeError("The ordinary project Undo action did not move history")
        yield self._wait(lambda: not session.refresh_timer.isActive(), "Exercise did not observe Undo")
        if transfer_element in canvas.elements_map:
            raise RuntimeError("Undo did not remove the authored transfer ROI")
        if session.state.satisfied_now.get("calculate"):
            raise RuntimeError("Undo removed the ROI but the exercise still accepted its result")
        before = (panel.method_params_editor.get_params(), canvas.source_revision, tuple(canvas.elements_map))
        card.buttons["close"].click()
        if session.active or session.connections or session.highlight.timer.isActive():
            raise RuntimeError("Closing the exercise left live subscriptions or highlights")
        if before != (panel.method_params_editor.get_params(), canvas.source_revision, tuple(canvas.elements_map)):
            raise RuntimeError("Closing help reverted authored work")
        panel.method_params_editor.parameter_widget("threshold1").setValue(80)
        panel.practice_entry_btn.click()
        yield self._settle()
        if session.state.satisfied_now.get("calculate"):
            raise RuntimeError("Reopening accepted the old result after a manual edit")
        from screen_selector.cv.practice.progress import PracticeProgressStore
        from screen_selector.cv.practice.state import PracticeState, Observation
        restored = PracticeState()
        store = PracticeProgressStore()
        store.restore(restored)
        if restored.last_attempt["assessment"] != "self_report" or not restored.seen:
            raise RuntimeError("Practice history was not persisted")
        if restored.evaluate(Observation()) != "source" or any(restored.satisfied_now.values()):
            raise RuntimeError("Saved history incorrectly satisfied a fresh document")
        self.final_evidence = {"ordinary_jobs": 3, "independent_assessment": "self_report",
                               "reopen_revalidated": True, "open_close_preserved_document": True,
                               "undo_invalidated_result": True,
                               "documentation_entry": True, "agent_confirmed_entry": True,
                               "history_restored_without_document_evidence": True,
                               "presentation_screenshots": self.presentation_evidence}

    def _start_fresh_project(self):
        title = QCoreApplication.translate("ProjectLifecycleService", "Новый проект")
        answered = False
        responder = QTimer(self)
        responder.setInterval(20)

        def discard_previous_timeline():
            nonlocal answered
            for dialog in QApplication.topLevelWidgets():
                if (isinstance(dialog, QMessageBox) and dialog.isVisible()
                        and dialog.parentWidget() is self.selector
                        and dialog.windowTitle() == title):
                    buttons = [button for button in dialog.buttons()
                               if dialog.buttonRole(button) == QMessageBox.ButtonRole.DestructiveRole]
                    if len(buttons) == 1:
                        answered = True
                        responder.stop()
                        buttons[0].click()
                    return

        responder.timeout.connect(discard_previous_timeline)
        responder.start()
        try:
            self.selector.tools_panel.new_project_btn.click()
        finally:
            responder.stop()
            responder.deleteLater()
        if not answered:
            raise RuntimeError("New Project did not ask to discard the previous Capture timeline")

    def _open_from_agent(self):
        from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
        from ai_agent.contracts import ActionStatus
        from ai_agent.history import AgentHistoryStore
        settings = self.selector.settings_manager
        for key in ("ai_agent.enabled", "ai_agent.competencies.cv.enabled"):
            previous = settings.get_setting(key)
            self._restore.append(lambda key=key, value=previous: settings.set_setting(key, value))
            settings.set_setting(key, True)
        runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
            history_path=self.output / "agent-entry.jsonl", mirror_project_history=False))
        runtime.attach("cv", self.panel)
        context = AgentContextSnapshot(source="cv", competence="cv", session_id="practice-lab")
        request = ActionRequest("cv.open_practice", input_payload={"guide_id": "selector.cv.edges_intro"}, context=context)
        preview = runtime.preview_action(request)
        if preview.status != ActionStatus.PREVIEW or self.session.active:
            raise RuntimeError("Agent preview opened the exercise without a user action")
        from dataclasses import replace
        applied = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
        if applied.status != ActionStatus.APPLIED or not applied.output_payload["opened"]:
            raise RuntimeError(f"Agent could not open the exercise: {applied}")

    def _draw_roi(self, rect):
        self.selector.fit_image_action.trigger()
        intent = self.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
        self._choose(intent, "element")
        self.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect").click()
        view = self.selector.active_canvas_view
        x, y, width, height = rect
        mapper = view.coordinate_mapper()
        start = mapper.canvas_to_widget(QPointF(x, y)).toPoint()
        end = mapper.canvas_to_widget(QPointF(x + width, y + height)).toPoint()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(view, end, 100)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)

    def _cleanup(self):
        if hasattr(self, "session"):
            self.session.close()
        for restore in reversed(self._restore):
            restore()
