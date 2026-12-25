from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from gui.crash_diagnostics import install_gui_crash_diagnostics


class _Manager:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.breadcrumbs: list[tuple[str, dict[str, object]]] = []
        self.snapshots: list[dict[str, object]] = []

    def record_breadcrumb(self, kind: str, *, context=None) -> bool:
        if self.fail:
            raise OSError("diagnostic write failed")
        self.breadcrumbs.append((kind, dict(context or {})))
        return True

    def record_runtime_snapshot(self, *, gui_state=None) -> bool:
        if self.fail:
            raise OSError("diagnostic write failed")
        self.snapshots.append(dict(gui_state or {}))
        return True


def test_unrelated_qt_wrapper_is_never_dereferenced(qtbot):
    from PySide6.QtGui import QStandardItem

    class ForeignItem(QStandardItem):
        calls = 0

        def type(self):
            self.calls += 1
            return super().type()

    recorder = install_gui_crash_diagnostics(QApplication.instance(), _Manager())
    widget = QWidget()
    qtbot.addWidget(widget)
    item = ForeignItem()
    try:
        assert recorder.eventFilter(widget, item) is False
        assert item.calls == 0
    finally:
        recorder.stop()


def test_plain_qt_events_are_not_inspected_by_input_diagnostics(qtbot):
    from PySide6.QtCore import QEvent

    class LanguageEvent(QEvent):
        calls = 0

        def type(self):
            self.calls += 1
            return super().type()

    recorder = install_gui_crash_diagnostics(QApplication.instance(), _Manager())
    widget = QWidget()
    qtbot.addWidget(widget)
    event = LanguageEvent(QEvent.Type.LanguageChange)
    try:
        assert recorder.eventFilter(widget, event) is False
        assert event.calls == 0
    finally:
        recorder.stop()


class _PressWidget(QWidget):
    def __init__(self, manager: _Manager) -> None:
        super().__init__()
        self.manager = manager
        self.breadcrumbs_seen_in_press = 0

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.breadcrumbs_seen_in_press = len(self.manager.breadcrumbs)
        super().mousePressEvent(event)


def test_mouse_breadcrumbs_precede_dispatch_and_exclude_input_text(qtbot) -> None:
    app = QApplication.instance()
    manager = _Manager()
    recorder = install_gui_crash_diagnostics(app, manager)
    widget = _PressWidget(manager)
    widget.setObjectName("safe_target")
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    kinds = [kind for kind, _context in manager.breadcrumbs]
    assert "gui.mouse_press" in kinds and "gui.mouse_release" in kinds
    assert widget.breadcrumbs_seen_in_press >= 2  # started + press
    press = next(context for kind, context in manager.breadcrumbs if kind == "gui.mouse_press")
    assert {key: value for key, value in press.items() if key not in {"x", "y"}} == {
        "receiver_class": "_PressWidget",
        "object_name": "safe_target",
        "window_class": "_PressWidget",
        "window_object_name": "safe_target",
        "button": "LeftButton",
    }
    assert isinstance(press["x"], int) and isinstance(press["y"], int)
    recorder.stop()


def test_navigation_keys_are_bounded_to_return_enter_and_escape(qtbot) -> None:
    app = QApplication.instance()
    manager = _Manager()
    recorder = install_gui_crash_diagnostics(app, manager)
    widget = QWidget()
    widget.setObjectName("keyboard_target")
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    widget.setFocus()

    QTest.keyClick(widget, Qt.Key.Key_A)
    QTest.keyClick(widget, Qt.Key.Key_Return)
    QTest.keyClick(widget, Qt.Key.Key_Escape)

    keys = [context["key"] for kind, context in manager.breadcrumbs if kind == "gui.navigation_key"]
    assert keys == ["Return", "Escape"]
    assert all("text" not in context for _kind, context in manager.breadcrumbs)
    recorder.stop()


def test_diagnostic_failure_does_not_swallow_widget_event_and_stop_owns_timer(qtbot) -> None:
    app = QApplication.instance()
    manager = _Manager(fail=True)
    recorder = install_gui_crash_diagnostics(app, manager)
    widget = _PressWidget(manager)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    assert widget.breadcrumbs_seen_in_press == 0
    assert recorder._timer.isActive()
    recorder.stop()
    assert recorder._stopped and not recorder._timer.isActive()
    replacement = install_gui_crash_diagnostics(app, manager)
    assert replacement is not recorder
    replacement.stop()


def test_install_requires_manager_and_records_safe_runtime_snapshot(qtbot) -> None:
    app = QApplication.instance()
    assert install_gui_crash_diagnostics(app, None) is None
    manager = _Manager()
    recorder = install_gui_crash_diagnostics(app, manager)

    assert manager.breadcrumbs[0] == ("gui.started", {})
    snapshot = manager.snapshots[0]
    assert set(snapshot) == {
        "active_window_class",
        "active_window_object_name",
        "active_popup_class",
        "active_popup_object_name",
        "active_modal_class",
        "active_modal_object_name",
        "qt_platform",
        "qt_version",
        "gui_thread_ident",
    }
    recorder.stop()


