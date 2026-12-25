"""Hiding/finalizing the real MainWindow; external services are replaced with spies."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

import gui.app as app_module
import gui.main_window as window_module
from screen_selector.tray.app import ScreenSelectorTrayApp


class Settings:
    def __init__(self):
        self.values = {"ui.last_settings_page": 0}
        self.flush_pending_save = Mock()

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True

    def reload_if_changed(self):
        return False


class Translation(QObject):
    language_changed = Signal(str)


class Page(QWidget):
    attach_context_requested = Signal()

    def __init__(self, parent=None, **_kwargs):
        super().__init__(parent)
        self.field = QLineEdit("unsaved state", self)
        QVBoxLayout(self).addWidget(self.field)
        self.cleanup = Mock()


class QtExitProbe(QObject):
    """A Qt signal without stopping the shared pytest QApplication."""
    aboutToQuit = Signal()

    def __init__(self):
        super().__init__()
        self.quit_calls = 0

    def quit(self):
        self.quit_calls += 1
        self.aboutToQuit.emit()

    def exec(self):
        return 0


@contextmanager
def configured_surfaces(monkeypatch):
    settings, translation = Settings(), Translation()
    monkeypatch.setattr(window_module.SettingsManager, "instance", lambda: settings)
    monkeypatch.setattr(window_module, "get_translation_manager", lambda *_: translation)
    monkeypatch.setattr(window_module, "get_optional_feature_registry", lambda: SimpleNamespace(
        account_widget=SimpleNamespace(available=True, cls=Page, reason="")))
    # Real window constructor, navigation, closeEvent and cleanup. Avoid unrelated
    # service initialization; the live Test Lab separately tests full composition.
    support_factory = Mock(side_effect=Page)
    monkeypatch.setattr("auth.chat.widget.DeveloperSupportChatWidget", support_factory)
    context_bindings = []
    monkeypatch.setattr(
        "gui.feedback.composition.bind_chat_context",
        lambda view, workspace: context_bindings.append((view, workspace)),
    )
    monkeypatch.setattr("gui.account_page.AccountUpdatesWidget", lambda _settings, parent, **_kwargs: Page(parent))
    monkeypatch.setattr(window_module.MainWindow, "_build_page_specs", lambda self: [
        {"attr": "account_page", "factory": lambda: self.account_page},
        {"attr": "settings_tab", "factory": Page},
    ])
    monkeypatch.setattr(window_module.MainWindow, "_get_nav_labels", lambda self: [
        ("Account", "nav_account.svg"), ("Settings", "nav_settings.svg"),
    ])
    from ai_agent.ui import settings_integration
    monkeypatch.setattr(settings_integration, "install_settings_agents_button", lambda *_: None)
    monkeypatch.setattr("gui.agent_setting_bindings.register_page", lambda *_: None)
    window = window_module.MainWindow()
    # The real tray's actions/methods/Qt signal connections, without global OS hotkeys.
    tray = ScreenSelectorTrayApp.__new__(ScreenSelectorTrayApp)
    QObject.__init__(tray)
    tray._cleanup_started = False
    tray._shutdown_admitted = False
    tray.management_window, tray.selector_window = window, None
    tray.translation_manager = translation
    tray.current_language = "ru_RU"
    tray.retranslate_ui = Mock()
    tray.hotkey_manager, tray.tray_icon = SimpleNamespace(stop=Mock()), SimpleNamespace(hide=Mock())
    tray._recording_status_timer = QTimer(tray)
    tray._owner_connections = []
    tray._language_changed_connection = translation.language_changed.connect(tray.on_language_changed)
    tray.action_manage_elements = QAction(tray)
    tray.action_manage_elements.triggered.connect(tray.show_main_management_window)
    tray.action_exit = QAction(tray)
    tray.action_exit.triggered.connect(tray.exit_app)
    independent = []
    connection = translation.language_changed.connect(independent.append)
    try:
        yield SimpleNamespace(window=window, tray=tray, settings=settings,
                              translation=translation, independent=independent,
                              support_factory=support_factory,
                              context_bindings=context_bindings)
    finally:
        window.cleanup()
        tray.cleanup()
        QObject.disconnect(connection)
        window.close()


@pytest.fixture
def surfaces(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    with configured_surfaces(monkeypatch) as state:
        qtbot.addWidget(state.window)
        yield state


def make_owner(surfaces, monkeypatch, *, qt_app=None):
    owner = app_module.Application.__new__(app_module.Application)
    QObject.__init__(owner)
    owner.app = QtExitProbe() if qt_app is None else qt_app
    owner._exit_requested = owner._shutdown_started = False
    # No external-agent control endpoint: its lifecycle has its own tests.
    owner.agent_control = None
    owner.main_window, owner.tray_app = surfaces.window, surfaces.tray
    owner._documentation_refresh_service = SimpleNamespace(shutdown=Mock())
    owner.voice_session_runtime = SimpleNamespace(close=Mock())
    owner.setup_ui = Mock()
    translations_cleanup = Mock()
    monkeypatch.setattr(app_module, "cleanup_translation_manager", translations_cleanup)
    owner.app.aboutToQuit.connect(owner._finalize_shutdown)
    surfaces.tray.exit_requested.connect(owner.request_exit)
    return owner, translations_cleanup


@pytest.mark.parametrize("desktop, surface", [(True, "both"), (True, "tray"), (False, "settings"), (False, "workspace")])
def test_startup_workspace_routes_to_open_without_capture(monkeypatch, tmp_path, desktop, surface):
    owner = app_module.Application.__new__(app_module.Application)
    QObject.__init__(owner)
    owner.app = Mock()
    owner.settings_manager = object()
    owner.voice_session_runtime = object()
    owner._selector_learning_workspace_root = tmp_path / "managed-learning"
    owner._startup_background_services_enabled = False
    owner._apply_color_scheme = Mock()
    owner.initialize_translations = Mock()
    owner._flush_pending_dev_server_notices = Mock()
    owner._make_guarded_callback = lambda _name, callback: callback
    window = SimpleNamespace(show=Mock(), attach_tray_runtime=Mock(),
                             external_agent_connection_requested=SimpleNamespace(connect=Mock()))
    tray = SimpleNamespace(
        exit_requested=SimpleNamespace(connect=Mock()),
        set_management_window=Mock(), show_selector_window=Mock(),
        configure_startup=Mock(),
        select_elements=Mock(side_effect=AssertionError("Startup requested screen capture")),
    )
    timers = []
    monkeypatch.setattr(app_module, "ScreenSelectorTrayApp", Mock(return_value=tray))
    monkeypatch.setattr(app_module, "MainWindow", Mock(return_value=window))
    monkeypatch.setattr("screph_process.platform_support.supports_screen_capture", lambda: desktop)
    monkeypatch.setattr(app_module, "apply_titlebar_scheme_from_settings", Mock())
    monkeypatch.setattr(app_module, "install_error_window_actions", Mock())
    monkeypatch.setattr(app_module.MainWindowSettingsViewModel, "load", lambda _: SimpleNamespace(
        startup_surface=surface,
    ))
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda delay, callback: timers.append((delay, callback)))

    app_module.Application.setup_ui(owner)
    window.external_agent_connection_requested.connect.assert_called_once_with(
        owner._show_external_agent_connection)
    window.attach_tray_runtime.assert_called_once_with(tray)
    window.show.assert_not_called()
    tray.configure_startup.assert_called_once_with(
        surface, learning_workspace_root=owner._selector_learning_workspace_root,
    )
    assert not timers
    tray.show_selector_window.assert_not_called()
    tray.select_elements.assert_not_called()


def open_support(state):
    assert state.window.account_page.open_section("support")
    support = state.window.account_page.support_widget
    assert len(state.context_bindings) == 1
    assert state.context_bindings[0] == (support, state.window.feedback_workspace)
    return support


@pytest.mark.parametrize("old_close_policy", [False, True])
def test_close_reopen_through_tray_keeps_pages_and_other_subscribers(
    surfaces, qtbot, monkeypatch, old_close_policy
):
    s = surfaces
    w = s.window
    # Persisted values from before the policy removal must not request exit.
    s.settings.values["tray.close_app_on_window_close"] = old_close_policy
    owner, _ = make_owner(s, monkeypatch)
    support = open_support(s)
    account = w.account_widget
    selector = Page()
    qtbot.addWidget(selector)
    s.tray.selector_window = selector
    selector.show()
    voice = w.voice_recognition_test = SimpleNamespace(cancel_voice_session=Mock())
    for language in ("ru_RU", "en_US", "zh_CN"):
        w.show()
        assert w.close() is True  # accepted QWidget close hides; object stays alive
        assert not w.isVisible()
        assert not w._cleanup_started
        assert selector.isVisible() and s.tray.selector_window is selector
        assert owner.app.quit_calls == 0 and not owner._exit_requested
        selector.cleanup.assert_not_called()
        account.cleanup.assert_not_called()
        support.cleanup.assert_not_called()
        s.tray.action_manage_elements.trigger()
        qtbot.waitUntil(w.isVisible)
        assert s.tray.management_window is w
        assert w.account_widget is account and w.account_page.support_widget is support
        assert account.field.text() == support.field.text() == "unsaved state"
        s.translation.language_changed.emit(language)
        assert s.independent[-1] == s.tray.current_language == language
    assert len(s.independent) == 3
    assert voice.cancel_voice_session.call_count == 3
    s.tray.hotkey_manager.stop.assert_not_called()


@pytest.mark.parametrize("source", ["tray", "qt"])
def test_final_cleanup_once_through_application_owner(surfaces, monkeypatch, source):
    s = surfaces
    support = open_support(s)
    owner, translations_cleanup = make_owner(s, monkeypatch)
    queued = []
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda _ms, callback: queued.append(callback))
    if source == "qt":
        owner.app.quit()  # direct Qt/update/Test Lab exit, without a window close
    else:
        trigger = s.tray.action_exit.trigger
        trigger()
        trigger()
        assert len(queued) == 1
        s.window.account_widget.cleanup.assert_not_called()
        support.cleanup.assert_not_called()
        s.tray.hotkey_manager.stop.assert_not_called()
        queued.pop()()
    # Repeated aboutToQuit and run()'s finally must not repeat finalization.
    owner.app.aboutToQuit.emit()
    assert owner.run() == 0
    s.window.cleanup()
    s.tray.cleanup()
    s.window.account_widget.cleanup.assert_called_once_with()
    support.cleanup.assert_called_once_with()
    s.tray.hotkey_manager.stop.assert_called_once_with()
    s.tray.tray_icon.hide.assert_called_once_with()
    owner.voice_session_runtime.close.assert_called_once_with()
    owner._documentation_refresh_service.shutdown.assert_called_once_with()
    translations_cleanup.assert_called_once_with()
    # Only tray's own connection is disconnected; MainWindow owns no global one.
    before = s.tray.current_language
    s.translation.language_changed.emit("after-cleanup")
    assert s.independent[-1] == "after-cleanup" and s.tray.current_language == before
    assert s.window.close() is True
    assert owner.app.quit_calls == 1



def test_rejected_quit_can_be_requested_again_without_early_cleanup(surfaces, monkeypatch):
    owner, translations = make_owner(surfaces, monkeypatch)
    queued = []
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda _ms, callback: queued.append(callback))
    original_quit = owner.app.quit
    owner.app.quit = Mock()  # Quit refused; aboutToQuit must not be emitted.
    for _ in range(2):
        surfaces.tray.action_exit.trigger()
        surfaces.tray.action_exit.trigger()
        assert len(queued) == 1
        queued.pop()()
        assert not owner._exit_requested and not owner._shutdown_started
        surfaces.window.account_widget.cleanup.assert_not_called()
        surfaces.tray.hotkey_manager.stop.assert_not_called()
        translations.assert_not_called()
    owner.app.quit = original_quit
    surfaces.tray.action_exit.trigger()
    queued.pop()()
    surfaces.window.account_widget.cleanup.assert_called_once_with()
    translations.assert_called_once_with()

def test_cleanup_continues_after_page_error_and_does_not_retry(surfaces, caplog):
    s = surfaces
    support = open_support(s)
    s.window.account_widget.cleanup.side_effect = RuntimeError("account failure")
    s.window.cleanup()
    s.window.cleanup()
    support.cleanup.assert_called_once_with()
    s.window.account_widget.cleanup.assert_called_once_with()
    assert "Account section cleanup failed" in caplog.text
    s.translation.language_changed.emit("still-connected")
    assert s.independent[-1] == "still-connected"


def test_cleanup_does_not_instantiate_lazy_support(surfaces):
    surfaces.window.cleanup()
    surfaces.support_factory.assert_not_called()


def test_run_failure_still_finalizes_owned_windows(surfaces, monkeypatch):
    owner, translations_cleanup = make_owner(surfaces, monkeypatch)
    owner.setup_ui.side_effect = RuntimeError("startup UI failure")
    assert owner.run() == 1
    surfaces.window.account_widget.cleanup.assert_called_once_with()
    translations_cleanup.assert_called_once_with()


def test_standalone_tray_run_has_its_own_exit_owner(surfaces):
    tray = surfaces.tray
    tray.app = QtExitProbe()
    def loop():
        tray.action_exit.trigger()
        return 0
    tray.app.exec = loop
    assert tray.run() == 0
    tray.cleanup()
    assert tray.app.quit_calls == 1
    tray.hotkey_manager.stop.assert_called_once_with()
    surfaces.translation.language_changed.emit("independent")
    assert surfaces.independent[-1] == "independent"


_REAL_QT_EXIT_CHILD = r"""
import json
from pathlib import Path
import runpy
import sys
import traceback

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QWidget

