"""The tray/logging tour returns presentation state and reports settings honestly."""
import json

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit,
                              QListWidget, QListWidgetItem, QScrollArea,
                              QStackedWidget, QVBoxLayout, QWidget)
from shiboken6 import isValid

from screph_character.demos.robot_demo_state import DemoUiState


@pytest.fixture
def host(qtbot, request):
    window = QWidget()

    def close_live_host():
        # The deletion regression retains this wrapper for evidence. Own teardown
        # explicitly so pytest-qt never closes an already destroyed C++ window.
        if isValid(window):
            window.close()
        if isValid(window):
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    request.addfinalizer(close_live_host)
    screen = window.screen().availableGeometry()
    window.setGeometry(screen.x() + 40, screen.y() + 40,
                       min(640, screen.width() - 80), min(500, screen.height() - 80))
    layout = QHBoxLayout(window)
    window.nav_list = QListWidget(window)
    window.nav_list.setMaximumWidth(180)
    # Retain Python-created item wrappers through Qt owner teardown.
    window.rows = [QListWidgetItem(f"Page {i}", window.nav_list) for i in range(35)]
    window.pages = QStackedWidget(window)
    layout.addWidget(window.nav_list)
    layout.addWidget(window.pages)
    initial = QWidget(window.pages)
    window.pages.addWidget(initial)
    initial_layout = QVBoxLayout(initial)
    window.initial_scroll = QScrollArea(initial)
    initial_layout.addWidget(window.initial_scroll)
    content = QWidget()
    content.resize(1200, 1500)
    window.original_edit = QLineEdit(content)
    window.original_edit.setGeometry(20, 20, 200, 30)
    window.initial_scroll.setWidget(content)
    window.nav_list.currentRowChanged.connect(
        lambda row: window.pages.setCurrentIndex(row)
        if 0 <= row < window.pages.count() else None)
    window.nav_list.setCurrentRow(0)
    window.show()
    window.activateWindow()
    window.original_edit.setFocus()
    qtbot.waitUntil(lambda: window.original_edit.hasFocus())
    window.initial_scroll.verticalScrollBar().setValue(170)
    window.initial_scroll.horizontalScrollBar().setValue(60)
    window.nav_list.verticalScrollBar().setValue(90)
    return window


def make_page(host, attr):
    page = QWidget(host.pages)
    setattr(host, attr, page)
    layout = QVBoxLayout(page)
    page.scroll = QScrollArea(page)
    layout.addWidget(page.scroll)
    content = QWidget()
    controls = QVBoxLayout(content)
    if attr == "tray_app_tab":
        page.autostart_checkbox = QCheckBox(content)
        page.autostart_checkbox.setChecked(True)
        page.save_dir_edit = QLineEdit("C:/Pictures", content)
        controls.addWidget(page.autostart_checkbox)
        controls.addWidget(page.save_dir_edit)
    else:
        page.root_level_combo = QComboBox(content)
        page.root_level_combo.addItem("Information", "INFO")
        page.root_level_combo.addItem("Debug", "DEBUG")
        page.log_to_file_checkbox = QCheckBox(content)
        page.log_to_file_checkbox.setChecked(True)
        page.console_enabled_checkbox = QCheckBox(content)
        controls.addWidget(page.root_level_combo)
        controls.addWidget(page.log_to_file_checkbox)
        controls.addWidget(page.console_enabled_checkbox)
    spacer = QWidget(content)
    spacer.setMinimumSize(900, 1300)
    controls.addWidget(spacer)
    page.scroll.setWidget(content)
    host.pages.addWidget(page)
    return page


def test_restores_window_navigation_owned_focus_and_existing_scrolls(host, qtbot):
    state = DemoUiState(host)
    before = state.evidence()["before"]
    assert before["focus"] == "host.original_edit"
    assert before["scroll_positions"]["host.initial_scroll.verticalScrollBar"] == 170
    tray = make_page(host, "tray_app_tab")
    host.nav_list.setCurrentRow(1)
    state.watch_page("tray_app_tab", tray)
    host.move(130, 140)
    host.resize(950, 620)
    tray.save_dir_edit.setFocus()
    host.initial_scroll.verticalScrollBar().setValue(310)
    host.nav_list.scrollToItem(host.rows[30])
    assert host.nav_list.currentRow() == 1

    assert state.restore() == []
    qtbot.waitUntil(lambda: host.original_edit.hasFocus())
    report = state.evidence()
    assert host.nav_list.currentRow() == 0
    assert report["restored"]
    assert report["before"] == report["after"]
    assert report["differences"] == []
    assert report["restoration_errors"] == []
    assert not report["settings_changed"]
    assert json.loads(json.dumps(report)) == report
    assert state.restore() == []


def test_first_lazy_page_baseline_is_kept_and_existing_pages_are_watched(host, qtbot):
    tray = make_page(host, "tray_app_tab")
    state = DemoUiState(host)
    original = state.evidence()["before"]["settings"]
    assert original == {"host.tray_app_tab.autostart_checkbox": True,
                        "host.tray_app_tab.save_dir_edit": "C:/Pictures"}
    logging = make_page(host, "logging_settings_tab")
    host.nav_list.setCurrentRow(2)
    qtbot.waitUntil(lambda: logging.scroll.verticalScrollBar().maximum() > 100)
    logging.scroll.verticalScrollBar().setValue(53)
    state.watch_page("logging_settings_tab", logging)
    logging.scroll.verticalScrollBar().setValue(99)
    logging.root_level_combo.setCurrentIndex(1)
    state.watch_page("logging_settings_tab", logging)

    report = state.evidence()
    assert report["before"]["settings"]["host.logging_settings_tab.root_level_combo"] == "INFO"
    path = "host.logging_settings_tab.scroll.verticalScrollBar"
    assert report["before"]["scroll_positions"][path] == 53
    assert report["after"]["scroll_positions"][path] == 99
    state.restore()
    assert logging.scroll.verticalScrollBar().value() == 53
    assert logging.root_level_combo.currentData() == "DEBUG"