def test_one_input_event_is_recorded_once_across_parent_propagation(qtbot) -> None:
    app = QApplication.instance()
    manager = _Manager()
    recorder = install_gui_crash_diagnostics(app, manager)
    window = QWidget()
    window.setObjectName("outer_window")
    middle = QWidget(window)
    middle.setObjectName("middle")
    leaf = QWidget(middle)
    leaf.setObjectName("leaf")
    middle.setGeometry(0, 0, 120, 120)
    leaf.setGeometry(0, 0, 60, 60)
    window.resize(200, 200)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    leaf.setFocus()
    try:
        # Plain QWidgets ignore both, so Qt offers each to middle and window.
        QTest.mouseClick(leaf, Qt.MouseButton.LeftButton)
        QTest.mouseClick(leaf, Qt.MouseButton.LeftButton)
        QTest.keyClick(leaf, Qt.Key.Key_Return)
        QTest.keyClick(leaf, Qt.Key.Key_Return)

        inputs = [
            (kind, context.get("object_name"))
            for kind, context in manager.breadcrumbs
            if kind.startswith("gui.mouse") or kind == "gui.navigation_key"
        ]
        assert inputs == [
            ("gui.mouse_press", "leaf"), ("gui.mouse_release", "leaf"),
            ("gui.mouse_press", "leaf"), ("gui.mouse_release", "leaf"),
            ("gui.navigation_key", "leaf"), ("gui.navigation_key", "leaf"),
        ]
    finally:
        recorder.stop()


def test_recorder_follows_the_detailed_level_of_the_manager(qtbot) -> None:
    from types import SimpleNamespace

    app = QApplication.instance()
    manager = _Manager()
    manager.detailed_diagnostics = SimpleNamespace(active=False)
    assert install_gui_crash_diagnostics(app, manager) is None
    assert manager.breadcrumbs == [] and manager.snapshots == []

    manager.detailed_diagnostics = SimpleNamespace(active=True)
    recorder = install_gui_crash_diagnostics(app, manager)
    assert recorder is not None and manager.breadcrumbs[0] == ("gui.started", {})
    assert install_gui_crash_diagnostics(app, manager) is recorder

    manager.detailed_diagnostics = SimpleNamespace(active=False)
    assert install_gui_crash_diagnostics(app, manager) is None
    assert recorder._stopped and not recorder._timer.isActive()
    assert manager.breadcrumbs[-1] == ("gui.stopping", {})


def test_menu_toggle_changes_the_preference_and_applies_it_at_once(
    qtbot, monkeypatch, tmp_path
) -> None:
    from PySide6.QtWidgets import QMenu

    import utils.crash_reporting as crash_reporting
    from gui.crash_diagnostics_action import install_detailed_crash_diagnostics_action
    from settings_modules.settings_manager import SettingsManager

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, raising=False)
    settings = SettingsManager(str(tmp_path / "settings.json"))
    manager = crash_reporting.CrashReportManager(
        crash_reporting.CrashReportSettings(native_enabled=False, session_log_enabled=False)
    )
    assert manager.start()
    monkeypatch.setattr(crash_reporting._CONTROLLER, "_manager", manager)
    app = QApplication.instance()
    menu = QMenu()
    qtbot.addWidget(menu)
    action = install_detailed_crash_diagnostics_action(menu, settings, menu)
    try:
        assert action.isCheckable() and action.isEnabled() and not action.isChecked()
        assert install_gui_crash_diagnostics(app, manager) is None

        action.trigger()

        assert action.isChecked()
        assert settings.get_setting("logging.crash_reports.detailed_enabled") is True
        recorder = getattr(app, "_screph_gui_crash_diagnostics")
        assert not recorder._stopped and recorder._manager is manager

        action.trigger()

        assert not action.isChecked() and recorder._stopped
        reread = SettingsManager(str(tmp_path / "settings.json"))
        assert reread.get_setting("logging.crash_reports.detailed_enabled") is False
    finally:
        install_gui_crash_diagnostics(app, None)
        manager.shutdown(exit_code=0)


def test_menu_toggle_shows_but_does_not_change_an_environment_override(
    qtbot, monkeypatch, tmp_path
) -> None:
    from PySide6.QtWidgets import QMenu

    import utils.crash_reporting as crash_reporting
    from gui.crash_diagnostics_action import install_detailed_crash_diagnostics_action
    from settings_modules.settings_manager import SettingsManager

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, "1")
    manager = crash_reporting.CrashReportManager(
        crash_reporting.CrashReportSettings(native_enabled=False, session_log_enabled=False)
    )
    monkeypatch.setattr(crash_reporting._CONTROLLER, "_manager", manager)
    menu = QMenu()
    qtbot.addWidget(menu)

    action = install_detailed_crash_diagnostics_action(
        menu, SettingsManager(str(tmp_path / "settings.json")), menu
    )

    assert action.isChecked() and not action.isEnabled()
    assert "SCREPH_CRASH_DIAGNOSTICS" in action.text()


def test_install_replaces_active_recorder_owned_by_a_different_manager() -> None:
    app = QApplication.instance()
    first_manager = _Manager()
    first = install_gui_crash_diagnostics(app, first_manager)
    second_manager = _Manager()

    second = install_gui_crash_diagnostics(app, second_manager)

    assert second is not first
    assert first._stopped and not first._timer.isActive()
    assert first_manager.breadcrumbs[-1] == ("gui.stopping", {})
    assert second_manager.breadcrumbs[0] == ("gui.started", {})
    second.stop()
