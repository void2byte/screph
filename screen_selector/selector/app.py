"""
Module for launching the element selection application.
"""

from ui_common import notifications

import os
import sys
import logging
from PySide6.QtCore import QCoreApplication, QTimer, Qt
from shiboken6 import isValid
from PySide6.QtWidgets import QApplication
from ui_common.qt_application import create_application
from PySide6.QtWidgets import QMessageBox
from project_core.paths import ProjectPathService
from utils.app_paths import get_runtime_file
from screen_selector.autosave_settings import selector_autosave_path
from screen_selector.selector.ui.shell.window_state import (
    finalize_window_state_after_show,
)
from screen_selector.shared.widgets import install_global_spinbox_scrubbing
from ui_common.non_blocking_dialogs import show_non_blocking_message_box
from screen_selector.selector.application.project_timeline_state_service import restore_project_timeline_state

if getattr(sys, "frozen", False):
    root_path = os.path.dirname(sys.executable)
else:
    root_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )

# Use the global logging configuration only if root is not configured yet
logger = logging.getLogger(__name__)
if not logging.getLogger().hasHandlers():
    try:
        from logging_config import ensure_logging_configured

        ensure_logging_configured()
        logger.info("Global logging configuration loaded")
    except ImportError:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
        logger.warning("Using the local logging configuration")

# Set up the path to the current directory
current_dir = os.path.dirname(os.path.abspath(__file__))
# sys.path.append(current_dir) # This line may interfere when launching with -m

try:
    from screen_selector.selector.main_window import MainWindow
except ImportError as e:
    logger.error(f"Import error: {e}", exc_info=True)
    # Preserve the original exception and traceback for the process-level
    # startup handler and crash reporter.  SystemExit bypasses that handler.
    raise


# Storage for the main window so that the garbage collector does not delete it
# when it is launched from another QApplication
_main_window_instance = None


def _clear_main_window_instance(window):
    """A late destroyed signal from an old window must not detach its replacement."""
    global _main_window_instance
    if _main_window_instance is window:
        _main_window_instance = None


def get_main_window_instance():
    window = _main_window_instance
    if window is not None and (
        not isValid(window) or getattr(window, "_selector_close_accepted", False)
    ):
        _clear_main_window_instance(window)
        return None
    return window


def _schedule_window_callback(window, delay_ms, callback):
    """Cancel delayed startup work with its window, including accepted Close."""
    timer = QTimer(window)
    timer.setSingleShot(True)

    def invoke():
        try:
            if isValid(window) and not getattr(window, "_selector_close_accepted", False):
                callback()
        finally:
            if isValid(timer):
                timer.deleteLater()

    timer.timeout.connect(invoke)
    timer.start(delay_ms)


def _resolve_settings_manager(settings_manager=None):
    if settings_manager is not None:
        return settings_manager
    from settings_modules.settings_manager import SettingsManager

    return SettingsManager.instance()


def _selector_autosave_results_dir() -> str:
    return os.fspath(ProjectPathService(get_runtime_file()).autosave_root)


def _standalone_manual_save_dir() -> str:
    return os.path.join(
        _selector_autosave_results_dir(),
        "standalone_manual_saves",
    )


def _sync_autosave_restored_ui(main_window, *, reason: str) -> None:
    """Force selector panels to reflect a project restored outside file dialog flow."""
    try:
        info = getattr(main_window, "info_panel_controller", None)
        if info is not None:
            view = getattr(info, "view", None)
            show_elements_tab = getattr(view, "show_elements_tab", None)
            if callable(show_elements_tab):
                show_elements_tab()
            info.refresh_element_tree()
        canvas = getattr(main_window, "canvas_controller", None)
        if canvas is not None:
            updater = getattr(canvas, "update_view", None)
            if callable(updater):
                updater()
        refresh_assets = getattr(main_window, "refresh_feature_assets_review", None)
        if callable(refresh_assets):
            refresh_assets()
        logger.info("Selector autosave restored UI sync completed: %s", reason)
    except Exception:
        logger.exception("Selector autosave restored UI sync failed: %s", reason)


def _frame_service(main_window):
    return main_window.frame_service


def _finish_startup_frame(main_window, *, project_path=None) -> None:
    restore_ok = restore_project_timeline_state(main_window) if project_path else True
    _frame_service(main_window).complete_startup(restore_ok=restore_ok)


