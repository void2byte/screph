"""One authored standard ROI Agent conversation, then transport-only replay."""
from contextlib import nullcontext

from PySide6.QtCore import QObject, QPoint, QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
from shiboken6 import isValid

from .auto_tune_recording import USER_GOAL
from .agent_recording_session import AgentRecordingSession


class _FreshROIConsent:
    """Standard submit captures a new image immediately before consent."""
    def __init__(self, demo):
        self.demo, self.accepted, self.error = demo, [], None
        self.timer = QTimer(demo.window)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.inspect)

    def inspect(self):
        from application_test_lab.recorded_agent_demo.authoring_consent import OwnedRecordingConsent
        window, ex = self.demo.window, self.demo.ex
        for dialog in QApplication.topLevelWidgets():
            if (not isinstance(dialog, QMessageBox) or not dialog.isVisible()
                    or dialog.parentWidget() is not window
                    or dialog.windowTitle() != window.tr("Разрешить артефакты?")):
                continue
            try:
                frame = window.views.frame_attachment.frame
                window.runtime.require_current_canvas_frame(frame)
                if frame.source["element_uuid"] != self.demo.session.identity["element_uuid"]:
                    raise ValueError("Consent belongs to another ROI")
                consent = OwnedRecordingConsent(window, ex, frame)
                consent.inspect()
                self.accepted.extend(consent.clicks)
                consent.timer.deleteLater()
                if consent.error:
                    raise ValueError(consent.error)
            except Exception as error:
                self.error = error
                dialog.reject()
            self.timer.stop()
            return


