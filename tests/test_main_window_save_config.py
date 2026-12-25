"""The MainWindow.save_config contract and the real boundary before an update."""

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject

from gui import app as app_module
from gui.main_window import MainWindow
from gui.update_flow import UpdateFlowStatus
from settings_core import stores
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def context(monkeypatch, tmp_path, qtbot):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", manager)
    window = MainWindow()
    qtbot.addWidget(window)
    page = window._page_widget_for_attr("training_execution_settings_tab")
    # Real settings page; loading it performs no training or network probe.
    page.get_config()
    assert not manager.is_dirty()

    controller = app_module.Application.__new__(app_module.Application)
    QObject.__init__(controller)
    controller.settings_manager = manager
    controller.main_window = window
    controller.tray_app = None
    controller._update_shutdown_in_progress = False
    controller._get_selector_main_window = lambda: None
    controller._get_update_dialog_parent = lambda: window
    controller._begin_codegen_shutdown_for_update = Mock(
        side_effect=AssertionError("A rejected save must not stop Codegen")
    )
    controller._finish_update_installation_flow = Mock(
        side_effect=AssertionError("A rejected save must not close windows")
    )
    scheduler = Mock(side_effect=AssertionError("Never launch an updater in this test"))
    monkeypatch.setattr(app_module, "launch_update_manager", scheduler)
    warnings = []
    monkeypatch.setattr(app_module.notifications, "warning", lambda *a, **kw: warnings.append(a))
    # Persistence diagnostics are retained, but do not open asynchronous dialogs.
    monkeypatch.setattr(
        "settings_modules.settings_manager.report_settings_persistence_failure",
        lambda **_kwargs: None,
    )
    return SimpleNamespace(manager=manager, window=window, page=page,
                           controller=controller, scheduler=scheduler, warnings=warnings)


def _reject_publication(monkeypatch, manager):
    real_replace = stores.os.replace
    target = os.path.normcase(os.path.abspath(manager.settings_path))
    attempts = []

    def replace(source, destination):
        if os.path.normcase(os.path.abspath(destination)) == target:
            attempts.append(Path(source).read_bytes())
            raise PermissionError("test: settings destination is not writable")
        return real_replace(source, destination)

    monkeypatch.setattr(stores.os, "replace", replace)
    return attempts


def _assert_update_blocked(ctx):
    result = ctx.controller.start_update_installation_flow(confirm=False)
    assert result.status is UpdateFlowStatus.BLOCKED
    assert result.started is False
    assert ctx.warnings
    assert ctx.controller._update_shutdown_in_progress is False
    ctx.controller._begin_codegen_shutdown_for_update.assert_not_called()
    ctx.controller._finish_update_installation_flow.assert_not_called()
    ctx.scheduler.assert_not_called()


@pytest.mark.parametrize("entry", ["save", "update"])
def test_real_page_write_error_is_not_success_even_when_manager_is_clean(
    context, monkeypatch, caplog, entry
):
    ctx = context
    path = Path(ctx.manager.settings_path)
    previous_bytes = path.read_bytes()
    previous_state = copy.deepcopy(ctx.manager.settings)
    previous_saved = copy.deepcopy(ctx.manager._last_saved_snapshot)
    previous_files = {p.name for p in path.parent.iterdir()}
    draft = "http://127.0.0.1:18265"
    ctx.page.dashboard_edit.setText(draft)
    assert ctx.manager.get_setting("training.execution.ray.dashboard_url") != draft
    assert not ctx.manager.is_dirty()
    # An unchanged value is published only when the file is not the revision
    # this manager last saw; otherwise that write is skipped as redundant and
    # the first rejected publication would be the changed field.
    stamp = path.stat().st_mtime_ns + 3_000_000_000
    os.utime(path, ns=(stamp, stamp))
    caplog.clear()
    with monkeypatch.context() as fault:
        attempts = _reject_publication(fault, ctx.manager)
        if entry == "save":
            assert ctx.window.save_config() is False
        else:
            _assert_update_blocked(ctx)
    assert attempts  # The real JsonSettingsStore wrote a real temporary JSON.
    assert not ctx.manager.is_dirty()  # First persisted key was unchanged.
    assert ctx.manager.settings == previous_state
    assert ctx.manager._last_saved_snapshot == previous_saved
    assert path.read_bytes() == previous_bytes
    assert {p.name for p in path.parent.iterdir()} == previous_files
    assert ctx.page.dashboard_edit.text() == draft
    assert ctx.window._page_widget_for_attr("training_execution_settings_tab", create=False) is ctx.page
    assert ctx.window.status_bar.currentMessage() != ctx.window.tr("Настройки сохранены")
    assert any("Error while saving settings" in r.message for r in caplog.records)
    assert not any(r.name == "gui.main_window" and r.message == "Settings saved" for r in caplog.records)
    # Retry keeps the user's form and publishes the pending field successfully.
    assert ctx.window.save_config() is True
    assert json.loads(path.read_text(encoding="utf-8"))["training"]["execution"]["ray"]["dashboard_url"] == draft
    assert not ctx.manager.is_dirty()
    assert ctx.controller._save_application_settings_for_update() is True


