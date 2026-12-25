from pathlib import Path

import pytest

from settings_core import SettingsRegistry
from settings_modules.application_history import ApplicationSettingsHistory
from settings_modules.change_history import settings_change
from settings_modules.settings_manager import SettingsManager


A = "selector.canvas.cursor_hints_enabled"
B = "cv.panel.save_params_history"


@pytest.fixture
def history_owner(tmp_path, monkeypatch):
    from screph_input import settings as inputs
    from screen_selector.cv.timeline import settings as timeline
    monkeypatch.setattr(inputs, "settings_file_path", lambda: tmp_path / "input.json")
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    manager = SettingsManager(str(tmp_path / "settings.json"))
    manager._history_test_all_registry = manager._settings_registry
    registry = SettingsRegistry()
    for key in (A, B):
        registry.register(manager._settings_registry.get(key))
    manager._settings_registry = registry
    return ApplicationSettingsHistory(manager)


def test_grouped_manual_and_agent_history_survive_restart_and_checkpoint_restore(history_owner):
    owner = history_owner
    initial = {key: owner.manager.get_setting(key) for key in (A, B)}
    checkpoint = owner.create_checkpoint("До настройки")
    with settings_change("user", label="Apply", history=owner.history):
        owner.manager.set_setting(A, not initial[A])
        owner.manager.set_setting(B, not initial[B])
    with settings_change("agent", label="Agent", history=owner.history, session_id="chat-a", turn_id="turn-a"):
        owner.manager.set_setting(B, initial[B])
    user = owner.list_changes("user")
    assert len(user) == 1 and len(user[0]["changes"]) == 2
    assert len(owner.list_changes("agent")) == 1
    restarted = SettingsManager(owner.manager.settings_path)
    restarted._settings_registry = owner.manager._settings_registry
    owner = ApplicationSettingsHistory(restarted)
    assert owner.list_changes("agent")[0]["metadata"]["session_id"] == "chat-a"
    preview = owner.prepare_restore(checkpoint["id"])
    assert {row["key"] for row in preview["changes"]} == {A}
    assert preview["overwritten_changes"][0]["actor"] == "user"
    result = owner.restore(preview)
    assert result["status"] == "applied" and result["persisted"]
    assert {key: restarted.get_setting(key) for key in (A, B)} == initial
    assert len(owner.list_changes("user")) == 2
    count = len(owner.list_changes())
    assert owner.restore(owner.prepare_restore(checkpoint["id"]))["status"] == "applied"
    assert len(owner.list_changes()) == count


def test_checkpoint_preview_rejects_later_manual_write_and_draft(history_owner):
    owner = history_owner
    checkpoint = owner.create_checkpoint("Initial")
    owner.manager.set_setting(A, not owner.manager.get_setting(A))
    preview = owner.prepare_restore(checkpoint["id"])
    owner.manager.set_setting(B, not owner.manager.get_setting(B))
    with pytest.raises(ValueError, match="preview_stale"):
        owner.restore(preview)
    preview = owner.prepare_restore(checkpoint["id"])

    class DraftHost:
        def prepare_agent_settings_commit(self, _patch):
            raise ValueError("ui_draft_conflict")

    before = Path(owner.manager.settings_path).read_bytes()
    owner.host = DraftHost()
    with pytest.raises(ValueError, match="ui_draft_conflict"):
        owner.restore(preview)
    assert Path(owner.manager.settings_path).read_bytes() == before


def test_checkpoint_restore_does_not_overwrite_a_second_settings_manager(history_owner):
    owner = history_owner
    checkpoint = owner.create_checkpoint("Initial")
    owner.manager.set_setting(A, not owner.manager.get_setting(A))
    preview = owner.prepare_restore(checkpoint["id"])
    foreign = SettingsManager(owner.manager.settings_path)
    foreign.set_setting(B, not foreign.get_setting(B))
    committed = Path(owner.manager.settings_path).read_bytes()
    with pytest.raises(ValueError, match="owner_state_stale"):
        owner.restore(preview)
    assert Path(owner.manager.settings_path).read_bytes() == committed


