"""Actual persisted changes, attribution, crash ambiguity and safe snapshots."""

from contextlib import contextmanager
import json
import sqlite3
import threading

import pytest

from settings_core import SettingSpec, SettingsRegistry
from settings_modules.change_history import (
    MAX_CHECKPOINTS, MAX_GROUPS, SettingsHistory, SettingsHistoryError,
    default_settings_history_path, get_settings_history, safe_settings_values,
    settings_change, user_settings_change,
)
from settings_modules.settings_manager import SettingsManager


def history_for(tmp_path):
    return SettingsHistory(tmp_path / "history.sqlite3")


def test_central_typed_full_and_unknown_writers_record_actual_disk_diff(tmp_path):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    history = get_settings_history(manager)
    baseline = history.list_changes()
    assert baseline and all(row["actor"] == "system" for row in baseline)
    with settings_change("agent", label="Agent settings", task_id="task", turn_id="turn", action_id="action") as origin:
        assert manager.set_setting("ui.theme", "dark")
        assert manager.update_settings({"omniparser": {"gpu_enabled": True}})
        assert manager.save_settings()
    rows = history.list_changes(actor="agent")
    assert len(rows) == 1 and rows[0]["id"] == origin.operation_id
    assert len(origin.row_ids) == 2  # Final no-op Save creates no duplicate.
    assert rows[0]["persisted"] is True
    assert {change["key"] for change in rows[0]["changes"]} == {"ui.theme", "omniparser.gpu_enabled"}
    assert rows[0]["metadata"] == {"task_id": "task", "turn_id": "turn", "action_id": "action"}
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["ui"]["theme"] == "dark"
    assert manager.set_setting("ui.theme", "light")
    assert history.list_changes(actor="unknown")[0]["changes"][0]["after"] == "light"
    assert get_settings_history(manager).path == tmp_path / "settings.history" / "history.sqlite3"


def test_nested_manual_scope_keeps_explicit_actor_and_group(tmp_path):
    history = history_for(tmp_path)
    with settings_change("agent", history=history) as origin:
        with user_settings_change("Manual nested") as nested:
            assert nested is origin
            with history.track_write("central", {"ui.theme": "light"}, {"ui.theme": "dark"}):
                pass
        with history.track_write("central", {"ui.theme": "dark"}, {"ui.theme": "system"}):
            pass
    row = history.list_changes()[0]
    assert row["actor"] == "agent" and len(row["row_ids"]) == 2
    assert row["changes"][0]["before"] == "light" and row["changes"][0]["after"] == "system"
    with user_settings_change("UI toggle"):
        with history.track_write("central", {}, {"ui.theme": "light"}):
            pass
    assert history.list_changes()[0]["actor"] == "user"


def test_failed_store_write_is_recorded_without_becoming_persisted(tmp_path, monkeypatch):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    original = (tmp_path / "settings.json").read_bytes()

    def fail(_values):
        raise OSError("disk unavailable")

    monkeypatch.setattr(manager._settings_service.store.store, "save", fail)
    with settings_change("user"):
        assert manager.set_setting("ui.theme", "dark") is False
    assert (tmp_path / "settings.json").read_bytes() == original
    assert get_settings_history(manager).list_changes(actor="user")[0]["persisted"] is False


def test_failed_final_history_mark_keeps_pending_and_successful_owner_write(tmp_path, monkeypatch):
    history = history_for(tmp_path)
    original_connection = history._connection
    calls = []

    @contextmanager
    def connection():
        calls.append(True)
        if len(calls) == 2:
            raise sqlite3.OperationalError("history finalization unavailable")
        with original_connection() as db:
            yield db

    monkeypatch.setattr(history, "_connection", connection)
    written = []
    with history.track_write("central", {}, {"ui.theme": "dark"}):
        written.append(True)
    assert written == [True]
    assert history.list_changes()[0]["persisted"] is None


def test_history_respects_owner_flags_and_keeps_ordinary_nested_values():
    registry = SettingsRegistry()
    registry.register_many([
        SettingSpec("ui.theme", value_type=str),
        SettingSpec("ui", value_type=dict),
        SettingSpec("codex_agent.permission_mode", value_type=str),
        SettingSpec("auth.api_key", value_type=str, scope="secret"),
        SettingSpec("ui.last_page", value_type=str, scope="local_state"),
        SettingSpec("auth.other", value_type=str, redact=True),
        SettingSpec("ui.fields", value_type=list),
    ])
    fields = [{"api_key": "API key", "token": "word"}]
    values = safe_settings_values({"ui": {"theme": "dark", "last_page": "main", "fields": fields},
        "codex_agent": {"permission_mode": "full_access"}, "auth": {"api_key": "private", "other": "private"},
        "unknown": "ignored"}, registry)
    assert values == {"ui.theme": "dark", "ui.fields": fields}


