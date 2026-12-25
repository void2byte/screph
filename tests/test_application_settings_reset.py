"""Isolated reset acceptance: owner defaults, recovery, races and failed receipts."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from settings_modules.application_history import ApplicationSettingsHistory
from settings_modules.application_reset import ApplicationSettingsReset
from settings_modules.settings_manager import SettingsManager


CENTRAL = "selector.canvas.cursor_hints_enabled"
INPUT = "INPUT_EMULATION.typing_speed"
TIMELINE = "timeline_module.implementation"


@pytest.fixture
def reset(tmp_path, monkeypatch):
    from screph_input import settings as inputs
    from screen_selector.cv.timeline import settings as timeline
    monkeypatch.setattr(inputs, "settings_file_path", lambda: tmp_path / "input.json")
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    manager = SettingsManager(str(tmp_path / "settings.json"))
    owner = ApplicationSettingsReset(manager)
    assert manager.set_setting(CENTRAL, not manager._settings_registry.get(CENTRAL).default_value())
    for key, value in ((INPUT, 1.5), (TIMELINE, "legacy")):
        owner.service.apply({key: value}, {key: owner.service.read(key)["revision"]})
    return owner


def _files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and path.suffix != ".lock"}


def test_preview_is_read_only_then_all_three_defaults_and_one_history_operation_restore_after_restart(reset, tmp_path):
    # Neither user data nor local state nor credentials/access/accounts are reset.
    protected = {"voice_recognition.openai.provider_api_key": "private-test-secret",
                 "codex_agent.permission_mode": "confirm",
                 "ai_agent.policy.automation_execution_enabled": True,
                 "ai_agent.context.allow_images": True,
                 "pearai.bridge_extension_consent": "accepted",
                 "agent_handoff.retention_background_enabled": False,
                 "capture.privacy.redaction_enabled": True,
                 "codex_agent.account_profile": {"mode": "existing", "home": "C:/user-account"},
                 "cv_panel.method_flow.authored_draft": {"nodes": [{"user": "draft"}]},
                 "user_extension.unregistered": "keep"}
    for key, value in protected.items():
        assert reset.manager.set_setting(key, value)
    for name in ("project.json", "model.bin", "cache.bin", "account.bin", "policies.json"):
        (tmp_path / name).write_bytes(b"keep-user-data")
    before = _files(tmp_path)
    groups = len(reset.history.list_changes())
    preview = reset.prepare_reset()
    assert _files(tmp_path) == before  # Closing/cancelling this preview needs no write.
    assert not reset.history.list_checkpoints()
    assert "private-test-secret" not in str(preview)
    assert {CENTRAL, INPUT, TIMELINE} <= {row["key"] for row in preview["changes"]}
    for row in preview["coverage"]:
        assert row["default"] == reset.service.registry.get(row["key"]).default_value()
    assert not set(protected) & {row["key"] for row in preview["coverage"]}
    old = {key: reset.service.read(key)["value"] for key in (CENTRAL, INPUT, TIMELINE)}
    result = reset.apply_reset(preview)
    assert result["status"] == "applied" and result["persisted"] is True
    assert len(result["receipts"]) == 3
    assert len(reset.history.list_changes()) == groups + 1
    group = reset.history.list_changes("user")[0]
    assert group["id"] == result["operation_id"] and group["persisted"] is True
    assert {row["store_id"] for row in group["writes"]} == {"central", "input", "timeline"}
    checkpoint = reset.history.get_checkpoint(result["checkpoint"]["id"])
    assert not set(protected) & set(checkpoint["stores"]["central"])
    for row in preview["coverage"]:
        assert reset.service.read(row["key"])["value"] == row["default"]
    for key, value in protected.items():
        assert reset.manager.get_setting(key) == value
    for name in ("project.json", "model.bin", "cache.bin", "account.bin", "policies.json"):
        assert (tmp_path / name).read_bytes() == b"keep-user-data"
    restarted = SettingsManager(reset.manager.settings_path)
    history = ApplicationSettingsHistory(restarted)
    restored = history.restore(history.prepare_restore(checkpoint["id"]))
    assert restored["status"] == "applied"
    assert {key: history.service.read(key)["value"] for key in old} == old
    with pytest.raises(ValueError, match="preview_stale"):
        reset.apply_reset(preview)


def test_every_registered_key_has_an_explicit_scope_decision(reset):
    preview = reset.prepare_reset()
    rows = preview["coverage"] + preview["exclusions"]
    for store_id, owner in reset.owners.items():
        covered = {row["key"] for row in rows if row["store_id"] == store_id}
        assert {spec.key for spec in owner.registry.specs()} <= covered
    assert any(row["reason"] == "retention_policy" for row in preview["exclusions"])


@pytest.mark.parametrize("change", ["central", "input", "timeline", "foreign_manager", "draft"])
def test_stale_values_or_new_unsaved_drafts_cannot_be_overwritten(reset, tmp_path, change):
    preview = reset.prepare_reset()
    if change == "central":
        reset.manager.set_setting("cv.panel.save_params_history", True)
    elif change == "foreign_manager":
        foreign = SettingsManager(reset.manager.settings_path)
        foreign.set_setting("cv.panel.save_params_history", True)
    elif change == "draft":
        class DraftHost:
            def prepare_agent_settings_commit(self, patch):
                raise ValueError("ui_draft_conflict")
        reset.host = DraftHost()
    else:
        key, value = (INPUT, 1.25) if change == "input" else ("timeline_module.show_filmstrip", False)
        reset.service.apply({key: value}, {key: reset.service.read(key)["revision"]})
    before = _files(tmp_path)
    with pytest.raises(ValueError, match="stale|draft_conflict"):
        reset.apply_reset(preview)
    assert _files(tmp_path) == before
    assert not reset.history.list_checkpoints()


def test_profile_implied_changes_are_reviewed_and_recovered(reset):
    from screph_input import settings as inputs
    key = "INPUT_EMULATION.usb_profile"
    reset.service.apply({key: "hid_only"}, {key: reset.service.read(key)["revision"]})
    before = inputs.load_input_emulation_settings(allow_missing=True)
    preview = reset.prepare_reset()
    assert "INPUT_EMULATION.hid_interface_number" in {row["key"] for row in preview["changes"]}
    result = reset.apply_reset(preview)
    assert result["status"] == "applied"
    history = ApplicationSettingsHistory(SettingsManager(reset.manager.settings_path))
    assert history.restore(history.prepare_restore(result["checkpoint"]["id"]))["status"] == "applied"
    assert inputs.load_input_emulation_settings(allow_missing=True) == before


def test_callback_cannot_silently_change_the_next_store(reset):
    class Host:
        def notify_agent_settings_committed(self, patch):
            if CENTRAL in patch:
                key = INPUT
                reset.service.input.apply({key: 1.25}, {key: reset.service.read(key)["revision"]})
            return {"applied": "owner_notified"}
    reset.host = Host()
    result = reset.apply_reset(reset.prepare_reset())
    assert result["status"] == "partial" and result["persisted"] is False
    assert reset.service.read(INPUT)["value"] == 1.25
    assert reset.service.read(TIMELINE)["value"] == "legacy"
    assert result["errors"][0]["code"].endswith("preview_stale")
    group = next(row for row in reset.history.list_changes() if row["id"] == result["operation_id"])
    assert group["application"]["details"]["persisted"] is False


@pytest.mark.parametrize("fault", ["save", "notification", "after_write", "history_ack"])
def test_partial_failure_is_honest_and_checkpoint_survives(reset, monkeypatch, fault):
    preview = reset.prepare_reset()
    if fault == "save":
        def fail(_values):
            raise OSError("disk full")
        monkeypatch.setattr(reset.manager._settings_service.store.store, "save", fail)
    elif fault == "notification":
        class Host:
            def notify_agent_settings_committed(self, patch):
                raise RuntimeError("UI notification failed")
        reset.host = Host()
    elif fault == "after_write":
        apply = reset.service.input.apply
        def after_write(patch, revisions):
            apply(patch, revisions)
            raise RuntimeError("publication acknowledged late")
        monkeypatch.setattr(reset.service.input, "apply", after_write)
    else:
        monkeypatch.setattr(reset.history, "_finish_write", lambda *args, **kwargs: None)
    result = reset.apply_reset(preview)
    assert result["status"] in {"partial", "failed"} and result["errors"]
    assert reset.history.get_checkpoint(result["checkpoint"]["id"])
    if fault == "save":
        assert result["persisted"] is False
        assert result["receipts"][0]["persisted"] is False
        assert result["receipts"][0]["session_dirty"] is True
        assert result["pending_boundaries"]["settings.session"] == "restart_required"
    elif fault == "after_write":
        assert result["receipts"][1]["persisted"] is True
        assert reset.service.read(TIMELINE)["value"] == "legacy"
    elif fault == "history_ack":
        assert result["persisted"] is True
        assert reset.history.list_changes("user")[0]["persisted"] is None
    else:
        assert result["receipts"][0]["persisted"] is True
        assert result["receipts"][0]["application"]["applied"] == "failed"


def test_checkpoint_failure_prevents_any_settings_write(reset, monkeypatch, tmp_path):
    preview = reset.prepare_reset()
    before = _files(tmp_path)
    def fail(*args, **kwargs):
        raise OSError("checkpoint unavailable")
    monkeypatch.setattr(reset.history, "save_checkpoint", fail)
    with pytest.raises(OSError, match="checkpoint unavailable"):
        reset.apply_reset(preview)
    assert _files(tmp_path) == before


def test_invalid_raw_setting_cannot_be_reported_as_already_default(reset, tmp_path):
    persisted = reset.manager.get_all_settings()
    persisted["updates"]["startup_delay_ms"] = -1
    Path(reset.manager.settings_path).write_text(json.dumps(persisted), encoding="utf-8")
    reset.manager.load_settings()
    before = _files(tmp_path)
    with pytest.raises(ValueError, match="invalid_saved_value:updates.startup_delay_ms"):
        reset.prepare_reset()
    assert _files(tmp_path) == before


def test_agent_permission_preferences_stay_outside_reset_and_do_not_block_restore(reset):
    # The settings port refuses writes of these preferences; a reset that
    # planned or checkpointed them could neither apply nor be restored.
    chosen = {"ai_agent.enabled": True, "ai_agent.connected_agents.enabled": False,
              "ai_agent.competencies.canvas.enabled": False}
    for key, value in chosen.items():
        assert reset.manager.set_setting(key, value)
    preview = reset.prepare_reset()
    reasons = {row["key"]: row["reason"] for row in preview["exclusions"] if row["store_id"] == "central"}
    planned = {row["key"] for row in preview["coverage"]} | {row["key"] for row in preview["changes"]}
    for key in chosen:
        assert reasons[key] == "permission_preference_requires_user_ui"
        assert key not in planned
    result = reset.apply_reset(preview)
    assert result["status"] == "applied"
    checkpoint = reset.history.get_checkpoint(result["checkpoint"]["id"])
    assert not set(chosen) & set(checkpoint["stores"]["central"])
    for key, value in chosen.items():
        assert reset.manager.get_setting(key) == value
    history = ApplicationSettingsHistory(SettingsManager(reset.manager.settings_path))
    assert history.restore(history.prepare_restore(checkpoint["id"]))["status"] == "applied"
    assert history.service.read(CENTRAL)["value"] != reset.service.registry.get(CENTRAL).default_value()
