import sys
import os
import logging
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, QSize
from PySide6.QtGui import QPixmap, QColor

# Ensure logs are visible
logging.basicConfig(level=logging.DEBUG, format="[%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def make_colored_pixmap(size: QSize, color: QColor) -> QPixmap:
    pm = QPixmap(size)
    pm.fill(color)
    return pm


def main():
    # Ensure project root is on sys.path
    root_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if root_path not in sys.path:
        sys.path.insert(0, root_path)

    # Create app
    app = QApplication.instance() or QApplication(sys.argv)

    from gui.agent_composition import configure_builtin_agent_ui
    from screen_selector.selector.app import launch_main_window
    from settings_modules.settings_manager import SettingsManager
    from voice_control.screph_integration.session_runtime import (
        ScrephVoiceSessionRuntime,
    )

    configure_builtin_agent_ui()
    settings_manager = SettingsManager.instance()
    voice_session_runtime = ScrephVoiceSessionRuntime(settings_manager)
    try:
        window = launch_main_window(
            settings_manager=settings_manager,
            q_application_instance=app,
            voice_session_runtime=voice_session_runtime,
        )

        # Ensure window is shown
        window.show()

        def start_sequence():
            logger.info("Toggling magnifier ON")
            try:
                window.ui_manager.toggle_magnifier(True)
            except Exception as e:
                logger.error(f"Failed to toggle magnifier: {e}")

            # Determine a reasonable pixmap size
            size = window.canvas_view.size()
            if not size.isValid() or size.isEmpty():
                size = QSize(800, 600)

            # Set first frame (red)
            red_pm = make_colored_pixmap(size, QColor("red"))
            logger.info("Setting RED base image via CanvasController")
            window.canvas_controller.set_base_image(red_pm)

            # After 300ms, set second frame (green)
            def set_green():
                green_pm = make_colored_pixmap(size, QColor("green"))
                logger.info("Setting GREEN base image via CanvasController")
                window.canvas_controller.set_base_image(green_pm)

                # After another 300ms, exit
                QTimer.singleShot(400, app.quit)

            QTimer.singleShot(300, set_green)

        QTimer.singleShot(200, start_sequence)

        return app.exec()
    finally:
        voice_session_runtime.close()


if __name__ == "__main__":
    main()
