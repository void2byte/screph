import logging
import os

import pytest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import logging_config
from gui.logging_settings_tab import LoggingSettingsTab
import settings_modules.settings_manager as settings_manager_module
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import cleanup_translation_manager, get_translation_manager
from utils.crash_reporting import DiagnosticsBundleEntry
from utils.diagnostics_upload import DiagnosticsUploadResult


pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture(autouse=True)
def _isolate_settings_manager(monkeypatch, tmp_path):
    """Keep singleton-backed settings writes inside this test's temp directory."""

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        settings_manager_module,
        "DEFAULT_SETTINGS_PATH",
        os.fspath(tmp_path / "settings.json"),
    )
    monkeypatch.setattr(SettingsManager, "_instance", None)
    yield
    cleanup_translation_manager()


def test_logging_settings_tab_exposes_general_and_crash_controls(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    tab = LoggingSettingsTab(settings_manager)
    tab.auto_apply_check.setChecked(False)

    root_idx = tab.root_level_combo.findData("WARNING")
    if root_idx >= 0:
        tab.root_level_combo.setCurrentIndex(root_idx)
    tab.log_to_file_checkbox.setChecked(True)
    tab.console_enabled_checkbox.setChecked(True)
    tab.crash_enabled_checkbox.setChecked(False)
    tab.native_crash_checkbox.setChecked(False)
    tab.startup_prompt_checkbox.setChecked(False)
    tab.keep_reports_spin.setValue(7)
    tab._flag_checks["SEQUENCE_LOGGING"].setChecked(True)

    payload = tab.get_config()

    assert payload["general"]["ROOT_LOG_LEVEL"] == "WARNING"
    assert payload["general"]["LOG_TO_FILE"] is True
    assert payload["general"]["CONSOLE_ENABLED"] is True
    assert tab.console_enabled_checkbox.objectName() == "logging_console_enabled_checkbox"
    assert payload["crash_reports"]["enabled"] is False
    assert payload["crash_reports"]["native_enabled"] is False
    assert payload["crash_reports"]["offer_send_on_startup"] is False
    assert payload["crash_reports"]["keep_reports"] == 7
    assert payload["module"]["SEQUENCE_LOGGING"] is True
    assert tab._flag_labels["SEQUENCE_LOGGING"].text() == (
        "Логи последовательностей"
    )
    assert tab._flag_checks["CANVAS_LOGGING"].isChecked() is False
    assert tab.flags_tree.topLevelItemCount() == 5
    screen_selector_group = tab._flag_group_items["screen_selector"]
    assert screen_selector_group.isExpanded() is True
    assert screen_selector_group.childCount() == 5
    assert tab.sections_splitter.orientation() == Qt.Orientation.Vertical
    assert tab.sections_splitter.widget(0) is tab.general_group
    assert tab.sections_splitter.widget(1) is tab.crash_group
    assert tab.sections_splitter.widget(2) is tab.flags_group
    assert tab.sections_splitter.widget(3) is tab.level_group
    tab.resize(1000, 900)
    tab.show()
    QApplication.processEvents()
    sizes_before = tab.sections_splitter.sizes()
    tab.sections_splitter.moveSplitter(sizes_before[0] + 40, 1)
    QApplication.processEvents()
    assert tab.sections_splitter.sizes() != sizes_before
    assert tab.crash_hint_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.crash_status_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.bundle_preview_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.status_label.textFormat() == Qt.TextFormat.PlainText


@pytest.mark.parametrize("auth_mode", ["account", "guest", "no_manager"])
def test_logging_settings_tab_uploads_diagnostics_without_requiring_auth(monkeypatch, tmp_path, qtbot, auth_mode):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    tab = LoggingSettingsTab(settings_manager)
    qtbot.addWidget(tab)
    tab.auto_apply_check.setChecked(False)
    tab.report_note_edit.setText("lang crash")

    class FakeAuthManager:
        def get_access_token(self):
            return "token-123" if auth_mode == "account" else ""

    captured = {}

    def fake_upload(token, *, note, source, bundle_path=None):
        captured["token"] = token
        captured["note"] = note
        captured["source"] = source
        captured["bundle_path"] = bundle_path
        return DiagnosticsUploadResult(
            ok=True,
            message="Diagnostics report uploaded",
            report_id=77,
        )

    monkeypatch.setattr("gui.logging_settings_tab.upload_diagnostics_bundle", fake_upload)
    monkeypatch.setattr(
        "gui.logging_settings_tab.get_latest_saved_crash_report",
        lambda: None,
    )
    tab._get_auth_manager = lambda: None if auth_mode == "no_manager" else FakeAuthManager()

    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.send_diagnostics_btn.isEnabled())

    assert captured["token"] == ("token-123" if auth_mode == "account" else "")
    assert captured["note"] == "lang crash"
    assert captured["source"] == "logging_settings_tab"
    assert captured["bundle_path"] is None
    assert "D-77" in tab.status_label.text()
    assert tab.report_note_edit.text() == ""


