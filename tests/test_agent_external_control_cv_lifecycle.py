"""Reviewed CV edits retain task authority without scheduling unrelated effects."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget, QCheckBox

from ai_agent.chat import AgentWorkspaceStore, AgentWorkspaceStateStore
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.external.client import ScrephClient
from ai_agent.ui.workspace import AgentWorkspaceWindow
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.panel.automatic_compute import CVAutomaticCompute
from screen_selector.cv.panel.params import mark_params_dirty
from screen_selector.selector.application.element_commands import ElementCommandError
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload, drain


class _Panel(QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings_manager = settings
        self.mw = SimpleNamespace(settings_manager=settings)
        self._method_params_by_mode = {}
        self._params_dirty = False
        self.auto_recalculate_result_chk = QCheckBox(self)
        self.auto_recalculate_result_chk.setChecked(True)
        self.automatic_compute = CVAutomaticCompute(self)
        self.automatic_compute.timer.setInterval(60000)
        self.method_params_editor = MethodParamsEditor(self, include_auto_tune=False)
        self.method_params_editor.set_mode("Text / OCR")

    def current_selection_context_token(self):
        return SimpleNamespace(stable_key="exact-selection")

    def _mark_params_dirty(self):
        mark_params_dirty(self)


def test_reviewed_parameter_revert_cannot_schedule_automatic_cv(commands, qtbot):
    commands.settings.set_setting("cv.app_mode", "general")
    panel = _Panel(commands.settings)
    qtbot.addWidget(panel)
    commands.runtime.attach("cv", panel)
    before = panel.method_params_editor.get_params()
    request = ActionRequest(kind="cv.apply_param_patch", input_payload={"patch": {"invert": not before["invert"]}})
    preview = commands.runtime.preview_action(request)
    from dataclasses import replace
    applied = commands.runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.status == ActionStatus.APPLIED
    assert not panel.automatic_compute.timer.isActive()
    reverted = commands.runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status == ActionStatus.APPLIED
    assert panel.method_params_editor.get_params() == before
    assert not panel.automatic_compute.timer.isActive()


def test_external_ocr_parameter_receipt_continues_and_unrelated_markup_stays_stale(commands, tmp_path, qtbot):
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    commands.settings.set_setting("cv.app_mode", "general")
    panel = _Panel(commands.settings)
    qtbot.addWidget(panel)
    commands.runtime.attach("cv", panel)
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "task", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "state.json"))
    qtbot.addWidget(window)
    state = window.start_controlled_task("Configure OCR and read back parameters", execution="external",
        mode="delegated", artifact_consent=False)
    assert state["status"] == "running"
    session = window._chat_execution.external
    try:
        qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        original_request = session.request.request_id
        selected = payload(remote(qtbot, lambda: client.call("agent.use_competence", {"competence": "cv"})))
        assert selected["status"] == "applied", selected
        method = payload(remote(qtbot, lambda: client.call("cv.explain_method", {})))
        assert method["status"] == "applied", method
        prepared = payload(remote(qtbot, lambda: client.call("cv.apply_param_patch", {
            "expected_revision": method["output"]["method_parameters"]["revision"],
            "patch": {"invert": True, "psm": 11, "scale": 1}})))
        assert prepared["status"] == "preview", prepared
        qtbot.waitUntil(lambda: session.waiting and session.request.request_id != original_request, timeout=15000)
        status = payload(remote(qtbot, client.status))
        assert status["ready"] is True
        assert status["task"]["decisions"][-1]["kind"] == "cv.apply_param_patch"
        assert status["task"]["decisions"][-1]["status"] == "applied"
        assert len(window._delegated_execution.grant.receipts) == 1
        assert not panel.automatic_compute.timer.isActive()
        assert commands.history.stack.count() == 0
        values = panel.method_params_editor.get_params()
        assert values["invert"] is True and values["psm"] == 11 and values["scale"] == 1
        # An unrelated author edit still invalidates the captured project lease.
        commands.canvas.elements_cache["2"].name = "Edited outside this task"
        with pytest.raises(ElementCommandError, match="project changed"):
            window._delegated_execution.require_current()
    finally:
        window.cancel_controlled_task()
        drain(qtbot, session)
        window.close()
