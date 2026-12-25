"""The in-window setup tour only changes reversible presentation state."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget, QLineEdit, QListWidget, QMainWindow, QTabWidget, QToolButton,
    QWidget,
)

from application_test_lab.live_navigation import LiveSetupNavigation


def _windows(qtbot):
    main = QMainWindow()
    selector = QMainWindow()
    qtbot.addWidget(main)
    qtbot.addWidget(selector)
    main.nav_list = QListWidget(main)
    main.setCentralWidget(main.nav_list)
    attrs = (
        "runtime_dependencies_tab", "account_page", "llm_settings_tab",
        "yolo_models_tab", "ide_interaction_tab", "voice_recognition_tab",
        "cv_settings_tab",
    )
    main._page_specs = [{"attr": attr} for attr in attrs]
    main._nav_items = []
    for index, attr in enumerate(attrs):
        main.nav_list.addItem(attr)
        main._nav_items.append((main.nav_list.item(index), index))
    main.nav_list.setCurrentRow(2)
    main._page_widget_for_attr = lambda attr: None

    selector.active_canvas_view = QWidget(selector)
    selector.setCentralWidget(selector.active_canvas_view)
    selector.capture_tabs = QTabWidget(selector)
    selector.capture_tabs.addTab(QWidget(), "first")
    selector.cv_panel_scroll = QWidget()
    selector.capture_tabs.addTab(selector.cv_panel_scroll, "CV")
    selector.capture_dock = QDockWidget(selector)
    selector.capture_dock.setObjectName("captureDock")
    selector.capture_dock.setWidget(selector.capture_tabs)
    selector.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, selector.capture_dock)
    selector.capture_tabs.setCurrentIndex(0)
    main.show()
    selector.show()
    return main, selector


def test_preflight_does_not_create_pages_and_blocks_active_text_edit(qtbot):
    main, selector = _windows(qtbot)
    created = []
    main._page_widget_for_attr = lambda attr: created.append(attr)
    assert LiveSetupNavigation.availability(selector, main) == (True, "")
    assert created == []
    edit = QLineEdit(selector.active_canvas_view)
    edit.show()
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)
    edit.setModified(True)
    ok, reason = LiveSetupNavigation.availability(selector, main)
    assert not ok and "редактирование" in reason
    assert created == []


def test_navigation_restores_existing_windows_tabs_and_focus(qtbot):
    main, selector = _windows(qtbot)
    focus = selector.active_canvas_view
    focus.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    focus.setFocus()
    qtbot.waitUntil(focus.hasFocus)
    original_geometry = selector.saveGeometry()
    original_state = selector.saveState()
    deferred = []
    ex = SimpleNamespace(
        selector=selector,
        context=SimpleNamespace(application=SimpleNamespace(main_window=main)),
        defer=deferred.append,
        set_host=lambda _window: None,
    )
    navigation = LiveSetupNavigation(ex)
    assert deferred == [navigation.close]
    changes = []
    selector.capture_tabs.currentChanged.connect(changes.append)
    navigation._select_capture_page(selector.cv_panel_scroll)
    assert selector.capture_tabs.currentWidget() is selector.cv_panel_scroll
    assert changes == []
    main.nav_list.setCurrentRow(4)
    selector.capture_dock.hide()
    selector.resize(800, 600)
    navigation.close()
    navigation.close()
    assert selector.capture_tabs.currentIndex() == 0
    assert main.nav_list.currentRow() == 2
    assert selector.capture_dock.isVisible()
    assert selector.saveGeometry() == original_geometry
    assert selector.saveState() == original_state
    assert focus.hasFocus()


def test_cv_work_uses_current_canvas_without_project_load(qtbot, monkeypatch):
    main, selector = _windows(qtbot)
    ex = SimpleNamespace(
        selector=selector,
        context=SimpleNamespace(application=SimpleNamespace(main_window=main)),
        defer=lambda _callback: None,
        set_host=lambda _window: None,
        settle=lambda _seconds: None,
        presentation=SimpleNamespace(point=lambda _widget: iter(())),
    )
    navigation = LiveSetupNavigation(ex)
    calls = []
    selector.active_canvas_view.load_project = lambda *_args: calls.append("load")
    monkeypatch.setattr(navigation, "_point", lambda widget: iter((widget,)))
    list(navigation._show_workspace())
    assert calls == []
    navigation.close()


def test_cancel_restores_account_section_and_expansion_visibility(qtbot):
    main, selector = _windows(qtbot)
    account_page = QWidget(main)
    account_page.tabs = QTabWidget(account_page)
    for label in ("profile", "updates", "support"):
        account_page.tabs.addTab(QWidget(), label)
    account_page.tabs.setCurrentIndex(2)
    main.account_page = account_page
    main.nav_list.currentRowChanged.connect(
        lambda row: account_page.tabs.setCurrentIndex(0) if row == 1 else None
    )
    toggle = QToolButton(selector)
    toggle.setCheckable(True)
    child = QWidget(selector)
    toggle.toggled.connect(child.setVisible)
    toggle.setChecked(False)
    child.hide()
    toggle.show()

    ex = SimpleNamespace(
        selector=selector,
        context=SimpleNamespace(application=SimpleNamespace(main_window=main)),
        defer=lambda _callback: None,
        set_host=lambda _window: None,
    )
    navigation = LiveSetupNavigation(ex)
    main.nav_list.setCurrentRow(1)
    assert account_page.tabs.currentIndex() == 0
    navigation._expand(toggle)
    assert toggle.isChecked() and child.isVisible()
    navigation.close()  # cancellation runs the same cleanup callback
    assert account_page.tabs.currentIndex() == 2
    assert not toggle.isChecked()
    assert not child.isVisible()