def _load_autosave_or_start_new_project(main_window) -> None:
    canvas = getattr(main_window, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None) if canvas else None
    if data_manager is None:
        message = "Selector autosave load failed: DataManager is not available."
        logger.error(message)
        notifications.critical(
            main_window,
            QCoreApplication.translate('SelectorApp', "Ошибка автосохранения"),
            QCoreApplication.translate('SelectorApp', "Не удалось загрузить автосохранение: DataManager не найден."),
        )
        _frame_service(main_window).complete_startup(restore_ok=False)
        return

    try:
        loaded, autosave_path = data_manager.load_auto_save()
        if not loaded:
            # Only a missing autosave starts an empty project. Failed restores
            # must keep their revoked binding and recoverable index untouched.
            if not main_window.frame_bound_series_capture_controller.reset_project_state():
                raise RuntimeError("Could not initialize frame-bound state for a new project")
    except Exception as exc:
        logger.exception("Selector autosave load failed")
        show_non_blocking_message_box(
            main_window,
            icon=QMessageBox.Icon.Warning,
            title=QCoreApplication.translate('SelectorApp', "Ошибка автосохранения"),
            text=QCoreApplication.translate('SelectorApp', "Не удалось загрузить автосохранение проекта.\n{error}").format(
                error=str(exc))
        )
        _frame_service(main_window).complete_startup(restore_ok=False)
        return

    if loaded:
        logger.info("Selector autosave project loaded: %s", autosave_path)
        _sync_autosave_restored_ui(main_window, reason="immediate")
        _schedule_window_callback(
            main_window, 0,
            lambda: _sync_autosave_restored_ui(main_window, reason="qt_idle"),
        )
        _schedule_window_callback(
            main_window, 150,
            lambda: _sync_autosave_restored_ui(main_window, reason="post_layout"),
        )
        main_window.mark_clean()
        main_window.update_status_bar(
            QCoreApplication.translate('SelectorApp', "Автосохранение проекта загружено: {path}").format(path=autosave_path)
        )
        _finish_startup_frame(main_window, project_path=autosave_path)
        return

    logger.info("Selector autosave is absent; starting a new workspace.")
    _finish_startup_frame(main_window)


def _start_screen_snip(window, present, *, at_end: bool = False) -> bool:
    controller = getattr(window, "screen_snip_controller", None)
    if controller is None:
        return False
    if controller.active:
        # A second press of the hotkey during a pick: the pick stays the task.
        controller.focus()
        return True
    if at_end:
        from screen_selector.selector.application.snip_placement import NEW_FRAME, SnipDestination
        return controller.start(present=present, destination=SnipDestination(NEW_FRAME, -1))
    return controller.start(present=present)