def test_restore_separate_stores_and_partial_application_failure(history_owner):
    owner = history_owner
    checkpoint = owner.create_checkpoint("Initial")
    owner.manager.set_setting(A, not owner.manager.get_setting(A))
    key = "INPUT_EMULATION.typing_speed"
    current = owner.service.read(key)
    owner.service.apply({key: 1.5}, {key: current["revision"]})
    preview = owner.prepare_restore(checkpoint["id"])

    class FailingHost:
        def notify_agent_settings_committed(self, _patch):
            return {"applied": "failed"}

    owner.host = FailingHost()
    result = owner.restore(preview)
    assert result["status"] == "partial" and not result["persisted"]
    assert result["receipts"][0]["persisted"] is True
    assert owner.service.read(key)["value"] == 1.5
    assert owner.list_changes("user")[0]["application"]["applied"] == "failed"
    owner.host = None
    assert owner.restore(owner.prepare_restore(checkpoint["id"]))["status"] == "applied"


@pytest.mark.parametrize("damaged", ["timeline", "input"])
def test_unreadable_store_stays_out_of_a_task_checkpoint_and_its_restore(history_owner, tmp_path, damaged):
    owner = history_owner
    store = tmp_path / (damaged + ".json")
    store.write_text("not-json", encoding="utf-8")
    with pytest.raises(ValueError, match=damaged + "_store_unavailable"):
        owner.create_checkpoint("Manual")
    checkpoint = owner.create_checkpoint("Before Agent", task_id="task", skip_unavailable=True)
    assert set(checkpoint["stores"]) == {"central", "input", "timeline"} - {damaged}
    initial = owner.manager.get_setting(A)
    owner.manager.set_setting(A, not initial)
    assert owner.restore(owner.prepare_restore(checkpoint["id"]))["status"] == "applied"
    assert owner.manager.get_setting(A) == initial
    assert store.read_text(encoding="utf-8") == "not-json"


def test_checkpoint_excludes_permissions_and_credentials_and_deduplicates_task(history_owner):
    owner = history_owner
    owner.manager._settings_registry = owner.manager._history_test_all_registry
    owner = ApplicationSettingsHistory(owner.manager)
    first = owner.create_checkpoint("Before Agent", task_id="task")
    assert owner.create_checkpoint("Before Agent", task_id="task")["id"] == first["id"]
    assert {A, B}.issubset(first["stores"]["central"])
    assert len(first["stores"]["central"]) > 100
    assert "codex_agent.permission_mode" not in first["stores"]["central"]
    assert not {"ui.last_settings_page", "updates.last_auto_check_at", "updates.last_prompted_version"}.intersection(
        first["stores"]["central"])
    count = len(owner.list_changes())
    owner.manager.set_setting("ui.last_settings_page", 7)
    assert len(owner.list_changes()) == count
    assert not owner.prepare_restore(first["id"])["changes"]


def test_agent_actions_reference_one_task_checkpoint_and_observed_identity(history_owner):
    from dataclasses import replace
    from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus

    owner = history_owner
    adapter = SettingsDependenciesAgentAdapter(settings_manager=owner.manager)
    kind = "settings.set_non_secret_value"
    spec = ActionSpec(kind, "settings_dependencies", "Настройка")
    ids = []
    for key in (A, B):
        state = owner.service.read(key)
        request = ActionRequest(kind=kind, request_id="action-" + key,
            input_payload={"key": key, "value": not state["value"], "expected_revision": state["revision"]})
        preview = adapter.preview(request, spec)
        assert preview.status is ActionStatus.PREVIEW
        assert len(owner.list_checkpoints()) == len(ids[:1])
        with settings_change("agent", session_id="session", task_id="task", turn_id="turn",
                             model="observed-model", backend="custom"):
            result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
        assert result.status is ActionStatus.APPLIED
        assert result.output_payload["persisted"]
        assert result.output_payload["settings_history_id"]
        ids.append(result.output_payload["settings_checkpoint_id"])
    assert ids[0] == ids[1] and len(owner.list_checkpoints()) == 1
    rows = owner.list_changes("agent")
    assert len(rows) == 2
    assert all(row["metadata"]["task_id"] == "task" and row["metadata"]["model"] == "observed-model" for row in rows)