def test_logging_settings_tab_shows_bundle_preview(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    monkeypatch.setattr(
        "gui.logging_settings_tab.get_latest_saved_crash_report",
        lambda: None,
    )
    monkeypatch.setattr(
        "gui.logging_settings_tab.get_diagnostics_manifest",
        lambda: [
            DiagnosticsBundleEntry(
                source_path=str(tmp_path / "session.json"),
                archive_path="current_session/session.json",
                size_bytes=120,
            ),
            DiagnosticsBundleEntry(
                source_path=str(tmp_path / "app.log"),
                archive_path="logs/app.log",
                size_bytes=2048,
            ),
        ],
    )

    tab = LoggingSettingsTab(settings_manager)
    preview_text = tab.bundle_preview_text.toPlainText()

    assert "diagnostics session" in preview_text
    assert "current_session/session.json" in preview_text
    assert "logs/app.log" in preview_text
    assert "2" in preview_text


def test_logging_settings_tab_prefers_saved_crash_report_for_preview(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    saved_report = type(
        "SavedReport",
        (),
        {
            "report_dir": tmp_path / "logs" / "crash_reports" / "saved_session",
            "session_id": "saved_session",
        },
    )()

    monkeypatch.setattr(
        "gui.logging_settings_tab.get_latest_saved_crash_report",
        lambda: saved_report,
    )
    monkeypatch.setattr(
        "gui.logging_settings_tab.get_diagnostics_manifest_for_report",
        lambda report_dir: [
            DiagnosticsBundleEntry(
                source_path=str(tmp_path / "session.json"),
                archive_path="saved_session/session.json",
                size_bytes=256,
            )
        ],
    )

    tab = LoggingSettingsTab(settings_manager)
    preview_text = tab.bundle_preview_text.toPlainText()

    assert "saved_session/session.json" in preview_text


def test_logging_settings_tab_applies_without_editable_logging_config_file(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    tab = LoggingSettingsTab(settings_manager)
    tab.auto_apply_check.setChecked(False)
    tab.log_to_file_checkbox.setChecked(True)
    tab.console_enabled_checkbox.setChecked(True)
    tab.native_crash_checkbox.setChecked(False)
    tab._flag_checks["SEQUENCE_LOGGING"].setChecked(False)
    monkeypatch.setattr(logging_config, "SEQUENCE_LOGGING", True)
    sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")
    monkeypatch.setattr(sequence_logger, "disabled", False)

    monkeypatch.setattr(tab, "_module_file_path", lambda: None)

    tab._apply_from_controls()

    assert "settings.json" in tab.status_label.text()
    manager = SettingsManager.instance()
    assert manager.get_setting("logging.module_flags.CORE_LOGGING", None) is not None
    assert manager.get_setting("logging.crash_reports.native_enabled", None) is False
    assert manager.get_setting("logging.to_file", None) is True
    assert manager.get_setting("logging.console_enabled", None) is True
    assert (
        manager.get_setting(
            "logging.module_flags.SEQUENCE_LOGGING",
            None,
        )
        is False
    )
    assert logging_config.SEQUENCE_LOGGING is False
    assert sequence_logger.disabled is True