def test_rejected_write_of_an_edited_page_field_stays_unsaved_until_retry(context, monkeypatch):
    ctx = context
    path = Path(ctx.manager.settings_path)
    previous_bytes = path.read_bytes()
    draft = "http://127.0.0.1:18266"
    ctx.page.dashboard_edit.setText(draft)
    with monkeypatch.context() as fault:
        attempts = _reject_publication(fault, ctx.manager)
        assert ctx.window.save_config() is False
    # Unchanged fields are not rewritten: the rejected publication is the edit.
    assert attempts and path.read_bytes() == previous_bytes
    assert ctx.manager.is_dirty()  # active for this session only
    assert ctx.page.dashboard_edit.text() == draft
    assert ctx.window.status_bar.currentMessage() != ctx.window.tr("Настройки сохранены")
    assert ctx.window.save_config() is True
    assert json.loads(path.read_text(encoding="utf-8"))["training"]["execution"]["ray"]["dashboard_url"] == draft
    assert not ctx.manager.is_dirty()


def test_direct_settings_failure_keeps_unsaved_state_for_retry(context, monkeypatch):
    ctx = context
    path = Path(ctx.manager.settings_path)
    previous_bytes = path.read_bytes()
    previous_saved = copy.deepcopy(ctx.manager._last_saved_snapshot)
    original = ctx.manager.get_setting("main.startup_surface", expected_type=str)
    replacement = "settings" if original != "settings" else "workspace"
    with monkeypatch.context() as fault:
        _reject_publication(fault, ctx.manager)
        assert ctx.manager.set_setting("main.startup_surface", replacement) is False
        # No page is allowed to mask the direct SettingsManager failure here.
        fault.setattr(ctx.window, "_page_widget_for_attr", lambda *_a, **_kw: None)
        assert ctx.window.save_config() is False
        assert path.read_bytes() == previous_bytes
        assert ctx.manager._last_saved_snapshot == previous_saved
        assert ctx.manager.is_dirty()
        assert ctx.manager.get_setting("main.startup_surface", expected_type=str) == replacement
    assert ctx.window.save_config() is True
    assert not ctx.manager.is_dirty()
    assert json.loads(path.read_text(encoding="utf-8"))["main"]["startup_surface"] == replacement


def test_success_has_explicit_true_after_disk_roundtrip(context):
    ctx = context
    ctx.page.dashboard_edit.setText("http://127.0.0.1:8266")
    assert ctx.window.save_config() is True
    saved = json.loads(Path(ctx.manager.settings_path).read_text(encoding="utf-8"))
    assert saved["training"]["execution"]["ray"]["dashboard_url"] == "http://127.0.0.1:8266"
    assert ctx.manager.settings == ctx.manager._last_saved_snapshot
    assert ctx.window.status_bar.currentMessage() == ctx.window.tr("Настройки сохранены")
    assert ctx.controller._save_application_settings_for_update() is True
    ctx.scheduler.assert_not_called()


@pytest.mark.parametrize("result", [None, False, 1])
def test_update_requires_exact_success_not_legacy_none(context, monkeypatch, result):
    monkeypatch.setattr(context.window, "save_config", lambda: result)
    _assert_update_blocked(context)


@pytest.mark.parametrize("entry", ["window", "update-without-window"])
@pytest.mark.parametrize("fault_kind", ["false", "exception"])
def test_flush_failure_cannot_be_hidden_by_clean_state(context, monkeypatch, entry, fault_kind):
    ctx = context
    def flush():
        if fault_kind == "exception":
            raise OSError("test: flush failed")
        return False
    monkeypatch.setattr(ctx.manager, "flush_pending_save", flush)
    assert not ctx.manager.is_dirty()
    if entry == "window":
        assert ctx.window.save_config() is False
        assert ctx.window.status_bar.currentMessage() != ctx.window.tr("Настройки сохранены")
    else:
        ctx.controller.main_window = None
        _assert_update_blocked(ctx)


def test_no_window_clean_flush_is_a_valid_update_gate(context):
    context.controller.main_window = None
    assert context.controller._save_application_settings_for_update() is True
