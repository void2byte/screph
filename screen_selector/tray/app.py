"""Tray composition: shared commands, live owner snapshots and window access."""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import Qt, QObject, QTimer, QEvent, Signal
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
from shiboken6 import isValid

from gui.tray_preferences import preference_defaults
from project_core.paths import ProjectPathService
from screph_process.platform_support import supports_screen_capture
from screen_selector.capture.platform_messages import screen_capture_unavailable_message
from screen_selector.selector.app import launch_main_window
from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.shared.translation import get_translation_manager
from screen_selector.tray.hotkeys import KeyboardHotkeyManager
from screen_selector.tray.shortcut_controller import GlobalShortcutController
from screen_selector.tray.shortcut_definitions import command_labels
from screen_selector.tray.menu import describe_menu, populate_menu, recording_labels
from screen_selector.tray.notifications import TrayNotificationPolicy
from screen_selector.tray.routes import route_availability, open_quick_route, recent_projects, open_recent_project, cancel_pending_recent
from screen_selector.tray.status_icon import status_icon
from ui_common import notifications
from ui_common.assets import load_app_icon
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)


def _create_default_settings_manager():
    from settings_modules.settings_manager import SettingsManager
    return SettingsManager.instance()


def _show_and_activate_window(window):
    """Restore without losing the window's maximized state."""
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


