"""Persisted Agent settings project into Capture's cached owner exactly once."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from gui.agent_setting_bindings import prepare_commit
from screen_selector.capture.settings.agent_bindings import bind_capture
from gui.agent_settings_bridge import notify_committed
from screen_selector.capture.domain import capture_settings as owner_module
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.settings.agent_settings_commit import apply_committed_preferences
from settings_modules.agent_settings import value_revision
from settings_modules.settings_manager import SettingsManager
from ui_common.application_surfaces import application_surface_registry


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    return SettingsManager(str(tmp_path / "settings.json"))


def _surface(qtbot, manager, model, *, kind="selector"):
    window = QWidget()
    qtbot.addWidget(window)
    qtbot._capture_owner_windows = [*getattr(qtbot, "_capture_owner_windows", ()), window]
    window.settings_manager = manager
    window.screen_capture_widget = QWidget(window)
    window.screen_capture_widget.controller = SimpleNamespace(model=SimpleNamespace(capture_settings=model))
    reference = application_surface_registry().register(kind, window, manager)
    return window, reference


def test_agent_fps_receipt_updates_real_model_and_editor_once_preserves_other_draft(qtbot, manager, monkeypatch):
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget

    model = CaptureSettings(settings_manager=manager)
    selector, _ = _surface(qtbot, manager, model)
    window, _ = _surface(qtbot, manager, model, kind="settings")
    page = window.cv_settings_tab = QWidget(window)
    tab = page.capture_settings_tab = QWidget(page)
    tab.editor = CaptureSettingsEditorWidget(model, tab, settings_manager=manager, auto_apply=True)
    window._agent_setting_bindings = {
        "capture." + str(i): binding for i, binding in enumerate(bind_capture(tab.editor))
    }
    window._on_selector_settings_committed = lambda _: None
    window.prepare_agent_settings_commit = lambda values: prepare_commit(window, values)
    window.notify_agent_settings_committed = lambda values: notify_committed(window, values)
    with QSignalBlocker(tab.editor.source_path_edit):
        tab.editor.source_path_edit.setText("unsaved unrelated source draft")
    signals, writes = [], []
    model.fps_changed.connect(signals.append)
    original_set = manager.set_setting
    monkeypatch.setattr(manager, "set_setting", lambda key, value: (writes.append((key, value)), original_set(key, value))[1])
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager, host_main_window=window)
    kind = "settings.set_non_secret_value"
    spec = build_default_action_registry().get(kind)
    request = ActionRequest(kind, {"key": "capture.fps", "value": 8,
                                  "expected_revision": value_revision(4)})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert model.fps == 4 and writes == [] and signals == []
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED and result.output_payload["persisted"] is True
    assert "capture.fps" in result.output_payload["application"]["verified_live_keys"]
    assert manager.get_setting("capture.fps") == model.fps == tab.editor.fps_spin.value() == 8
    assert writes == [("capture.fps", 8)] and signals == [8]
    assert tab.editor.source_path_edit.text() == "unsaved unrelated source draft"
    assert model.source_settings.source_path == "" and not model._loading
    # Persistence was the settings service's write, not another owner save.
    assert SettingsManager(manager.settings_path).get_setting("capture.fps") == 8


def test_source_patch_emits_one_coherent_group_with_other_patch_state_settled(qtbot, manager, monkeypatch):
    model = CaptureSettings(settings_manager=manager)
    _surface(qtbot, manager, model)
    model.source_settings.source_last_directory = "unsaved owner-local directory"
    notices = []
    model.source_settings_changed.connect(lambda source: notices.append(
        (source.source_type, source.source_path, source.backend, model.fps)))
    values = {"capture.source.source_type": "media_files", "capture.source.source_path": "committed.png",
              "capture.source.backend": "ffmpeg", "capture.fps": 8}
    for key, value in values.items():
        manager.set_setting(key, value)
    writes = []
    monkeypatch.setattr(manager, "set_setting", lambda *args: writes.append(args))
    verified = apply_committed_preferences(SimpleNamespace(settings_manager=manager), values)
    assert set(verified) == set(values)
    assert notices == [("media_files", "committed.png", "ffmpeg", 8)]
    assert model.source_settings.source_last_directory == "unsaved owner-local directory"
    assert writes == [] and not model._loading
    apply_committed_preferences(SimpleNamespace(settings_manager=manager), values)
    assert len(notices) == 1


def test_closed_foreign_unregistered_and_foreign_model_owners_are_skipped(qtbot, manager, tmp_path):
    active = CaptureSettings(settings_manager=manager)
    closed = CaptureSettings(settings_manager=manager)
    unregistered = CaptureSettings(settings_manager=manager)
    other_manager = SettingsManager(str(tmp_path / "foreign.json"))
    foreign = CaptureSettings(settings_manager=other_manager)
    _surface(qtbot, manager, active)
    closing, _ = _surface(qtbot, manager, closed)
    closing._selector_close_accepted = True
    _surface(qtbot, other_manager, foreign)
    _surface(qtbot, manager, foreign)  # Owner scope alone cannot grant a foreign model.
    manager.set_setting("capture.fps", 8)
    assert apply_committed_preferences(SimpleNamespace(settings_manager=manager), {"capture.fps": 8}) == ["capture.fps"]
    assert active.fps == 8 and closed.fps == unregistered.fps == foreign.fps == 4


def test_loaded_settings_editor_owner_projects_without_selector(qtbot, manager):
    model = CaptureSettings(settings_manager=manager)
    window, _ = _surface(qtbot, manager, model, kind="settings")
    page = window.cv_settings_tab = QWidget(window)
    tab = page.capture_settings_tab = QWidget(page)
    tab.editor = QWidget(tab)
    tab.editor.capture_settings = model
    changes = []
    model.fps_changed.connect(changes.append)
    manager.set_setting("capture.fps", 8)
    assert apply_committed_preferences(window, {"capture.fps": 8}) == ["capture.fps"]
    assert model.fps == 8 and changes == [8]


def test_stale_receipt_and_unaffected_fields_do_not_replace_owner_state(qtbot, manager):
    model = CaptureSettings(settings_manager=manager)
    _surface(qtbot, manager, model)
    manager.set_setting("capture.fps", 12)
    assert apply_committed_preferences(SimpleNamespace(settings_manager=manager), {"capture.fps": 8}) == []
    assert model.fps == 4
    assert apply_committed_preferences(SimpleNamespace(settings_manager=manager), {"ui.scale": 125}) == []
    assert model.fps == 4


def test_loading_flag_restored_when_projection_fails(manager, monkeypatch):
    model = CaptureSettings(settings_manager=manager)
    manager.set_setting("capture.fps", 8)
    monkeypatch.setattr(model, "load_from_dict", lambda _: (_ for _ in ()).throw(RuntimeError("projection failed")))
    with pytest.raises(RuntimeError, match="projection failed"):
        model.apply_committed_settings({"capture.fps": 8}, settings_manager=manager)
    assert model._loading is False and not model.signalsBlocked()


def test_signal_callback_native_setter_persists_and_preserves_unrelated_pending_marker(qtbot, manager, monkeypatch):
    model = CaptureSettings(settings_manager=manager)
    _surface(qtbot, manager, model)
    model._pending_persistence_keys.add("unrelated.readonly.pending")
    manager.set_setting("capture.fps", 8)
    writes = []
    original_set = manager.set_setting
    monkeypatch.setattr(manager, "set_setting", lambda key, value: (writes.append((key, value)), original_set(key, value))[1])
    model.fps_changed.connect(lambda _: model.update_playback_settings(loop=True))
    applied = apply_committed_preferences(SimpleNamespace(settings_manager=manager), {"capture.fps": 8})
    assert applied == ["capture.fps"]
    assert model.playback_settings.loop and manager.get_setting("capture.playback.loop") is True
    assert ("capture.playback.loop", True) in writes
    assert not any(key == "capture.fps" for key, _ in writes)
    assert "unrelated.readonly.pending" in model._pending_persistence_keys
    assert not model._loading


def test_reentrant_changed_target_does_not_claim_stale_receipt_live(qtbot, manager):
    model = CaptureSettings(settings_manager=manager)
    _surface(qtbot, manager, model)
    manager.set_setting("capture.fps", 8)
    model.fps_changed.connect(lambda fps: model.set_fps(12) if fps == 8 else None)
    assert apply_committed_preferences(SimpleNamespace(settings_manager=manager), {"capture.fps": 8}) == []
    assert model.fps == manager.get_setting("capture.fps") == 12


def test_model_retired_from_signal_callback_is_not_used_by_later_group(qtbot, manager):
    from shiboken6 import delete, isValid

    model = CaptureSettings(settings_manager=manager)
    window, _ = _surface(qtbot, manager, model)
    manager.set_setting("capture.fps", 8)
    manager.set_setting("capture.source.backend", "ffmpeg")
    notices = []
    model.fps_changed.connect(lambda _: delete(model))
    model.source_settings_changed.connect(lambda _: notices.append(True))
    assert apply_committed_preferences(SimpleNamespace(settings_manager=manager),
                                       {"capture.fps": 8, "capture.source.backend": "ffmpeg"}) == []
    assert not isValid(model) and notices == []
    # The fixture's owner retires its deleted cache reference too; unrelated
    # editor tests must not discover this intentionally invalid Qt wrapper.
    window.screen_capture_widget.controller.model.capture_settings = None
