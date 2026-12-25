"""Graphical interface for speech recognition."""

import logging
import sys

from PySide6.QtWidgets import QApplication


logger = logging.getLogger(__name__)


def _expose_settings_tab(window):
    recognition_widget = getattr(window, "recognition_widget", None)
    settings_tab = getattr(recognition_widget, "settings_tab", None)
    if settings_tab is None:
        raise RuntimeError(
            "SpeechRecognitionWindow does not expose recognition_widget.settings_tab"
        )
    window.settings_tab = settings_tab
    return window


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is not None:
        return app

    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass
    # QtWebEngine cannot be loaded safely after QApplication exists.
    from voice_control.screph_integration.chatgpt_voice import preload_chatgpt_voice_transport

    if not preload_chatgpt_voice_transport():
        logger.warning("ChatGPT voice is unavailable: QtWebEngine could not be loaded")
    return QApplication(sys.argv)


def _apply_theme(app: QApplication) -> None:
    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass


def _configure_logging_if_needed() -> None:
    if logging.getLogger().hasHandlers():
        return

    try:
        from logging_config import ensure_logging_configured

        ensure_logging_configured(log_level=logging.INFO)
        logger.info("The global logging configuration was used")
    except ImportError:
        logging.basicConfig(level=logging.INFO)
        logger.warning(
            "The global logging configuration is unavailable, using the basic setup"
        )


def main(*, settings_manager=None, session_runtime=None):
    """Launches a separate speech recognition window."""
    _configure_logging_if_needed()
    standalone_mode = QApplication.instance() is None
    if not standalone_mode and session_runtime is None:
        raise ValueError(
            "An existing host application must inject its voice session runtime"
        )
    app = _ensure_app()
    _apply_theme(app)

    owned_session_runtime = None
    if session_runtime is None:
        if settings_manager is None:
            from settings_modules.settings_manager import SettingsManager

            settings_manager = SettingsManager.instance()
        from voice_control.screph_integration.session_runtime import (
            ScrephVoiceSessionRuntime,
        )

        owned_session_runtime = ScrephVoiceSessionRuntime(settings_manager)
        session_runtime = owned_session_runtime

    try:
        if owned_session_runtime is not None:
            app.aboutToQuit.connect(owned_session_runtime.close)

        from voice_control.screph_integration.main_window import (
            SpeechRecognitionWindow,
        )

        window = _expose_settings_tab(
            SpeechRecognitionWindow(
                settings_manager=settings_manager,
                session_runtime=session_runtime,
            )
        )
        window.show()

        if standalone_mode:
            exit_code = app.exec()
        else:
            return window
    finally:
        if owned_session_runtime is not None:
            owned_session_runtime.close()
    sys.exit(exit_code)


def run_speech_recognition_app(
    settings_manager=None,
    *,
    session_runtime=None,
):
    """Opens the speech recognition window from other modules."""
    if session_runtime is None:
        raise ValueError(
            "Embedded speech recognition requires an injected host voice "
            "session runtime"
        )
    app = _ensure_app()
    _apply_theme(app)

    from voice_control.screph_integration.main_window import SpeechRecognitionWindow

    window = _expose_settings_tab(
        SpeechRecognitionWindow(
            settings_manager=settings_manager,
            session_runtime=session_runtime,
        )
    )
    window.show()
    return window


if __name__ == "__main__":
    main()