class ScreenSelectorTrayApp(QObject):
    exit_requested = Signal()
    state_changed = Signal()
    preferences_changed = Signal()

    def __init__(self, settings_manager, main_window=None, *, voice_session_runtime=None):
        super().__init__()
        self.app = QApplication.instance()
        if self.app is None:
            raise RuntimeError("ScreenSelectorTrayApp requires an existing QApplication instance")
        if settings_manager is None:
            raise ValueError("ScreenSelectorTrayApp requires an injected settings_manager")
        self.settings_manager = settings_manager
        self.voice_session_runtime = voice_session_runtime
        self.management_window = main_window
        self.selector_window = None
        self.voice_recognition_window = None
        from .paired_window_close import PairedWindowClose
        # Closing one of the two windows can close the other (asks by default).
        self.paired_close = PairedWindowClose(self)
        self.paired_close.watch(main_window)
        self._cleanup_started = False
        self._shutdown_admitted = False
        self._startup_configured = False
        self._learning_workspace_root = None
        self._selector_destroyed_connection = None
        self._voice_destroyed_connection = None
        self._owner_connections = []
        self._management_settings_connection = None
        self._last_snapshot = None
        self._last_icon_state = None
        self._recent_projects = []
        self._preferences = self._read_preferences()
        self.route_status = route_availability()
        self._base_route_status = dict(self.route_status)
        self._notification_policy = TrayNotificationPolicy(settings_manager)
        self._notification_route = None
        self._login_startup_service = None
        from ui_common.application_shutdown import application_shutdown_barrier
        self._shutdown_barrier = application_shutdown_barrier()
        self._shutdown_barrier.enable_last_window_exit()
        self._shutdown_connection = self._shutdown_barrier.shutdown_started.connect(self._on_shutdown_started)
        self.translation_manager = get_translation_manager(settings_manager)
        self.current_language = self.translation_manager.get_current_language()
        self._available_languages = self.translation_manager.get_available_languages()
        self._language_changed_connection = self.translation_manager.language_changed.connect(self.on_language_changed)
        self.tray_icon = QSystemTrayIcon()
        self.tray_icon.setParent(self)
        self._base_icon = load_app_icon()
        self.tray_icon.setIcon(self._base_icon)
        self.tray_menu = QMenu()
        self.tray_menu.setToolTipsVisible(True)
        self._actions = {}
        self.tray_menu.aboutToShow.connect(self._rebuild_menu)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.messageClicked.connect(self._on_notification_clicked)
        self.hotkey_manager = KeyboardHotkeyManager(parent=self)
        from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
        self.shortcut_service = get_shortcut_service(settings_manager)
        self.shortcut_controller = GlobalShortcutController(
            settings_manager, self.shortcut_service, self.hotkey_manager,
            {"tray.screenshot": self.request_screen_snip,
             "tray.record": self.toggle_recording, "tray.pause": self.pause_recording,
             "tray.stop": self.stop_recording, "tray.open_workspace": self.show_selector_window,
             "tray.settings": self.show_tray_settings}, parent=self,
        )
        self.shortcut_controller.changed.connect(self._shortcut_state_changed)
        # Every running instance observes the same shortcut: the router decides
        # with its peers which Selector window takes the snip.
        from screen_selector.capture.application.recording_snip import RecordingSnips, recordings_exist
        from .snip_router import ScreenSnipRouter, SelectorUseTracker, selector_window_state
        self.snip_use_tracker = SelectorUseTracker(self)
        self.snip_router = ScreenSnipRouter(
            local_state=lambda: selector_window_state(self.selector_window, self.snip_use_tracker),
            take_local=self.take_screen_snip, notify=self._snip_window_unavailable,
            recording=recordings_exist, parent=self)
        self.recording_snips = RecordingSnips(self)
        self.recording_snips.finished.connect(self._snip_added_to_recording)
        self.snip_router.start()
        self._recording_status_timer = QTimer(self)
        self._recording_status_timer.setInterval(1000)
        self._recording_status_timer.timeout.connect(self.refresh_recording_state)
        self._recording_status_timer.start()
        self.tray_icon.show()
        self._rebuild_menu()
        self.refresh_recording_state()
        notifications.set_tray_presenter(self.show_request, self._windows)

    @property
    def save_dir(self):
        # The Files owner reads files.initial_save_dir at the next manual save.
        # This neutral fallback must not freeze a preference in a window.
        return os.fspath(ProjectPathService(get_runtime_file()).managed_projects_root)

    def _read_preferences(self):
        return {key: self.settings_manager.get_setting(key, default, expected_type=type(default))
                for key, default in preference_defaults().items()}

    def apply_preferences(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        self._preferences = self._read_preferences()
        self._rebuild_menu()
        self.refresh_recording_state()
        self.preferences_changed.emit()

    def tray_available(self):
        return bool(QSystemTrayIcon.isSystemTrayAvailable())

    def _windows(self):
        return tuple(window for window in (self.management_window, self.selector_window,
                                           self.voice_recognition_window)
                     if window is not None and isValid(window)
                     and not getattr(window, "_selector_close_accepted", False))

    def _windows_visible(self):
        return any(window.isVisible() and not window.isMinimized() for window in self._windows())

    def _window_state_text(self):
        def state(window):
            if window is None or not isValid(window) or getattr(window, "_selector_close_accepted", False):
                return self.tr("закрыто")
            if window.isMinimized():
                return self.tr("свёрнуто")
            return self.tr("открыто") if window.isVisible() else self.tr("скрыто")
        return self.tr("рабочее окно — {workspace}; настройки — {settings}").format(
            workspace=state(self.selector_window), settings=state(self.management_window))

    def configure_startup(self, surface, *, learning_workspace_root=None):
        self._learning_workspace_root = learning_workspace_root
        self._startup_configured = True
        if surface not in {"both", "workspace", "settings", "tray"}:
            surface = "both"
        if surface == "tray" and not self.tray_available():
            surface = "settings" if self.management_window is not None else "workspace"
        if surface in {"both", "settings"} and self.management_window is not None:
            self.management_window.show()
        if surface in {"both", "workspace"}:
            # Avoid creating Capture before the application composition is ready.
            QTimer.singleShot(200, self._open_startup_workspace)
        QTimer.singleShot(350, self._startup_notice)
        if getattr(self, "project_storage_scheduler", None) is None:
            from screen_selector.tray.project_storage_scheduler import ProjectStorageScheduler
            self.project_storage_scheduler = ProjectStorageScheduler(self.settings_manager, self)
            self.project_storage_scheduler.start()

    def _open_startup_workspace(self):
        self.show_selector_window(learning_workspace_root=self._learning_workspace_root)

    def _startup_notice(self):
        if not self._cleanup_started and not self._shutdown_admitted:
            self.show_notification(self.tr("Screph"), self.tr("Программа готова к работе"),
                                   category="startup", route="tray.open_workspace")

    def hide_windows(self):
        if self._cleanup_started or self._shutdown_admitted or not self.tray_available():
            return False
        if self.app.activeModalWidget() is not None:
            return False
        for window in self._windows():
            window.hide()
        self.refresh_recording_state()
        return True

    def _on_tray_activated(self, reason):
        if self._cleanup_started or self._shutdown_admitted:
            return
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            action = self._preferences["tray.primary_action"]
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            action = self._preferences["tray.middle_action"]
        else:
            return
        if action == "open_workspace":
            self.show_selector_window()
        elif action == "open_settings":
            self.show_main_management_window()

    def _recording_state(self):
        window = self.selector_window
        if window is None:
            return "closed"
        if not isValid(window) or getattr(window, "_selector_close_accepted", False):
            self.set_selector_window(None)
            return "closed"
        try:
            return window.recording_state().value
        except Exception:
            logger.exception("tray.recording_state_failed")
            return "unavailable"

    def _menu_snapshot(self, *, read_history=False):
        if read_history:
            self._recent_projects = (recent_projects(self._preferences["tray.recent_projects_limit"])
                                     if self._preferences["tray.recent_projects_enabled"] else [])
        return {"shortcuts": self.shortcut_controller.snapshot()["effective"],
                "capture_available": supports_screen_capture(),
                "recording": self._recording_state(), "routes": self.route_status,
                "can_hide": self.tray_available() and self._windows_visible()
                            and self.app.activeModalWidget() is None,
                "recent": self._recent_projects, "languages": self._available_languages,
                "language": self.translation_manager.get_current_language()}

    def _rebuild_menu(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        entries = describe_menu(self._preferences, self._menu_snapshot(read_history=True))
        # clear() owns QActions but not necessarily their submenu widgets.
        for submenu in self.tray_menu.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly):
            submenu.deleteLater()
        self._actions = {}
        self.tray_menu.clear()
        self._actions = populate_menu(
            self.tray_menu, entries,
            self._dispatch,
        )
        primary = "settings" if self._preferences["tray.primary_action"] == "open_settings" else "tray.open_workspace"
        self.tray_menu.setDefaultAction(self._actions[primary])
        self.refresh_recording_state()

    def build_menu_preview(self, parent=None):
        menu = QMenu(parent)
        menu.setToolTipsVisible(True)
        # No dispatch or live language selector: preview cannot execute commands.
        populate_menu(menu, describe_menu(self._preferences, self._menu_snapshot(read_history=True)))
        return menu

    def _dispatch(self, command):
        if self._cleanup_started or self._shutdown_admitted:
            return
        try:
            if command.startswith("quick."):
                open_quick_route(self, command.removeprefix("quick."))
            elif command.startswith("language:"):
                code = command.removeprefix("language:")
                if code in {code for _name, code in self._available_languages}:
                    self.translation_manager.change_language(code)
            elif command.startswith("recent:"):
                open_recent_project(self, command.removeprefix("recent:"))
            else:
                callback = {
                    "tray.open_workspace": self.show_selector_window, "settings": self.show_main_management_window,
                    "hide": self.hide_windows, "tray.screenshot": self.take_screen_snip,
                    "tray.record": self.toggle_recording, "tray.stop": self.stop_recording,
                    "tray.settings": self.show_tray_settings, "hotkeys": self.show_hotkeys_settings,
                    "annotation": self.show_element_settings, "exit": self.exit_app,
                }.get(command)
                if callback is not None:
                    callback()
        except Exception as exc:
            logger.exception("tray.command_failed: %s", command)
            self.show_notification(self.tr("Не удалось выполнить действие"), str(exc), severity="error")

    def settings_snapshot(self):
        hotkeys = self.shortcut_controller.snapshot()
        status = {"ready": self.tr("подключены"), "pending": self.tr("ожидается подтверждение ОС"),
                  "disabled": self.tr("отключены"), "unsupported": self.tr("недоступны на этой платформе"),
                  "closed": self.tr("не подключены"), "error": self.tr("ошибка подключения"),
                  "disposed": self.tr("завершены")}.get(hotkeys["status"], self.tr("подключение…"))
        from screen_selector.program_mode_presentation import program_mode_display_name
        transition = getattr(self.selector_window, "program_mode_transition_service", None)
        mode = getattr(transition, "current_mode", None) or self.settings_manager.get_setting("selector.app_mode", "general")
        mode_label = program_mode_display_name(mode)
        labels = command_labels()
        return {"tray_available": self.tray_available(),
                "messages_available": bool(QSystemTrayIcon.supportsMessages()),
                "window_state": self._window_state_text(),
                "recording_text": recording_labels(self._recording_state())[0],
                "hotkey_state": status, "hotkey_error": hotkeys["error"],
                "hotkey_bindings": {key: {"label": labels[key], "sequence": value}
                                    for key, value in hotkeys["effective"].items()},
                "quick_action_availability": {key: {"available": available, "reason": reason}
                                              for key, (available, reason) in self.route_status.items()},
                "program_mode": mode_label}

    def refresh_recording_state(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        preferences = self._read_preferences()
        if preferences != self._preferences:
            self._preferences = preferences
            self._rebuild_menu()
            self.preferences_changed.emit()
        state = self._recording_state()
        route_status = dict(self._base_route_status)
        availability = getattr(self.selector_window, "workspace_section_availability", None)
        if callable(availability):
            for key, value in availability().items():
                if route_status.get(key, (False, ""))[0]:
                    route_status[key] = value
        if route_status != self.route_status:
            self.route_status = route_status
            for key, (available, reason) in route_status.items():
                action = self._actions.get("quick." + key)
                if action is not None:
                    action.setEnabled(available)
                    action.setToolTip(reason)
        status, toggle = recording_labels(state)
        if "recording_status" in self._actions:
            self._actions["recording_status"].setText(status)
            record = self._actions["tray.record"]
            shortcut = self.shortcut_controller.snapshot()["effective"].get("tray.record", "")
            record.setText(toggle + ("\t" + shortcut if shortcut else ""))
            record.setEnabled(state not in {"starting", "stopping"})
            self._actions["tray.stop"].setEnabled(state in {"starting", "recording", "paused"})
            self._actions["hide"].setEnabled(self.tray_available() and self._windows_visible()
                                             and self.app.activeModalWidget() is None)
        icon_state = state
        if state not in {"starting", "recording", "paused", "stopping"} and self.shortcut_controller.snapshot()["error"]:
            icon_state = "error"
        icon_key = (icon_state, self._preferences["tray.status_icon_enabled"])
        if icon_key != self._last_icon_state:
            self._last_icon_state = icon_key
            self.tray_icon.setIcon(status_icon(self._base_icon, *icon_key))
        tooltip = "Screph — " + status
        if self._preferences["tray.show_project_name"] and self.selector_window is not None:
            controller = getattr(self.selector_window, "canvas_controller", None)
            name = str(getattr(controller, "current_project_name", "") or "")
            if name:
                tooltip += "\n" + name[:100]
        self.tray_icon.setToolTip(tooltip)
        if (self._startup_configured and not self.tray_available()
                and not any(window.isVisible() for window in self._windows())
                and not self._shutdown_barrier.quit_admission_in_progress):
            window = self.management_window
            if window is not None and isValid(window):
                _show_and_activate_window(window)
            else:
                self.show_selector_window()
        snapshot = self.settings_snapshot()
        if snapshot != self._last_snapshot:
            self._last_snapshot = snapshot
            self.state_changed.emit()

    def toggle_recording(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        state = self._recording_state()
        if state in {"closed", "unavailable"}:
            window = self.show_selector_window()
            if window is not None:
                ensure = getattr(window, "ensure_capture_ui", None)
                if callable(ensure):
                    ensure(show=True)
            return
        if state in {"starting", "stopping"}:
            return
        self._recording_command(self.selector_window.toggle_capture_recording)

    def pause_recording(self):
        if self._recording_state() in {"recording", "paused"}:
            self.toggle_recording()

    def stop_recording(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        if self._recording_state() not in {"starting", "recording", "paused"}:
            return
        self._recording_command(self.selector_window.stop_capture_recording)

    def _recording_command(self, action):
        try:
            result = action()
            if not result.ok:
                self.show_notification(self.tr("Запись"), str(result.error), severity="error", route="tray.open_workspace")
        except Exception as exc:
            logger.exception("tray.recording_command_failed")
            self.show_notification(self.tr("Ошибка записи"), str(exc), severity="error", route="tray.open_workspace")
        self.refresh_recording_state()

    def _attach_selector_events(self, window):
        for connection in self._owner_connections:
            try:
                QObject.disconnect(connection)
            except RuntimeError:
                pass
        self._owner_connections.clear()
        if window is None:
            return
        def connect(owner, name, callback):
            signal = getattr(owner, name, None)
            if signal is not None and hasattr(signal, "connect"):
                self._owner_connections.append(signal.connect(callback))
        connect(window, "screenshot_captured", lambda: self.show_notification(
            self.tr("Снимок экрана"), self.tr("Снимок добавлен на таймлайн"), category="capture", route="tray.open_workspace"))
        connect(window, "project_saved", lambda _path: self.show_notification(
            self.tr("Проект"), self.tr("Проект сохранён"), category="save", route="tray.open_workspace"))
        capture = getattr(window, "screen_capture_widget", None)
        connect(capture, "recording_started", lambda: self._recording_event(self.tr("Запись началась")))
        connect(capture, "recording_stopped", lambda: self._recording_event(self.tr("Запись завершена")))
        connect(capture, "recording_paused", lambda: self._recording_event(self.tr("Запись приостановлена")))
        connect(capture, "recording_resumed", lambda: self._recording_event(self.tr("Запись продолжена")))
        connect(capture, "export_finished", lambda _path: self.show_notification(
            self.tr("Экспорт"), self.tr("Экспорт кадров завершён"), category="save", route="tray.open_workspace"))
        connect(capture, "error_occurred", lambda message: self.show_notification(
            self.tr("Захват"), str(message), severity="error", route="tray.open_workspace"))

    def _recording_event(self, message):
        self.refresh_recording_state()
        self.show_notification(self.tr("Запись"), message, category="recording", route="tray.open_workspace")

    def _shortcut_state_changed(self):
        if self._cleanup_started or self._shutdown_admitted:
            return
        self._rebuild_menu()

    def recover_hotkeys(self):
        if not self._cleanup_started and not self._shutdown_admitted:
            return self.shortcut_controller.recover()
        return False

    def show_tray_settings(self):
        self._open_settings_route("open_tray_settings")

    def show_hotkeys_settings(self):
        self._open_settings_route("open_hotkeys_settings", global_only=True)

    def show_element_settings(self):
        self.show_related_settings("annotation")

    def show_related_settings(self, section):
        self._open_settings_route("open_related_settings", section)

    def _open_settings_route(self, method, *args, **kwargs):
        if self._cleanup_started or self._shutdown_admitted:
            return
        window = self.management_window
        if window is None or not isValid(window):
            return
        getattr(window, method)(*args, **kwargs)
        _show_and_activate_window(window)

    def login_startup_status(self):
        if self._login_startup_service is None:
            from gui.login_startup import LoginStartupService
            self._login_startup_service = LoginStartupService()
        return self._login_startup_service.status()

    def set_login_startup(self, enabled):
        self.login_startup_status()
        result = self._login_startup_service.set_enabled(bool(enabled))
        self.state_changed.emit()
        return result

    def show_notification(self, title, message, duration=2000, *, category="general",
                          severity="information", route=None, force=False):
        if self._cleanup_started or self._shutdown_admitted:
            return False
        available = self.tray_available() and QSystemTrayIcon.supportsMessages()
        if not available and severity in {"warning", "error"}:
            parent = self.selector_window or self.management_window
            if parent is not None and isValid(parent):
                _show_and_activate_window(parent)
            reporter = notifications.critical if severity == "error" else notifications.warning
            reporter(parent, title, message)
            return True
        if not self._notification_policy.allows(
            title=title, message=message, category=category, severity=severity,
            hidden=not self._windows_visible(), available=available, force=force,
        ):
            return False
        # Notification clicks may navigate; they cannot start capture or quit.
        allowed_routes = {"tray.open_workspace", "tray.settings", "hotkeys", "settings", "quick.components"}
        self._notification_route = route if route in allowed_routes else None
        icon = {"warning": QSystemTrayIcon.MessageIcon.Warning,
                "error": QSystemTrayIcon.MessageIcon.Critical}.get(severity, QSystemTrayIcon.MessageIcon.Information)
        self.tray_icon.showMessage(title, message, icon, duration)
        return True

    def show_request(self, title, message, open_window):
        """Someone waits for the user in a window out of sight: ``ui_common.notifications`` has
        checked that, and such a request needs attention, so the category filters do not apply."""
        if (self._cleanup_started or self._shutdown_admitted or not self.tray_available()
                or not QSystemTrayIcon.supportsMessages()):
            return False
        self._notification_route = open_window
        self.tray_icon.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
        return True

    def test_notification(self):
        return self.show_notification(self.tr("Проверка уведомлений"), self.tr("Уведомления Screph доступны"),
                                      force=True, route="tray.settings")

    def _on_notification_clicked(self):
        if self._notification_route and not callable(self._notification_route):
            self._dispatch(self._notification_route)
        elif not self._cleanup_started and not self._shutdown_admitted:
            # The system does not say which notification was clicked, and a request may still wait behind this one.
            (self._notification_route or notifications.open_waiting)()

    def retranslate_ui(self):
        self._rebuild_menu()
        self.refresh_recording_state()
        self.preferences_changed.emit()

    def set_management_window(self, window):
        if self._management_settings_connection is not None:
            QObject.disconnect(self._management_settings_connection)
            self._management_settings_connection = None
        self.management_window = window
        self.paired_close.watch(window)
        signal = getattr(window, "settings_committed", None)
        if signal is not None:
            self._management_settings_connection = signal.connect(self._on_settings_committed)
        attach = getattr(window, "attach_tray_runtime", None)
        if callable(attach):
            attach(self)
        self.refresh_recording_state()

    def _on_settings_committed(self, payload):
        self.apply_preferences()
        if "shortcuts" in payload:
            self.shortcut_controller.reload()

    def _on_shutdown_started(self):
        if self._shutdown_admitted:
            return
        self._shutdown_admitted = True
        self._recording_status_timer.stop()
        cancel_pending_recent(self)
        try:
            self.shortcut_controller.dispose()
        except Exception:
            logger.exception("tray.shortcut_shutdown_failed")
        finally:
            self.tray_menu.close()
            self.tray_menu.setEnabled(False)
            for action in self.tray_menu.actions():
                action.setEnabled(False)

    def cleanup(self):
        if self._cleanup_started:
            return
        self._cleanup_started = True
        notifications.set_tray_presenter(None)
        self._recording_status_timer.stop()
        scheduler = getattr(self, "project_storage_scheduler", None)
        if scheduler is not None:
            scheduler.stop()
        cancel_pending_recent(self)
        router = getattr(self, "snip_router", None)
        if router is not None:
            router.stop()
        controller = getattr(self, "shortcut_controller", None)
        try:
            if controller is not None:
                controller.dispose()
            else:
                self.hotkey_manager.stop()
        except Exception:
            logger.exception("tray.hotkey_cleanup_failed")
        finally:
            self.tray_icon.hide()
        self._attach_selector_events(None)
        for name in ("_selector_destroyed_connection", "_voice_destroyed_connection", "_management_settings_connection",
                     "_language_changed_connection", "_shutdown_connection"):
            connection = getattr(self, name, None)
            setattr(self, name, None)
            if connection is not None:
                try:
                    QObject.disconnect(connection)
                except RuntimeError:
                    logger.exception("tray.connection_cleanup_failed: %s", name)

    def on_language_changed(self, lang_code: str):
        """Slot for handling a language change."""
        if self._cleanup_started or self._shutdown_admitted:
            return
        self.current_language = lang_code
        self.retranslate_ui()

        for window in (self.management_window, self.selector_window):
            if (
                window is not None and isValid(window)
                and not getattr(window, "_selector_close_accepted", False)
                and hasattr(window, "retranslate_ui")
            ):
                window.retranslate_ui()
        logger.info(f"TrayApp: Language changed to {lang_code}")


    def run_voice_interface(self):
        """Launches the voice interface"""
        if self._cleanup_started or self._shutdown_admitted:
            return
        try:
            # A closed QDialog is retained; hiding must not create another session UI.
            if (
                self.voice_recognition_window is not None
                and isValid(self.voice_recognition_window)
            ):
                _show_and_activate_window(self.voice_recognition_window)
                logger.info("Existing voice interface window activated")
                return

            # Import the launch function from the new speech recognition module
            from voice_control.ui.speech_recognition_gui import main

            # Launch the application and save a reference to the window
            self.voice_recognition_window = main(
                settings_manager=self.settings_manager,
                session_runtime=self.voice_session_runtime,
            )

            # Check that the window was created
            if self.voice_recognition_window:
                # Set the flag so that closing the window does not delete the object
                self.voice_recognition_window.setAttribute(
                    Qt.WidgetAttribute.WA_DeleteOnClose, False
                )
                window = self.voice_recognition_window
                self._voice_destroyed_connection = window.destroyed.connect(
                    lambda *_args, closed_window=window: self._on_voice_destroyed(closed_window)
                )
                _show_and_activate_window(window)
                logger.info("Voice interface launched")
            else:
                logger.warning("Failed to create the voice interface window")

        except Exception as e:
            logger.error(f"Error while launching the voice interface: {str(e)}")
            self.show_notification(self.tr("Голосовой интерфейс"),
                                   self.tr("Не удалось открыть голосовой интерфейс: {}").format(e),
                                   severity="error")

    def _on_voice_destroyed(self, window):
        if self.voice_recognition_window is window:
            self.voice_recognition_window = None
            self._voice_destroyed_connection = None


    def show_selector_window(self, *, learning_workspace_root=None):
        """Open/restore the workspace without the existing capture command."""
        if self._cleanup_started or self._shutdown_admitted:
            return None
        current = self.selector_window
        logger.info(
            "Selector workspace requested: existing=%s visible=%s minimized=%s",
            current is not None,
            bool(current is not None and isValid(current) and current.isVisible()),
            bool(current is not None and isValid(current) and current.isMinimized()),
        )
        window = launch_main_window(
            settings_manager=self.settings_manager,
            default_save_dir=self.save_dir,
            q_application_instance=self.app,
            translation_manager=self.translation_manager,
            on_settings_requested_callback=self.show_main_management_window,
            on_runtime_dependencies_requested_callback=self.show_runtime_dependencies_settings,
            on_related_settings_requested_callback=self.show_related_settings,
            voice_session_runtime=self.voice_session_runtime,
            learning_workspace_root=(learning_workspace_root or self._learning_workspace_root),
        )
        if window is None:
            self.show_notification(
                self.tr("Ошибка"), self.tr("Не удалось открыть рабочее окно Screph"), severity="error"
            )
            return None
        self.set_selector_window(window)
        _show_and_activate_window(window)
        return window


    def request_screen_snip(self):
        """The global shortcut: one Selector window among all running instances takes the snip.

        The window the user worked in during the last seconds takes it when its
        timeline has frames; otherwise the user is asked which window to use.
        The tray command of an instance always acts in that instance.
        """
        if self._cleanup_started or self._shutdown_admitted:
            return
        self.snip_router.request()

    def _snip_window_unavailable(self, state):
        self.show_notification(self.tr("Снимок экрана"), self.tr(
            "Выбранное окно Screph (процесс {pid}) не приняло снимок. Повторите сочетание."
        ).format(pid=state.pid), severity="warning")

    def take_screen_snip(self):
        """This instance takes the snip.

        An open working window lets the user choose the area and the place. Without one a running
        action recording adds a frame of its window at once: no window opens over the recorded work.
        """
        from screen_selector.capture.application.recording_snip import find_recording
        from .snip_router import selector_window_state
        if self._cleanup_started or self._shutdown_admitted:
            return
        if not selector_window_state(self.selector_window, self.snip_use_tracker).selector_open:
            recording = find_recording(self.selector_window)
            if recording is not None:
                self.recording_snips.add(recording, requested_by="hotkey")
                return
        self.select_elements()

    def _snip_added_to_recording(self, recording, state, error):
        from screen_selector.capture.application.recording_snip import added_text
        # On this machine the frame of the recording already says that the picture was added.
        if state is None or recording.machine:
            self.show_notification(self.tr("Снимок экрана"), added_text(recording, error),
                                   severity="information" if state is not None else "warning")

    def select_elements(self, *, learning_workspace_root=None):
        """Screenshot for markup: an area, a window or a screen of your choice.

        The screen freezes, the user picks the part they need, and it
        lands on the timeline of the working window: at a boundary between frames as a new
        frame, or on the selected frame to the right.
        """
        if self._cleanup_started or self._shutdown_admitted:
            return None
        if not supports_screen_capture():
            self.show_notification(self.tr("Захват экрана"), self.tr(
                "{reason} Откройте изображение или проект из файла."
            ).format(reason=screen_capture_unavailable_message()))
            return None
        logger.info("Launching the selector UI for selecting elements")

        # Launch the new UI, passing the required parameters
        main_window = launch_main_window(
            settings_manager=self.settings_manager,
            default_save_dir=self.save_dir,
            q_application_instance=self.app,
            translation_manager=self.translation_manager,
            on_settings_requested_callback=self.show_main_management_window,
            on_runtime_dependencies_requested_callback=(
                self.show_runtime_dependencies_settings
            ),
            on_related_settings_requested_callback=self.show_related_settings,
            voice_session_runtime=self.voice_session_runtime,
            learning_workspace_root=(learning_workspace_root or self._learning_workspace_root),
            snip_requested=True,
        )

        # Save a reference to the main window for controlling recording
        if main_window:
            self.set_selector_window(main_window)
            logger.info(
                "Reference to the main window saved for controlling recording through hotkeys"
            )
        else:
            logger.error("Selector UI did not return a main window instance")
        return main_window


    def show_main_management_window(self):
        """Opens the general application settings with mode selection."""
        if getattr(self, "_cleanup_started", False) or getattr(self, "_shutdown_admitted", False):
            return
        window = self.management_window
        if not window:
            logger.error("Cannot open settings: management window is not attached")
            self.show_notification(
                self.tr("Настройки"),
                self.tr("Не удалось открыть главное окно настроек"),
                5000,
            )
            return
        opener = getattr(window, "open_general_settings", None)
        if callable(opener):
            opener()
        else:
            logger.error(
                "Cannot focus general settings: management window has no "
                "open_general_settings method"
            )
        _show_and_activate_window(window)
        logger.info("General settings main window shown")


    def show_runtime_dependencies_settings(self, component_id=""):
        """Opens the shared runtime dependency manager from the tray menu."""
        if self._cleanup_started or self._shutdown_admitted:
            return
        if isinstance(component_id, bool):
            component_id = ""
        window = self.management_window
        if not window:
            logger.error(
                "Cannot open runtime dependency settings: main window is not attached"
            )
            self.show_notification(
                self.tr("Зависимости"),
                self.tr("Не удалось открыть раздел «Компоненты и среды»"),
                5000,
            )
            return
        opener = getattr(window, "open_runtime_dependencies_settings", None)
        if not callable(opener):
            logger.error(
                "Cannot open runtime dependency settings: main window has no "
                "open_runtime_dependencies_settings method"
            )
            self.show_notification(
                self.tr("Зависимости"),
                self.tr("Не удалось открыть раздел «Компоненты и среды»"),
                5000,
            )
            return
        opener(str(component_id or ""))
        _show_and_activate_window(window)
        logger.info("Runtime dependency manager opened")


    def set_selector_window(self, window):
        """Connects the Selector project window and its capture runtime."""
        if window is not None and (
            not isValid(window) or getattr(window, "_selector_close_accepted", False)
        ):
            window = None
        if self.selector_window is window:
            return
        connection = self._selector_destroyed_connection
        self._selector_destroyed_connection = None
        if connection is not None:
            QObject.disconnect(connection)
        self.selector_window = window
        tracker = getattr(self, "snip_use_tracker", None)
        if tracker is not None:
            tracker.set_window(window)
        self._attach_selector_events(window)
        self.paired_close.watch(window)
        if window is not None:
            self._selector_destroyed_connection = window.destroyed.connect(
                lambda *_args, closed_window=window: self._on_selector_destroyed(closed_window)
            )
            self._recording_status_timer.start()
        self.refresh_recording_state()
        selector_changed = getattr(
            getattr(self, "management_window", None),
            "on_selector_window_changed",
            None,
        )
        if callable(selector_changed):
            try:
                selector_changed(window)
            except Exception:
                logger.exception(
                    "Failed to refresh management UI after Selector attachment"
                )
        if (
            self.selector_window
            and self.translation_manager.get_current_language()
            != self.translation_manager.default_language
            and hasattr(self.selector_window, "retranslate_ui")
        ):
            self.selector_window.retranslate_ui()


    def _on_selector_destroyed(self, window):
        if self.selector_window is window:
            # The connection is being destroyed by Qt; do not disconnect it again.
            self._selector_destroyed_connection = None
            if not self._cleanup_started:
                self.set_selector_window(None)
            else:
                self.selector_window = None


    def exit_app(self):
        """A request to the lifecycle owner; cleanup only on a real exit."""
        if not self._cleanup_started and not self._shutdown_admitted:
            self.exit_requested.emit()


    def hotkey_cleanup_snapshot(self):
        """Nonblocking evidence for the application's accepted-Quit barrier."""
        return self.hotkey_manager.cleanup_snapshot()


    def run(self):
        """Standalone entry point; in regular Screph, gui.app.Application owns it."""
        exit_connection = self.exit_requested.connect(self.app.quit)
        cleanup_connection = self.app.aboutToQuit.connect(self.cleanup)
        try:
            return self.app.exec()
        finally:
            self.cleanup()
            QObject.disconnect(exit_connection)
            QObject.disconnect(cleanup_connection)



def main():
    """Main function"""
    app = QApplication.instance()
    if app is None:
        # QtWebEngine cannot be loaded safely after QApplication exists.
        from voice_control.screph_integration.chatgpt_voice import preload_chatgpt_voice_transport

        if not preload_chatgpt_voice_transport():
            logger.warning("ChatGPT voice is unavailable: QtWebEngine could not be loaded")
        app = QApplication(sys.argv if hasattr(sys, "argv") else [])
    from gui.agent_composition import configure_builtin_agent_ui

    configure_builtin_agent_ui()
    settings_manager = _create_default_settings_manager()
    from voice_control.screph_integration.session_runtime import (
        ScrephVoiceSessionRuntime,
    )

    voice_session_runtime = ScrephVoiceSessionRuntime(settings_manager)
    app.aboutToQuit.connect(voice_session_runtime.close)
    tray_app = ScreenSelectorTrayApp(
        settings_manager,
        voice_session_runtime=voice_session_runtime,
    )
    try:
        return tray_app.run()
    finally:
        voice_session_runtime.close()


if __name__ == "__main__":
    sys.exit(main())