@pytest.mark.parametrize("values", [
    {"codex_agent.permission_mode": "full_access"}, {"ui.options": {"permissions": "full_access"}},
])
def test_direct_store_boundary_rejects_unsafe_snapshots(tmp_path, values):
    history = history_for(tmp_path)
    with pytest.raises(SettingsHistoryError, match="unsafe_value"):
        history.save_checkpoint("Unsafe", {"central": values})
    with pytest.raises(SettingsHistoryError, match="unsafe_value"):
        with history.track_write("central", {}, values):
            pytest.fail("unsafe write admitted")
    assert not history.list_checkpoints() and not history.list_changes()


def test_application_receipt_is_separate_and_drops_arbitrary_values(tmp_path):
    history = history_for(tmp_path)
    with settings_change("agent") as origin:
        with history.track_write("central", {}, {"ui.theme": "dark"}):
            pass
    history.set_application(origin.operation_id, "failed", {"error_code": "settings.notify_failed",
        "persisted": True, "current": {"api_key": "private"}, "exception": "private"})
    row = history.list_changes()[0]
    assert row["persisted"] is True
    assert row["application"] == {"applied": "failed", "details": {
        "error_code": "settings.notify_failed", "persisted": True}}


def test_checkpoints_are_exact_and_named_entries_are_not_evicted(tmp_path):
    history = history_for(tmp_path)
    for index in range(MAX_CHECKPOINTS):
        saved = history.save_checkpoint(str(index), {"central": {"ui.scale": index}})
        assert history.get_checkpoint(saved["id"]) == saved
    with pytest.raises(SettingsHistoryError, match="named_checkpoint_limit"):
        history.save_checkpoint("Extra", {"central": {"ui.scale": 1}})
    assert len(history.list_checkpoints()) == MAX_CHECKPOINTS


def test_old_auto_checkpoint_and_old_complete_groups_are_bounded(tmp_path):
    history = history_for(tmp_path)
    for index in range(MAX_CHECKPOINTS + 1):
        history.save_checkpoint("Before task", {"central": {"ui.scale": index}}, task_id=str(index))
    assert len(history.list_checkpoints()) == MAX_CHECKPOINTS
    assert history.list_checkpoints()[-1]["task_id"] == "1"
    for index in range(MAX_GROUPS + 1):
        with history.track_write("central", {}, {"ui.scale": index}):
            pass
    assert len(history.list_changes()) == MAX_GROUPS
    assert history.list_changes()[-1]["changes"][0]["after"] == 1


def test_oversized_and_non_json_values_fail_before_effect(tmp_path):
    history = history_for(tmp_path)
    for value in ("x" * 131073, float("nan")):
        with pytest.raises(SettingsHistoryError):
            with history.track_write("central", {}, {"ui.theme": value}):
                pytest.fail("invalid write admitted")
    assert not history.list_changes()


def test_default_path_does_not_create_storage(tmp_path, monkeypatch):
    monkeypatch.setattr("settings_modules.change_history.get_runtime_file", lambda *_: tmp_path / "settings.json")
    assert default_settings_history_path() == tmp_path / "settings.history" / "history.sqlite3"
    assert not (tmp_path / "settings.history").exists()


def test_module_stores_honor_explicit_task_history_without_global_storage(tmp_path, monkeypatch):
    history = history_for(tmp_path)
    monkeypatch.setattr("settings_modules.change_history.get_runtime_file", lambda *_: pytest.fail("global storage selected"))
    with settings_change("agent", history=history):
        assert get_settings_history() is history


