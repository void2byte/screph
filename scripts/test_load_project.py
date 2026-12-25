import os
import sys
import logging
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


def main():
    # Configure basic logging to stdout for visibility
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logger = logging.getLogger("test_load_project")

    root_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if root_path not in sys.path:
        sys.path.insert(0, root_path)

    try:
        from gui.agent_composition import configure_builtin_agent_ui
        from screen_selector.selector.app import launch_main_window
        from settings_modules.settings_manager import SettingsManager
        from screen_selector.autosave_settings import (
            default_selector_autosave_path,
            selector_autosave_path,
        )
        from screen_selector.selector.persistence.data_manager import (
            AUTO_SAVE_FILENAME,
        )
        from voice_control.screph_integration.session_runtime import (
            ScrephVoiceSessionRuntime,
        )
    except Exception as e:
        logger.exception("Failed to import simplified selector app: %s", e)
        return 2

    # Create a QApplication instance explicitly so launch_main_window will not exec() here
    app = QApplication.instance() or QApplication(
        sys.argv if hasattr(sys, "argv") else []
    )

    configure_builtin_agent_ui()
    default_save_dir = os.path.join(
        default_selector_autosave_path(), "standalone_manual_saves"
    )
    os.makedirs(default_save_dir, exist_ok=True)

    settings_manager = SettingsManager.instance()
    # The Selector writes its autosave here, including a custom ui.auto_save_path.
    project_json = os.path.join(
        selector_autosave_path(settings_manager), AUTO_SAVE_FILENAME
    )
    voice_session_runtime = ScrephVoiceSessionRuntime(settings_manager)
    try:
        return _run_project_load(
            app=app,
            default_save_dir=default_save_dir,
            project_json=project_json,
            launch_main_window=launch_main_window,
            logger=logger,
            settings_manager=settings_manager,
            voice_session_runtime=voice_session_runtime,
        )
    finally:
        voice_session_runtime.close()


def _run_project_load(
    *,
    app,
    default_save_dir,
    project_json,
    launch_main_window,
    logger,
    settings_manager,
    voice_session_runtime,
):
    # Launch the main window using our QApplication instance (non-blocking)
    try:
        mw = launch_main_window(
            settings_manager=settings_manager,
            default_save_dir=default_save_dir,
            q_application_instance=app,
            voice_session_runtime=voice_session_runtime,
        )
    except Exception as e:
        logger.exception("Failed to launch main window: %s", e)
        return 3
    # launch_main_window logs its own errors and returns None.
    if mw is None:
        return 3

    # Select a sample project JSON to load
    if not os.path.exists(project_json):
        logger.error("Sample project file not found: %s", project_json)
        return 4

    # Hook into the signal to confirm load completion
    def on_loaded():
        logger.info("Project data loaded signal received from CanvasController.")

    try:
        # Avoid attribute errors if implementation changes
        if hasattr(mw, "canvas_controller") and hasattr(
            mw.canvas_controller, "project_data_loaded"
        ):
            mw.canvas_controller.project_data_loaded.connect(on_loaded)
    except Exception:
        pass

    loaded = False

    # Kick off the project load shortly after the event loop starts
    def do_load():
        nonlocal loaded
        try:
            logger.info("Calling canvas_controller.load_project(%s)", project_json)
            ok = mw.canvas_controller.load_project(project_json)
            if ok:
                loaded = True
                logger.info("Load project returned success for: %s", project_json)
            else:
                logger.error("Load project reported failure for: %s", project_json)
        except Exception as e:
            logger.exception("Exception during load_project: %s", e)

    QTimer.singleShot(100, do_load)

    def shutdown():
        try:
            mw.close()
        except Exception as e:
            logger.exception("Failed to close main window before quit: %s", e)
        app.quit()

    # Quit after a short delay to keep CI/dev runs snappy
    QTimer.singleShot(2000, shutdown)

    # Run the event loop
    rc = app.exec()
    logger.info("Qt event loop exited with code: %s", rc)
    return rc if loaded else 5


if __name__ == "__main__":
    sys.exit(main())
