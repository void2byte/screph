"""Standalone Capture drafts participate before persistence without a main host."""

from dataclasses import replace
import gc
import weakref

import pytest
from PySide6.QtCore import QSignalBlocker

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.settings.settings_window import AdvancedSettingsWindow
from settings_modules.agent_settings import value_revision
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_projections import SettingsProjectionRegistry


@pytest.fixture
def manager(tmp_path, monkeypatch):
    from screen_selector.capture.domain import capture_settings
    from screen_selector.cv.timeline import settings as timeline
    from i18n.translation_manager import get_translation_manager

    monkeypatch.setattr(
        capture_settings, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts)
    )
    monkeypatch.setattr(
        timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json"
    )
    manager = SettingsManager(str(tmp_path / "settings.json"))
    get_translation_manager(manager)
    return manager


def dialog(qtbot, manager):
    model = CaptureSettings(settings_manager=manager)
    window = AdvancedSettingsWindow(model, settings_manager=manager)
    qtbot.addWidget(window)
    window.show()
    return window


def mutation(manager, value=8):
    kind = "settings.set_non_secret_value"
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
    request = ActionRequest(
        kind,
        {
            "key": "capture.fps",
            "value": value,
            "expected_revision": value_revision(manager.get_setting("capture.fps", 4)),
        },
    )
    return adapter, request, build_default_action_registry().get(kind)


def test_standalone_no_main_owner_sync_preserves_draft_and_subsequent_save(
    qtbot, manager
):
    window = dialog(qtbot, manager)
    signals = []
    window.capture_settings.fps_changed.connect(signals.append)
    window.editor.source_path_edit.setText("unrelated draft")
    window.editor._mark_changed()
    lease = object()
    window.editor.capture_scope_settings._window_draft = lease
    adapter, request, spec = mutation(manager)
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    result = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token), spec
    )
    assert result.status is ActionStatus.APPLIED
    assert (
        manager.get_setting("capture.fps")
        == window.capture_settings.fps
        == window.editor.fps_spin.value()
        == 8
    )
    assert signals == [8]
    assert window.editor.source_path_edit.text() == "unrelated draft"
    assert window.editor.capture_scope_settings._window_draft is lease
    assert window.has_unsaved_changes and window.editor.has_unsaved_changes
    window.editor.capture_scope_settings._window_draft = None
    window._save_settings(notify=False)
    assert manager.get_setting("capture.fps") == window.capture_settings.fps == 8
    assert manager.get_setting("capture.source.source_path") == "unrelated draft"
    window.reject()


def test_target_dirty_before_first_preview_and_after_preview_blocks_writes(
    qtbot, manager
):
    window = dialog(qtbot, manager)
    window.editor.fps_spin.setValue(6)
    adapter, request, spec = mutation(manager)
    blocked = adapter.preview(request, spec)
    assert blocked.error_code == "agent.settings.ui_draft_conflict"
    assert manager.get_setting("capture.fps", 4) == 4
    window.editor.fps_spin.setValue(4)
    preview = adapter.preview(request, spec)
    window.editor.fps_spin.setValue(7)
    blocked = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token), spec
    )
    assert blocked.error_code == "agent.settings.ui_draft_conflict"
    assert manager.get_setting("capture.fps", 4) == 4
    window.reject()


def test_closed_and_foreign_drafts_skip_reopen_refreshes_pristine_owner(
    qtbot, manager, tmp_path
):
    closed = dialog(qtbot, manager)
    closed.editor.fps_spin.setValue(6)
    closed.reject()
    foreign = dialog(qtbot, SettingsManager(str(tmp_path / "foreign.json")))
    foreign.editor.fps_spin.setValue(9)
    adapter, request, spec = mutation(manager)
    preview = adapter.preview(request, spec)
    result = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token), spec
    )
    assert result.status is ActionStatus.APPLIED
    assert closed.editor.fps_spin.value() == 6 and foreign.editor.fps_spin.value() == 9
    closed.show()
    assert closed.editor.fps_spin.value() == 8
    assert not closed.editor.has_unsaved_changes
    closed.reject()
    foreign.reject()


def test_projection_registry_does_not_retain_ports_and_rechecks_reentrant_lifetime():
    registry = SettingsProjectionRegistry()
    manager = object()
    calls = []

    class Port:
        active = True

        def __init__(self):
            self.manager = manager

        def is_active(self):
            return self.active

        def prepare(self, patch):
            calls.append("prepare")

        def sync(self, patch):
            self.active = False
            return {"projected_keys": ["x"]}

    port = Port()
    registry.register(port)
    registry.prepare(manager, {})
    assert calls == ["prepare"]
    assert registry.notify(manager, {}) == []
    reference = weakref.ref(port)
    del port
    gc.collect()
    assert reference() is None
    assert registry.notify(manager, {}) == []


def test_reentrant_native_save_updates_observed_current_and_never_replays_old_receipt(
    qtbot, manager
):
    first = dialog(qtbot, manager)
    second = dialog(qtbot, manager)

    def native_save(value):
        if value == 8:
            first.capture_settings.set_fps(12)

    first.capture_settings.fps_changed.connect(native_save)
    from types import SimpleNamespace
    from gui.agent_setting_bindings import prepare_commit, sync_committed
    from screen_selector.capture.settings.capture_settings_editor import (
        CaptureSettingsEditorWidget,
    )
    from screen_selector.capture.settings.agent_bindings import bind_capture

    main_editor = CaptureSettingsEditorWidget(
        CaptureSettings(settings_manager=manager), settings_manager=manager
    )
    qtbot.addWidget(main_editor)
    host = SimpleNamespace(
        settings_manager=manager,
        _agent_setting_bindings={
            str(i): binding for i, binding in enumerate(bind_capture(main_editor))
        },
    )
    host.prepare_agent_settings_commit = lambda patch: prepare_commit(host, patch)
    host.notify_agent_settings_committed = lambda patch: (
        sync_committed(host, patch),
        {"applied": "not_verified"},
    )[1]
    adapter, request, spec = mutation(manager)
    adapter.host_main_window = host
    preview = adapter.preview(request, spec)
    result = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token), spec
    )
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["after"] == 8
    assert result.output_payload["current"]["current"] == 12
    assert first.editor.fps_spin.value() == second.editor.fps_spin.value() == 12
    assert manager.get_setting("capture.fps") == 12
    assert main_editor.fps_spin.value() == 12
    main_editor.apply_settings()
    assert manager.get_setting("capture.fps") == 12
    assert not any(
        "capture.fps" in row["projected_keys"]
        for row in result.output_payload["owner_projections"]
    )
    first.reject()
    second.reject()


def test_unrelated_corrupt_timeline_store_does_not_block_central_fps(
    qtbot, manager, tmp_path
):
    window = dialog(qtbot, manager)
    (tmp_path / "timeline.json").write_text("not-json", encoding="utf-8")
    adapter, request, spec = mutation(manager)
    preview = adapter.preview(request, spec)
    result = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token), spec
    )
    assert (
        preview.status is ActionStatus.PREVIEW and result.status is ActionStatus.APPLIED
    )
    assert window.editor.fps_spin.value() == window.capture_settings.fps == 8
    window.reject()