namespace = runpy.run_path(sys.argv[1])
source, close_policy, result_file = sys.argv[2], sys.argv[3] == "true", Path(sys.argv[4])
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
if source in {"last-settings", "last-selector"}:
    from ui_common.application_shutdown import application_shutdown_barrier
    application_shutdown_barrier().enable_last_window_exit()
report = {"timed_out": False, "errors": [], "hide_survived": False,
          "about_to_quit": 0, "source": source, "close_policy": close_policy}

def quitting():
    report["about_to_quit"] += 1
app.aboutToQuit.connect(quitting)

with pytest.MonkeyPatch.context() as patch:
    with namespace["configured_surfaces"](patch) as state:
        owner, translations = namespace["make_owner"](state, patch, qt_app=app)
        window = state.window
        support = namespace["open_support"](state)
        state.settings.values["tray.close_app_on_window_close"] = close_policy
        selector = QWidget()
        state.tray.selector_window = selector
        selector.show()
        assert not window.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def guarded(callback):
            def execute():
                try:
                    callback()
                except Exception:
                    report["errors"].append(traceback.format_exc())
                    app.exit(72)  # Failure-only escape, never used to pass the test.
            return execute

        class CloseVeto(QWidget):
            allow_close = False
            close_requests = 0

            def closeEvent(self, event):
                self.close_requests += 1
                if self.allow_close:
                    event.accept()
                else:
                    event.ignore()

        blocker = CloseVeto() if source == "tray-retry" else None

        def retry_after_veto():
            assert blocker.close_requests == 1
            assert report["about_to_quit"] == 0
            assert not owner._exit_requested and not owner._shutdown_started
            window.account_widget.cleanup.assert_not_called()
            support.cleanup.assert_not_called()
            state.tray.hotkey_manager.stop.assert_not_called()
            report["veto_observed"] = True
            blocker.allow_close = True
            state.tray.action_exit.trigger()

        def exit_from_selected_surface():
            if source == "last-settings":
                selector.close()
                assert window.isVisible()
                window.close()
            elif source == "last-selector":
                window.close()
                assert selector.isVisible()
                selector.close()
            elif source == "tray-retry":
                blocker.show()
                state.tray.action_exit.trigger()
                QTimer.singleShot(250, guarded(retry_after_veto))
            elif source == "tray":
                state.tray.action_exit.trigger()
            else:
                if source == "qt-hidden":
                    window.hide()
                app.quit()  # Real QEvent.Quit, not a mocked aboutToQuit emission.

        def reopen():
            assert not window.isVisible() and not window._cleanup_started
            assert selector.isVisible() and state.tray.selector_window is selector
            assert report["about_to_quit"] == 0 and not owner._exit_requested
            state.window.account_widget.cleanup.assert_not_called()
            support.cleanup.assert_not_called()
            state.tray.action_manage_elements.trigger()
            assert window.isVisible() and state.tray.management_window is window
            assert support.field.text() == "unsaved state"
            state.translation.language_changed.emit("after-reopen")
            assert state.independent[-1] == "after-reopen"
            report["hide_survived"] = True
            QTimer.singleShot(0, guarded(exit_from_selected_surface))

        def hide():
            window.show()
            window.close()
            QTimer.singleShot(0, guarded(reopen))

        def timeout():
            report["timed_out"] = True
            app.exit(73)  # Failed quit must not hang the CI runner.

        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(timeout)
        watchdog.start(5000)
        QTimer.singleShot(0, guarded(hide))
        report["exit_code"] = owner.run()
        watchdog.stop()
        owner._finalize_shutdown()  # Both Qt and run-finally already executed.
        report["counts"] = {
            "account": window.account_widget.cleanup.call_count,
            "support": support.cleanup.call_count,
            "hotkeys": state.tray.hotkey_manager.stop.call_count,
            "tray_icon": state.tray.tray_icon.hide.call_count,
            "voice": owner.voice_session_runtime.close.call_count,
            "documentation": owner._documentation_refresh_service.shutdown.call_count,
            "translations": translations.call_count,
        }
        result_file.write_text(json.dumps(report), encoding="utf-8")