def launch_main_window(
    settings_manager=None,
    default_save_dir=None,
    q_application_instance=None,
    translation_manager=None,
    on_settings_requested_callback=None,
    on_runtime_dependencies_requested_callback=None,
    on_related_settings_requested_callback=None,
    voice_session_runtime=None,
    learning_workspace_root=None,
    capture_requested=False,
    snip_requested=False,
):
    """Open or present the Selector window.

    ``snip_requested`` starts a screen snip first: the desktop is frozen and
    the user picks a part of it before the window comes to the front.
    """
    global _main_window_instance
    if voice_session_runtime is None:
        raise ValueError(
            "launch_main_window requires an injected voice_session_runtime"
        )

    app = None
    new_app_created = False
    try:
        settings_manager = _resolve_settings_manager(settings_manager)
        existing_window = get_main_window_instance()
        if existing_window is not None:
            def present_existing(prepared=True):
                if not isValid(existing_window) or getattr(existing_window, "_selector_close_accepted", False):
                    return
                existing_window.setWindowState(
                    existing_window.windowState() & ~Qt.WindowState.WindowMinimized
                )
                existing_window.show()
                existing_window.activateWindow()
                existing_window.raise_()
                if capture_requested and prepared:
                    _frame_service(existing_window).request_explicit_capture()
                _schedule_window_callback(
                    existing_window, 0, _frame_service(existing_window).show_opening_frame,
                )

            if snip_requested:
                # A cancelled pick leaves the window where it was.
                if not _start_screen_snip(
                        existing_window, lambda placed: present_existing(False) if placed else None):
                    present_existing(False)
            elif capture_requested:
                _frame_service(existing_window).prepare_explicit_capture(on_finished=present_existing)
            else:
                present_existing()
            return existing_window

        app = q_application_instance
        if app is None:
            app = (
                QApplication.instance()
            )  # Check whether an instance already exists
            if app is None:
                app = create_application(
                    sys.argv if hasattr(sys, "argv") else []
                )  # Create a new one if there is none
                new_app_created = True
            else:
                logger.info("Using the existing QApplication instance.")
        else:
            logger.info("Using the passed QApplication instance.")
        install_global_spinbox_scrubbing(app)
        try:
            from gui.theme import apply_global_theme

            apply_global_theme(app, settings_manager=settings_manager)
        except Exception as exc:
            logger.error(
                "Failed to apply the global selector theme: %s",
                exc,
                exc_info=True,
            )

        # Resolve the setting without filesystem I/O. An unavailable autosave
        # location must not prevent opening the editor and its settings.
        auto_save_results_dir = selector_autosave_path(settings_manager)

        # Pass settings_manager and default_save_dir to MainWindow
        _main_window_instance = MainWindow(
            settings_manager=settings_manager,
            default_save_dir=default_save_dir,
            auto_save_base_dir=auto_save_results_dir,
            translation_manager=translation_manager,
            on_settings_requested_callback=on_settings_requested_callback,
            on_runtime_dependencies_requested_callback=(
                on_runtime_dependencies_requested_callback
            ),
            on_related_settings_requested_callback=on_related_settings_requested_callback,
            voice_session_runtime=voice_session_runtime,
            learning_workspace_root=learning_workspace_root,
        )
        window = _main_window_instance
        # Close already performs final Selector cleanup; it is not hide-to-tray.
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        window.destroyed.connect(
            lambda *_args, closed_window=window: _clear_main_window_instance(closed_window)
        )
        def present_new(prepared=True):
            if not isValid(window) or getattr(window, "_selector_close_accepted", False):
                return
            window.show()
            finalize_window_state_after_show(window)
            if capture_requested and prepared:
                _frame_service(window).request_explicit_capture()
            # Restore the project only after the requested foreground freeze.
            _schedule_window_callback(
                window, 0, lambda: _load_autosave_or_start_new_project(window)
            )

        if snip_requested:
            # The user could not point at a frame of a window that was not
            # open: the snip becomes a new frame at the end of its timeline.
            if not _start_screen_snip(window, lambda _placed: present_new(False), at_end=True):
                present_new(False)
        elif capture_requested:
            _frame_service(window).prepare_explicit_capture(on_finished=present_new)
        else:
            present_new()

        if new_app_created:
            logger.info("Starting a new QApplication event loop.")
            sys.exit(app.exec())
        else:
            # If an existing QApplication is used, just make sure the window is active
            window.activateWindow()
            window.raise_()
            logger.info(
                "Selector main window shown using the existing QApplication."
            )

        # Return the created main window
        return window

    except Exception as e:
        logger.error(f"Error while launching the main window: {e}", exc_info=True)
        # Try to close the application if it was created here
        if new_app_created and app:
            app.quit()
        return None


if __name__ == "__main__":
    # The path to the project root directory is already defined above as root_path

    # Default directory for saving projects in a standalone launch
    DEFAULT_STANDALONE_SAVE_DIR = _standalone_manual_save_dir()
    os.makedirs(DEFAULT_STANDALONE_SAVE_DIR, exist_ok=True)
    logger.info(
        f"Standalone launch: default directory for manual saving: {DEFAULT_STANDALONE_SAVE_DIR}"
    )

    # This process has no gui.app.Application to compose the agent surfaces.
    from gui.agent_composition import configure_builtin_agent_ui

    configure_builtin_agent_ui()

    # In a standalone launch settings_manager may be None.
    # MainWindow and other components must be prepared for this.
    # If SettingsManager is required for basic operation, it must be initialized here.
    # Example:
    # # Assume that the standard settings file is in the project root
    # default_settings_file = os.path.join(root_path, "settings.json")
    # settings_manager_instance = None
    # if os.path.exists(default_settings_file):
    #     settings_manager_instance = SettingsManager(default_settings_file)
    #     logger.info(f"Standalone launch: SettingsManager loaded from {default_settings_file}")
    # else:
    #     logger.warning(f"Standalone launch: settings file {default_settings_file} not found. SettingsManager will not be used.")

    # QtWebEngine cannot be loaded safely after QApplication exists.
    from voice_control.screph_integration.chatgpt_voice import preload_chatgpt_voice_transport

    if not preload_chatgpt_voice_transport():
        logger.warning("ChatGPT voice is unavailable: QtWebEngine could not be loaded")
    standalone_settings_manager = _resolve_settings_manager()
    from voice_control.screph_integration.session_runtime import (
        ScrephVoiceSessionRuntime,
    )

    standalone_voice_runtime = ScrephVoiceSessionRuntime(
        standalone_settings_manager
    )
    try:
        launch_main_window(
            settings_manager=standalone_settings_manager,
            default_save_dir=DEFAULT_STANDALONE_SAVE_DIR,
            voice_session_runtime=standalone_voice_runtime,
        )
    finally:
        standalone_voice_runtime.close()