def test_interruption_leaves_unknown_outcome_pending(tmp_path):
    history = history_for(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        with history.track_write("central", {}, {"ui.theme": "dark"}):
            raise KeyboardInterrupt()
    assert history.list_changes()[0]["persisted"] is None


def test_group_partial_failure_preserves_actual_saved_value_and_every_attempt(tmp_path, monkeypatch):
    manager = SettingsManager(str(tmp_path / "settings.json"))

    def fail(_values):
        raise OSError("disk unavailable")

    with settings_change("user"):
        assert manager.set_setting("ui.theme", "dark")
        monkeypatch.setattr(manager._settings_service.store.store, "save", fail)
        assert manager.set_setting("ui.theme", "light") is False
        assert manager.set_setting("omniparser.gpu_enabled", True) is False
    row = get_settings_history(manager).list_changes(actor="user")[0]
    assert row["persisted"] is False and row["partial"] is True
    changes = {item["key"]: item for item in row["changes"]}
    assert changes["ui.theme"]["after"] == "dark"
    assert changes["ui.theme"]["persisted"] is True
    assert changes["omniparser.gpu_enabled"]["persisted"] is False
    assert [write["persisted"] for write in row["writes"]] == [True, False, False]
    assert row["writes"][1]["changes"][0]["after"] == "light"
    disk = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert disk["ui"]["theme"] == "dark" and disk["omniparser"]["gpu_enabled"] is False


def test_physical_capacity_evicts_completed_history_before_limit(tmp_path, monkeypatch):
    import settings_modules.change_history as history_module

    limit = 128 * 1024
    monkeypatch.setattr(history_module, "MAX_HISTORY_BYTES", limit)
    history = history_for(tmp_path)
    for index in range(12):
        with history.track_write("central", {}, {"ui.theme": "x" * 24000 + str(index)}):
            pass
    rows = history.list_changes()
    assert 0 < len(rows) < 12
    assert rows[0]["changes"][0]["after"].endswith("11")
    assert history.path.stat().st_size <= limit


def test_checked_central_write_rejects_second_manager_disk_change(tmp_path):
    path = str(tmp_path / "settings.json")
    manager = SettingsManager(path)
    foreign = SettingsManager(path)
    expected = manager.get_all_settings()
    assert foreign.set_setting("ui.theme", "dark")
    with pytest.raises(SettingsHistoryError, match="owner_state_stale"):
        with manager._settings_service.store.checked_write(expected):
            pytest.fail("stale restore admitted")
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["ui"]["theme"] == "dark"


def test_checked_central_write_holds_os_lock_and_reuses_it_for_normal_save(tmp_path):
    path = str(tmp_path / "settings.json")
    manager = SettingsManager(path)
    foreign = SettingsManager(path)
    expected = manager.get_all_settings()
    completed, results = threading.Event(), []

    def attempt_foreign_write():
        try:
            results.append(foreign.set_setting("ui.theme", "light"))
        finally:
            completed.set()

    with manager._settings_service.store.checked_write(expected):
        worker = threading.Thread(target=attempt_foreign_write)
        worker.start()
        assert completed.wait(5), "foreign lock must reject without blocking the checked transaction"
        worker.join(timeout=5)
        assert results == [False]
        assert manager.set_setting("ui.theme", "dark") is True
        assert manager.save_settings() is True
    assert not worker.is_alive()
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["ui"]["theme"] == "dark"
    # Once the exact restore transaction finishes, another owner can acquire
    # the OS lock normally. The failed attempt never reached disk.
    assert foreign.set_setting("ui.theme", "light") is True


def test_central_save_waits_for_short_foreign_writer(tmp_path):
    from project_core.locking import AdvisoryFileLock

    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    ready, release = threading.Event(), threading.Event()

    def foreign_writer():
        with AdvisoryFileLock(path.with_suffix(".json.lock")):
            ready.set()
            assert release.wait(5)

    worker = threading.Thread(target=foreign_writer)
    worker.start()
    timer = threading.Timer(0.15, release.set)
    try:
        assert ready.wait(5)
        timer.start()
        assert manager.set_setting("ui.theme", "dark") is True
        assert json.loads(path.read_text(encoding="utf-8"))["ui"]["theme"] == "dark"
        assert get_settings_history(manager).list_changes()[0]["persisted"] is True
    finally:
        release.set()
        timer.cancel()
        worker.join(timeout=5)
    assert not worker.is_alive()


def test_agent_owner_apply_rejects_cached_revision_after_foreign_persistence(tmp_path):
    from settings_modules.agent_settings import AgentSettingError, AgentSettingsService

    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    foreign = SettingsManager(str(path))
    owner = AgentSettingsService(manager, manager._settings_registry)
    revision = owner.read("ui.theme")["revision"]
    assert foreign.set_setting("ui.theme", "dark") is True
    foreign_bytes = path.read_bytes()
    history_count = len(get_settings_history(manager).list_changes())
    with settings_change("agent"):
        with pytest.raises(AgentSettingError, match="revision_stale"):
            owner.apply({"ui.theme": "light"}, {"ui.theme": revision})
    assert path.read_bytes() == foreign_bytes
    assert len(get_settings_history(manager).list_changes()) == history_count


def test_selected_named_checkpoint_delete_frees_limit_without_erasing_history(tmp_path):
    history = history_for(tmp_path)
    with settings_change("user"):
        with history.track_write("central", {}, {"ui.theme": "dark"}):
            pass
    journal = history.list_changes()
    checkpoints = [history.save_checkpoint(str(index), {"central": {"ui.scale": index}})
                   for index in range(MAX_CHECKPOINTS)]
    selected = checkpoints[4]
    assert history.delete_checkpoint(selected["id"]) is True
    assert history.delete_checkpoint(selected["id"]) is False
    remaining = {item["id"] for item in history.list_checkpoints()}
    assert remaining == {item["id"] for item in checkpoints if item != selected}
    assert history.list_changes() == journal
    saved = history.save_checkpoint("Before new task", {"central": {"ui.scale": 125}}, task_id="new-task")
    assert history.get_checkpoint(saved["id"]) == saved
    assert len(history.list_checkpoints()) == MAX_CHECKPOINTS
    assert history.list_changes() == journal
