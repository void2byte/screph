"""Diagnostics upload must not block or retain its requesting settings widget."""

from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

import gui.logging_settings_tab as logging_tab
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import cleanup_translation_manager, get_translation_manager
from utils.diagnostics_upload import DiagnosticsUploadResult, UploadedReport


@pytest.fixture
def tab(monkeypatch, tmp_path, qtbot):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(SettingsManager, "_instance", None)
    cleanup_translation_manager()
    manager = SettingsManager(str(tmp_path / "settings.json"))
    get_translation_manager(manager)
    monkeypatch.setattr(logging_tab, "get_latest_saved_crash_report", lambda: None)
    monkeypatch.setattr(logging_tab.LoggingSettingsTab, "_refresh_crash_status", lambda self: None)
    monkeypatch.setattr(logging_tab.LoggingSettingsTab, "_get_auth_manager", lambda self: None)

    def forbidden_network(*args, **kwargs):
        raise AssertionError("Test must provide a fake uploader")

    monkeypatch.setattr(logging_tab, "upload_diagnostics_bundle", forbidden_network)
    owner = QWidget()
    qtbot.addWidget(owner)
    widget = logging_tab.LoggingSettingsTab(manager, parent=owner)
    yield widget
    cleanup_translation_manager()


def test_slow_upload_keeps_gui_responsive_and_preserves_exact_receipt(tab, monkeypatch, qtbot, tmp_path):
    started, release = Event(), Event()
    calls, receipts, ticks = [], [], []
    gui_thread = get_ident()
    saved = SimpleNamespace(report_dir=tmp_path / "selected-report")
    monkeypatch.setattr(logging_tab, "get_latest_saved_crash_report", lambda: saved)
    monkeypatch.setattr(logging_tab, "build_diagnostics_bundle_for_report", lambda path: path / "bundle.zip")
    monkeypatch.setattr(logging_tab, "remember_prompted_saved_crash_report",
                        lambda manager, report: receipts.append((report, get_ident())))

    def upload(token, **kwargs):
        calls.append((get_ident(), kwargs))
        started.set()
        assert release.wait(5)
        return DiagnosticsUploadResult(True, "sent", report_id=77)

    monkeypatch.setattr(logging_tab, "upload_diagnostics_bundle", upload)
    tab.report_note_edit.setText("submitted note")
    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    worker = tab._diagnostics_thread
    try:
        qtbot.waitUntil(started.is_set)
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        assert not tab.send_diagnostics_btn.isEnabled()
        assert not tab.export_diagnostics_btn.isEnabled()
        assert not tab.report_note_edit.isEnabled()
        tab._send_diagnostics_bundle()
        assert len(calls) == 1 and calls[0][0] != gui_thread
        assert calls[0][1]["note"] == "submitted note"
        monkeypatch.setattr(logging_tab, "get_latest_saved_crash_report", lambda: None)
        tab.report_note_edit.setText("new programmatic draft")
        release.set()
        qtbot.waitUntil(lambda: tab.send_diagnostics_btn.isEnabled())
        assert "D-77" in tab.status_label.text()
        assert receipts == [(saved, gui_thread)]
        assert tab.report_note_edit.text() == "new programmatic draft"
        assert tab.export_diagnostics_btn.isEnabled()
    finally:
        release.set()
        worker.join(2)
        assert not worker.is_alive()


@pytest.mark.parametrize("failure", ["result", "exception", "start"])
def test_upload_failure_restores_controls_and_allows_retry(tab, monkeypatch, qtbot, failure):
    def upload(*args, **kwargs):
        if failure == "exception":
            raise OSError("mock failure")
        return DiagnosticsUploadResult(False, "mock failure")

    monkeypatch.setattr(logging_tab, "upload_diagnostics_bundle", upload)
    original_thread = logging_tab.Thread
    if failure == "start":
        class CannotStart:
            def __init__(self, **kwargs):
                pass

            def start(self):
                raise RuntimeError("mock failure")

        monkeypatch.setattr(logging_tab, "Thread", CannotStart)
    tab.report_note_edit.setText("keep on failure")
    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.send_diagnostics_btn.isEnabled())
    assert "mock failure" in tab.status_label.text()
    assert tab.report_note_edit.text() == "keep on failure"
    assert tab.report_note_edit.isEnabled() and tab.export_diagnostics_btn.isEnabled()
    monkeypatch.setattr(logging_tab, "Thread", original_thread)
    monkeypatch.setattr(logging_tab, "upload_diagnostics_bundle",
                        lambda *args, **kwargs: DiagnosticsUploadResult(True, "retry", report_id=88))
    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab.send_diagnostics_btn.isEnabled())
    assert "D-88" in tab.status_label.text()
    assert tab.report_note_edit.text() == ""