"""


@pytest.mark.parametrize("source,close_policy", [
    ("tray", True), ("tray", False), ("qt", True), ("qt", False),
    ("qt-hidden", True), ("qt-hidden", False), ("tray-retry", False),
    ("last-settings", False), ("last-selector", False),
])
def test_real_qapplication_quit_is_not_vetoed_by_management_window(
    tmp_path, source, close_policy
):
    """The child owns an actual Qt event loop, unlike QtExitProbe owner spies."""
    report_path = tmp_path / "qt-exit.json"
    env = dict(os.environ, SCREPH_CONFIG_DIR=str(tmp_path / "config"),
               QT_QPA_PLATFORM="offscreen", SCREPH_ACCOUNT_ENABLED="false",
               SCREPH_CODEGEN_ENABLED="false", SCREPH_MONETIZATION_ENABLED="false")
    result = subprocess.run(
        [sys.executable, "-c", _REAL_QT_EXIT_CHILD, str(Path(__file__).resolve()),
         source, str(close_policy).lower(), str(report_path)],
        cwd=Path(__file__).resolve().parents[1], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=40,
    )
    diagnostic = result.stdout.decode("utf-8", errors="replace")
    assert result.returncode == 0, diagnostic
    assert report_path.is_file(), diagnostic
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert not report["timed_out"] and not report["errors"], (report, diagnostic)
    assert report["hide_survived"] and report["exit_code"] == 0, report
    assert report["about_to_quit"] == 1, report
    assert set(report["counts"].values()) == {1}, report
    if source == "tray-retry":
        assert report["veto_observed"], report
