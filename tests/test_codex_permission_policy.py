"""Typed defaults, immutable coding permissions, and their common UI projection."""

from dataclasses import FrozenInstanceError
import json
from pathlib import Path

import pytest

from runtime.agent_hosts.codex.permission_policy import PERMISSION_MODE_KEY, capture_permission_policy


class Settings:
    def __init__(self, mode=None):
        self.values = {} if mode is None else {PERMISSION_MODE_KEY: mode}
        self.refuse = False

    def get_setting(self, key, default=None, **_):
        return self.values.get(key, default)

    def set_setting(self, key, value, **_):
        if self.refuse:
            return False
        self.values[key] = value
        return True


def test_permission_default_validation_and_capture():
    from settings_core import SettingsValidationError
    from settings_modules.settings_registry import build_settings_registry
    spec = build_settings_registry().get(PERMISSION_MODE_KEY)
    assert spec.owner == "codex_agent" and spec.default == "full_access"
    assert spec.validate("confirm") == "confirm"
    for value in (True, "disabled", "", None):
        with pytest.raises(SettingsValidationError):
            spec.validate(value)
        with pytest.raises(ValueError):
            settings = Settings()
            settings.values[PERMISSION_MODE_KEY] = value
            capture_permission_policy(settings)
    for missing_owner in (None, object()):
        with pytest.raises(TypeError, match="settings manager"):
            capture_permission_policy(missing_owner)
    settings = Settings()
    captured = capture_permission_policy(settings)
    assert captured.full_access and captured.sandbox == "danger-full-access" and captured.approval_policy == "never"
    settings.set_setting(PERMISSION_MODE_KEY, "confirm")
    assert captured.mode == "full_access"
    with pytest.raises(FrozenInstanceError):
        captured.mode = "confirm"
    restricted = capture_permission_policy(settings)
    assert not restricted.full_access and restricted.sandbox == "workspace-write" and restricted.approval_policy == "on-request"


def test_permission_widget_persists_and_restores_failed_choice(qtbot):
    from llm.ui.codex_permissions import CodexPermissionWidget
    settings = Settings()
    widget = CodexPermissionWidget(settings)
    qtbot.addWidget(widget)
    widget.show()
    assert widget.mode.objectName() == "screphAgentPermissionMode"
    assert widget.mode.currentData() == "full_access"
    widget.mode.setCurrentIndex(widget.mode.findData("confirm"))
    with qtbot.waitSignal(widget.permission_changed):
        widget.mode.activated.emit(widget.mode.currentIndex())
    assert settings.values[PERMISSION_MODE_KEY] == "confirm"
    settings.refuse = True
    widget.mode.setCurrentIndex(widget.mode.findData("full_access"))
    widget.mode.activated.emit(widget.mode.currentIndex())
    assert widget.mode.currentData() == "confirm" and widget.status.isVisible()
    widget.retranslate_ui()
    assert widget.mode.currentData() == "confirm" and widget.mode.accessibleName()
    settings.values[PERMISSION_MODE_KEY] = "full_access"
    widget.load_settings()
    assert widget.mode.currentData() == "full_access" and not widget.status.isVisible()


@pytest.mark.parametrize("mode,expected_type,expected_approval", [
    ("full_access", "dangerFullAccess", "never"), ("confirm", "workspaceWrite", "on-request")])
def test_native_job_keeps_permission_snapshot_after_settings_change(tmp_path, monkeypatch, mode, expected_type, expected_approval):
    from contextlib import nullcontext
    from runtime.dependencies import codex
    from runtime.agent_hosts.codex.service import shutdown_all
    from ide_interaction.codex_session import CodexSession
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from tests.test_agent_handoff_v2 import _write_project
    from tests.test_codex_coding_session import coding_factory
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "account"))
    executable = tmp_path / "codex.exe"
    executable.touch()
    monkeypatch.setattr(codex, "selected_executable", lambda _: executable)
    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    settings = Settings(mode)
    store = ControlStore(tmp_path / "control.sqlite3")
    prep = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
        adapter_profile_id="codex_cli_managed", objective="Permission capture fixture", control_store=store)
    claimed = store.claim_delivery(prep.intent.delivery.delivery_id, lease_owner="permission-test")
    factory, log = coding_factory(tmp_path)
    session = CodexSession(workspace=tmp_path, settings=settings, model="gpt-5.6-terra", preparation=prep,
                          claimed=claimed, prompt="Offline fixture", client_factory=factory)
    settings.set_setting(PERMISSION_MODE_KEY, "confirm" if mode == "full_access" else "full_access")
    try:
        session.start()
        session.join(8)
        assert session.done and session.snapshot()["status"] == "completed"
        assert session.snapshot()["permission_mode"] == mode
        messages = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        thread = next(row["params"] for row in messages if row.get("method") == "thread/start")
        turn = next(row["params"] for row in messages if row.get("method") == "turn/start")
        nonce = next(row["params"] for row in messages if row.get("method") == "command/exec")
        assert thread["sandbox"] == session.permission_policy.sandbox
        assert thread["approvalPolicy"] == turn["approvalPolicy"] == expected_approval
        assert turn["sandboxPolicy"]["type"] == nonce["sandboxPolicy"]["type"] == expected_type
        assert not list(tmp_path.glob(".screph-codex-probe-*"))
    finally:
        session.stop()
        session.join(4)
        shutdown_all()