class CVDelegationDemo(QObject):
    def __init__(self, ex, *, mode="replay", manifest_sha256=None, actions=None):
        super().__init__(ex)
        from screen_selector.cv.auto_tune.new_region_workflow import repeated_message
        self.ex, self.panel, self.mode = ex, ex.panel, mode
        self.actions, self.presenting = actions or ex.presentation, actions is None
        self.manifest_sha256 = manifest_sha256
        self.old_repeat = repeated_message(self.panel).enabled
        self.old_future = self.panel.auto_apply_future_chk.isChecked()
        self.window = self.session = None
        from application_test_lab.lighting_demo.navigation import _ModalGestureOwner
        if self.presenting:
            self.t = _ModalGestureOwner(ex)
        else:
            from .workflow_actions import NativeModalOwner
            self.t = NativeModalOwner(ex, self.actions)
        self.click, self.error = None, ""
        self.closed = False
        ex.defer(self.close)

    def configure(self):
        from ai_agent.conversations.store import ConversationStore
        from application_test_lab.journeys.llm_services import selected
        ex, panel = self.ex, self.panel
        main = ex.context.application.main_window
        settings = ex.selector.settings_manager
        if main.settings_manager is not settings:
            raise RuntimeError("The demo and application must share the settings owner")
        patch = {"ai_agent.enabled": True,
                 "ai_agent.context.allow_images": True,
                 "ai_agent.context.default_payload_mode": "text_with_images"}
        if self.mode == "replay":
            from .replay_skills import recorded_skill_rules
            patch["agent_skills.rules"] = recorded_skill_rules(
                ex.parameters["auto_tune_recording_directory"], self.manifest_sha256,
                settings.get_setting("agent_skills.rules", {}))
        baseline = {key: settings.get_setting(key) for key in patch}
        # ExitStack restores the preserved store first, then updates its UI.
        ex.defer(main.notify_agent_settings_committed, baseline)
        for key, value in patch.items():
            ex.preserve_setting(key, value)
        main.notify_agent_settings_committed(patch)
        yield from self.actions.processing_method(panel, "no_processing")
        yield ex.wait(lambda: not panel.context_ports.jobs.is_running,
                      "Исходная рамка готова без выбранной обработки", 35)
        controls = panel.processing_agent_controls
        yield from self.actions.click(controls.options_button)
        yield ex.wait(controls.dialog.isVisible, "Настройки обработки открыты", 10)
        ex.set_host(controls.dialog)
        # B must remain independently editable while A receives its result.
        if panel.auto_apply_future_chk.isChecked():
            yield from self.actions.click(panel.auto_apply_future_chk,
                position=lambda: QPoint(8, panel.auto_apply_future_chk.height() // 2))
        if controls.repeat.isChecked():
            yield from self.actions.click(controls.repeat)
        if self.presenting:
            yield from ex.presentation.point(controls.repeat)
        if self.presenting:
            yield ex.settle(ex.presentation.timing.feedback)
        close = controls.buttons.button(QDialogButtonBox.StandardButton.Close)
        from .window_transition import close_recorded_window
        if self.presenting:
            yield from close_recorded_window(ex, close)
        else:
            from application_test_lab.guided_tour.video_import import _ModalClick
            closing = _ModalClick(self, close, feedback=False)
            yield ex.wait(lambda: closing.done and not controls.dialog.isVisible(), "Настройки обработки закрыты", 10)
            self.check()
            ex.set_host(ex.selector)
        yield from self.actions.click(panel.processing_agent_controls.launcher)
        yield ex.wait(lambda: getattr(panel.mw, "ai_agent_cv_workspace", None) is not None,
                      "Открыт чат исходной рамки", 10)
        self.window = window = panel.mw.ai_agent_cv_workspace
        if window.store.load_messages(limit=1):
            raise ValueError("Film requires a new ROI conversation, not an existing user's history")
        window.showMaximized()
        if self.mode != "record":
            window.setWindowTitle(self.tr("Обработка изображения · записанный диалог без обращения к модели"))
        ex.set_host(window)
        yield ex.wait(window.isMaximized, "Чат обработки развёрнут", 10)
        yield from self.actions.choose(window.views.conversation_controls.backend, "custom")
        if ConversationStore(window.store).read()["backend_id"] != "custom":
            raise ValueError("The native conversation did not select Custom")
        _, profile, model = selected(ex, role="cv")
        if window._llm_selector_role() != "cv":
            raise ValueError("The ROI chat is not using its configured CV model role")
        if self.presenting:
            yield from ex.presentation.point(window.views.llm_model_selector)
        if self.presenting:
            yield from ex.presentation.point(window.views.history_panel)
        history = window.views.history_panel
        if not history.image_group.isChecked():
            yield from self.actions.click(history.image_group)
        if self.presenting:
            yield from ex.presentation.point(history.image_entries)
        yield from self.actions.click(window.views.task_edit)
        window.views.task_edit.setPlainText(USER_GOAL)
        if self.presenting:
            yield ex.settle(ex.presentation.timing.result_hold)
        return [{"goal": USER_GOAL, "backend": "custom", "profile_id": profile.id,
                 "model": model, "recording_mode": self.mode, "repeat_message": False,
                 "conversation_id": window.store.session_id}]

    def invoke(self, *, navigation_check=None):
        ex, window = self.ex, self.window
        self.session = AgentRecordingSession(window, self.panel,
            ex.parameters["auto_tune_recording_directory"], mode=self.mode,
            manifest_sha256=self.manifest_sha256,
            prefix_directory=ex.parameters.get("auto_tune_resume_prefix_directory") or None).install()
        if navigation_check is not None:
            navigation_check.install(self.session)
        consent = _FreshROIConsent(self)
        from .action_speech import ActionSpeech
        with (ActionSpeech(ex, "05d") if self.presenting else nullcontext()) as speech:
            consent.timer.start()
            try:
                from application_test_lab.guided_tour.video_import import _ModalClick
                self.click = _ModalClick(self, window.views.send_btn)
                yield ex.wait(lambda: self.click.done or bool(self.error), "Задача отправлена из чата рамки", 30)
                self.check()
            finally:
                consent.timer.stop()
                consent.timer.deleteLater()
            if consent.error:
                raise consent.error
            if navigation_check is not None:
                yield from navigation_check.navigate(apply_proposal=self.apply_proposal)
            else:
                yield from self.apply_proposal()
            yield ex.wait(self.session.cleanup_ready, "Обработка исходной рамки завершена", 240)
            self.evidence = self.session.finish()
            self.session.close()
            ex.final_evidence["cv_auto_tune_recording"] = self.evidence
            if speech is not None:
                yield from speech.finish()
        ex.set_host(window)
        window.showMaximized()
        window.views.tabs.setCurrentIndex(0)
        if self.presenting:
            yield from ex.presentation.point(window.views.transcript_view)
        if self.presenting:
            yield ex.settle(ex.presentation.timing.result_hold)
        return [self.evidence]

    def apply_proposal(self):
        import json
        ex, window = self.ex, self.window

        def processing_or_terminal():
            if self.session.background_receipts or window._delegated_execution.waiter.active:
                return True
            if not self.session.results or window.is_chat_busy():
                return False
            phase = window._task_state.phase
            if phase in {"running", "awaiting_job", "ready_to_resume"}:
                return False
            if phase == "awaiting_confirmation":
                consent = window.runtime.roi_auto_apply_consent
                return consent is None or consent.consumed
            return True

        yield ex.wait(processing_or_terminal, "Агент запускает обработку исходной рамки", 240)
        receipts = list(self.session.background_receipts.values())
        if (len(receipts) == 1 and receipts[0].accepted
                and receipts[0].request_id == self.session.job_id):
            return
        if not receipts and window._delegated_execution.waiter.active:
            return  # The ordinary ROI chat owns approval and the fresh CV job.
        result = self.session.results[-1] if self.session.results else None
        diagnostic = {"status": getattr(result, "status", window._task_state.phase),
            "diagnostics": dict(getattr(result, "diagnostics", {}) or {}),
            "warnings": list(getattr(result, "warnings", ()) or ()),
            "owner_reasons": [getattr(receipt, "reason", "") for receipt in receipts]}
        raise RuntimeError("ROI Agent ended without accepted processing: "
                           + json.dumps(diagnostic, ensure_ascii=False, default=str))

    def request_close(self):
        if self.click is not None:
            self.click.stop()
        if self.session is not None and self.session.installed:
            self.session.request_close()

    def check(self):
        if self.error:
            raise RuntimeError(self.error)
        if self.ex.cancel_requested:
            raise InterruptedError("ROI Agent recording cancelled")

    def fail(self, error):
        self.error = str(error)
        self.request_close()

    def show_reply(self):
        self.ex.set_host(self.window)
        self.window.showMaximized()
        self.window.views.tabs.setCurrentIndex(0)
        yield from self.ex.presentation.point(self.window.views.transcript_view)
        yield self.ex.settle(self.ex.presentation.timing.result_hold)
        return [self.evidence]

    def cleanup_ready(self):
        return self.closed or self.session is None or self.session.cleanup_ready()

    def close(self):
        if self.closed:
            return
        if not self.cleanup_ready():
            self.request_close()
            raise RuntimeError("ROI Agent must drain before film restoration")
        from screen_selector.cv.auto_tune import ui
        from screen_selector.cv.auto_tune.new_region_workflow import repeated_message
        if self.session is not None:
            self.session.close()
        self.ex.set_host(self.ex.selector)
        if self.window is not None and isValid(self.window):
            self.window.close()
        self.panel.auto_apply_future_chk.setChecked(self.old_future)
        repeated_message(self.panel).enabled = self.old_repeat
        ui.refresh_panel_auto_tune_ui(self.panel)
        self.closed = True
