"""A persisted settings failure must stop the real delegated apply loop."""

from dataclasses import replace
import json
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.task_grant import DelegatedTaskGrant
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.ui.delegated_execution import DelegatedTaskExecution
from settings_core import SettingSpec, SettingsRegistry
from settings_core.stores import get_nested, set_nested
from settings_modules.agent_settings import value_revision
from settings_modules.settings_projections import settings_projection_registry


class Manager:
    def __init__(self, path):
        self.path = path
        self.settings = {"ui": {"scale": 100, "next": 0}}
        self.writes = []
        self._save_lock = threading.RLock()
        self._settings_registry = SettingsRegistry()
        self._settings_registry.register_many([
            SettingSpec("ui.scale", value_type=int, default=100),
            SettingSpec("ui.next", value_type=int, default=0),
        ])

    def get_setting(self, key, default=None, expected_type=None):
        return get_nested(self.settings, key, default)

    def set_setting(self, key, value):
        set_nested(self.settings, key, value)
        self.path.write_text(json.dumps(self.settings), encoding="utf-8")
        self.writes.append(key)
        return True


@pytest.mark.parametrize("outcome", [
    "host_exception", "host_failed", "projection_exception", "projection_failed",
    "owner_notified", "next_request", "restart_required", "not_verified",
])
def test_persisted_notification_failure_revokes_delegated_continuation(qtbot, tmp_path, outcome):
    manager = Manager(tmp_path / "settings.json")

    def notify(_patch):
        if outcome == "host_exception":
            raise RuntimeError("notification failed")
        return {"applied": "failed" if outcome == "host_failed" else (
            "owner_notified" if outcome.startswith("projection_") else outcome
        )}

    def sync(_patch):
        if outcome == "projection_exception":
            raise RuntimeError("projection failed")
        return {"applied": "failed" if outcome == "projection_failed" else "owner_notified"}

    class Port:
        def __init__(self):
            self.manager = manager

        def is_active(self):
            return True

        def prepare(self, _patch):
            pass

        def sync(self, patch):
            return sync(patch)

    owner = Port()
    settings_projection_registry.register(owner)
    adapter = SettingsDependenciesAgentAdapter(
        settings_manager=manager,
        host_main_window=SimpleNamespace(notify_agent_settings_committed=notify),
    )
    context = AgentContextSnapshot("settings", competence="settings_dependencies")
    kind = "settings.set_non_secret_value"
    # The apply loop re-reads the published action scope before every action,
    # so the registry, the access policy and the request are the real ones.
    registry = build_default_action_registry()
    spec = registry.get(kind)
    requests, records = {}, []
    for action_id, key, value in (("first", "ui.scale", 125), ("dependent", "ui.next", 1)):
        request = ActionRequest(kind, {"key": key, "value": value,
            "expected_revision": value_revision(manager.get_setting(key))},
            context=context, request_id=action_id)
        preview = adapter.preview(request, spec)
        assert preview.status is ActionStatus.PREVIEW
        requests[action_id] = replace(request, confirmed=True, preview_token=preview.preview_token)
        records.append({"action_kind": kind, "metadata": {"action_request": {
            "request_id": action_id, "kind": kind, "input_payload": dict(request.input_payload)}}})

    window = QWidget()
    qtbot.addWidget(window)
    window.context = context
    window.runtime = SimpleNamespace(
        action_router=SimpleNamespace(adapters={"settings_dependencies": adapter}, registry=registry),
        settings_access=AIAgentSettingsAccess(manager))
    window._task_state = SimpleNamespace(task_id="task", phase="awaiting_confirmation",
        pending_action_ids=set(requests),
        request=AgentChatRequest("task", "session", "Change settings", metadata={"task_mode": "delegated"}))
    window.views = SimpleNamespace(status_label=QLabel(window))
    window.is_chat_busy = lambda: False
    window._persist_task_state = lambda: None
    results = []

    def approve(record, *, delegated):
        assert delegated
        action_id = record["metadata"]["action_request"]["request_id"]
        result = adapter.apply(requests[action_id], spec)
        results.append(result)
        window._task_state.pending_action_ids.remove(action_id)
        return result

    window._approve_action_record = approve
    execution = DelegatedTaskExecution(window)
    # Only full access continues without a confirmation of each action.
    execution.grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({kind}),
                                         permission_mode="full_access")
    execution.queue(records)
    try:
        execution.apply_pending()
        first = results[0]
        assert first.output_payload["persisted"] is True
        assert first.output_payload["after"] == 125
        assert first.output_payload["current"] == {"current": 125}
        assert json.loads(manager.path.read_text(encoding="utf-8"))["ui"]["scale"] == 125
        failure = outcome.endswith(("exception", "failed"))
        if failure:
            assert first.status is ActionStatus.FAILED
            assert first.error_code == "agent.settings.owner_notification_failed"
            assert first.output_payload["applied"] == "failed"
            assert "сохранены" in first.message and "ошибкой" in first.message
            assert execution.grant.revoked_reason == "action_failed"
            assert execution.grant.receipts["first"]["status"] == "failed"
            assert "dependent" not in execution.grant.receipts
            assert len(results) == 1 and manager.writes == ["ui.scale"]
            assert manager.get_setting("ui.next") == 0
            with pytest.raises(ValueError, match="revoked"):
                execution.require_current()
        else:
            assert first.status is ActionStatus.APPLIED and not first.error_code
            assert first.output_payload["applied"] == outcome
            assert not execution.grant.revoked_reason
            assert len(results) == 2 and manager.writes == ["ui.scale", "ui.next"]
            assert execution.grant.receipts["dependent"]["status"] == "applied"
        execution.apply_pending()
        assert len(manager.writes) == (1 if failure else 2)
    finally:
        settings_projection_registry.unregister(owner)
        execution.revoke("test_finished")