@pytest.mark.parametrize("phase", ["prepare", "upload"])
def test_destroyed_owner_cancels_pending_work_and_ignores_late_completion(tab, monkeypatch, qtbot, tmp_path, phase):
    started, release = Event(), Event()
    uploads, receipts = [], []
    saved = SimpleNamespace(report_dir=tmp_path / "saved")
    monkeypatch.setattr(logging_tab, "get_latest_saved_crash_report", lambda: saved)
    monkeypatch.setattr(logging_tab, "remember_prompted_saved_crash_report",
                        lambda *args: receipts.append(args))

    def prepare(path):
        if phase == "prepare":
            started.set()
            assert release.wait(5)
        return path / "bundle.zip"

    def upload(*args, **kwargs):
        uploads.append(True)
        started.set()
        assert release.wait(5)
        return DiagnosticsUploadResult(True, "late", report_id=99)

    monkeypatch.setattr(logging_tab, "build_diagnostics_bundle_for_report", prepare)
    monkeypatch.setattr(logging_tab, "upload_diagnostics_bundle", upload)
    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    worker, queue, cancelled = tab._diagnostics_thread, tab._diagnostics_results, tab._diagnostics_cancelled
    try:
        qtbot.waitUntil(started.is_set)
        tab.deleteLater()
        qtbot.waitUntil(lambda: not isValid(tab))
        assert cancelled.is_set()
    finally:
        release.set()
        worker.join(2)
        assert not worker.is_alive()
    assert queue.empty() and receipts == []
    assert uploads == ([] if phase == "prepare" else [True])


NUMBER = UploadedReport(77, "a" * 64, "2026-01-01T00:00:00+00:00", "https://screph.com")


def test_report_with_a_known_number_is_neither_packed_nor_sent_again(tab, monkeypatch, qtbot, tmp_path):
    def forbidden_bundle(_path):
        raise AssertionError("A sent report needs no other bundle")

    monkeypatch.setattr(logging_tab, "get_latest_saved_crash_report",
                        lambda: SimpleNamespace(report_dir=tmp_path / "sent-report"))
    monkeypatch.setattr(logging_tab, "build_diagnostics_bundle_for_report", forbidden_bundle)
    monkeypatch.setattr(logging_tab, "remember_prompted_saved_crash_report", lambda *_: None)
    monkeypatch.setattr(logging_tab, "known_upload_result", lambda _path: DiagnosticsUploadResult(
        True, "before", report_id=77, uploaded=NUMBER, already_uploaded=True))
    tab.report_note_edit.setText("not sent yet")
    qtbot.mouseClick(tab.send_diagnostics_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "D-77" in tab.status_label.text())
    assert tab.send_diagnostics_btn.isEnabled() and tab.report_note_edit.text() == "not sent yet"


@pytest.mark.parametrize("available", [False, True])
def test_comment_and_number_go_to_a_message_only_where_the_chat_works(tab, monkeypatch, qtbot, available):
    prepared = []
    monkeypatch.setattr(logging_tab, "support_available", lambda _window: available)
    monkeypatch.setattr(logging_tab, "latest_uploaded_report", lambda: NUMBER)
    monkeypatch.setattr(logging_tab, "prepare_support_request",
                        lambda window, **values: prepared.append((window, values)))
    tab.window().show()
    assert tab.write_to_developer_btn.isVisible() is available
    if available:
        tab.report_note_edit.setText("Closed while recording")
        tab.write_to_developer_btn.click()
        assert prepared == [(tab.window(), {"text": "Closed while recording", "report": NUMBER})]