def test_settings_changes_are_reported_without_overwriting_them(host):
    tray = make_page(host, "tray_app_tab")
    logging = make_page(host, "logging_settings_tab")
    state = DemoUiState(host)
    tray.autostart_checkbox.setChecked(False)
    tray.save_dir_edit.setText("D:/Other")
    logging.root_level_combo.setCurrentIndex(1)
    logging.log_to_file_checkbox.setChecked(False)
    logging.console_enabled_checkbox.setChecked(True)
    state.restore()
    report = state.evidence()
    assert report["settings_changed"]
    assert report["after"]["settings"] == {
        "host.tray_app_tab.autostart_checkbox": False,
        "host.tray_app_tab.save_dir_edit": "D:/Other",
        "host.logging_settings_tab.root_level_combo": "DEBUG",
        "host.logging_settings_tab.log_to_file_checkbox": False,
        "host.logging_settings_tab.console_enabled_checkbox": True,
    }
    changed = {item["path"] for item in report["differences"]}
    assert all("settings." + path in changed for path in report["after"]["settings"])
    assert report["restoration_errors"] == []


def test_internal_combo_popup_is_excluded_from_persistent_scroll_state(host):
    logging = make_page(host, "logging_settings_tab")
    popup_view = logging.root_level_combo.view()
    assert popup_view.window() is not host.window()
    state = DemoUiState(host)
    scrolls = state.evidence()["before"]["scroll_positions"]
    assert "host.logging_settings_tab.scroll.verticalScrollBar" in scrolls
    assert all("QComboBoxListView" not in path for path in scrolls)
    assert state.restore() == []
    assert state.evidence()["restoration_errors"] == []


def test_evidence_reads_changes_after_restore_instead_of_claiming_success(host):
    state = DemoUiState(host)
    state.restore()
    host.initial_scroll.verticalScrollBar().setValue(333)
    report = state.evidence()
    assert report["before"]["scroll_positions"]["host.initial_scroll.verticalScrollBar"] == 170
    assert report["after"]["scroll_positions"]["host.initial_scroll.verticalScrollBar"] == 333
    assert {"path": "scroll_positions.host.initial_scroll.verticalScrollBar",
            "before": 170, "after": 333} in report["differences"]
    assert not report["settings_changed"]


def test_settings_evidence_resolves_current_control_attributes(host):
    tray = make_page(host, "tray_app_tab")
    state = DemoUiState(host)
    original = tray.save_dir_edit
    tray.save_dir_edit = QLineEdit("D:/Replacement", tray)
    assert isValid(original) and host.isAncestorOf(original)
    state.restore()
    report = state.evidence()
    assert report["settings_changed"]
    assert report["after"]["settings"]["host.tray_app_tab.save_dir_edit"] == "D:/Replacement"
    assert any("save_dir_edit" in error and "replaced" in error
               for error in report["restoration_errors"])


def test_restores_the_initial_window_state(host, qtbot):
    state = DemoUiState(host)
    initial_state = host.windowState()
    host.setWindowState(Qt.WindowState.WindowMinimized)
    assert host.windowState() != initial_state
    state.restore()
    qtbot.waitUntil(lambda: host.windowState() == initial_state)
    assert state.evidence()["after"]["window"]["window_state"] == initial_state.value


def test_deleted_page_is_reported_after_deferred_cleanup(host):
    tray = make_page(host, "tray_app_tab")
    state = DemoUiState(host)
    tray.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(tray)
    errors = state.restore()
    assert any("host.tray_app_tab.scroll" in error for error in errors)
    report = state.evidence()
    assert report["settings_changed"]
    assert report["after"]["settings"]["host.tray_app_tab.autostart_checkbox"] is None
    assert any("autostart_checkbox" in error for error in report["restoration_errors"])
    assert report == state.evidence()
    json.dumps(report)


def test_reparented_page_scrolls_are_not_mutated_and_a_replacement_is_rejected(host, qtbot):
    tray = make_page(host, "tray_app_tab")
    state = DemoUiState(host)
    outside = QWidget()
    qtbot.addWidget(outside)
    tray.setParent(outside)
    # A separate parent must not receive restoration writes from the demo host.
    bar = tray.scroll.verticalScrollBar()
    bar.setRange(0, 200)
    bar.setValue(77)
    replacement = make_page(host, "tray_app_tab")
    with pytest.raises(ValueError, match="replaced"):
        state.watch_page("tray_app_tab", replacement)
    state.restore()
    assert bar.value() == 77
    report = state.evidence()
    assert report["restoration_errors"]
    assert report["after"]["settings"]["host.tray_app_tab.save_dir_edit"] == "C:/Pictures"
    assert replacement.save_dir_edit.text() == "C:/Pictures"


def test_deleted_host_can_produce_cleanup_evidence(host):
    state = DemoUiState(host)
    host.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(host)
    assert state.restore()
    report = state.evidence()
    assert report["after"]["window"] is None
    assert report["after"]["navigation_row"] is None
    assert report["restoration_errors"]
    json.dumps(report)
