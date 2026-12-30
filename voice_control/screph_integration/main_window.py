"""Screph-integrated speech recognition window."""

import logging

from PySide6.QtWidgets import (
    QDialog,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QPushButton,
)
from PySide6.QtCore import QCoreApplication, Slot

from settings_modules.tabs.main_settings_tab import MainSettingsTab
from voice_control.ui.settings_tab import SettingsTabRecognizer
from voice_control.ui.settings_tab_models import VoiceMainSettingsService
from voice_control.ui.recognition_tab import RecognitionTab
from voice_control.ui.info_tab import InfoTab
from voice_control.runtime_settings import VoiceRecognizerRuntimeState


from i18n.translation_manager import get_translation_manager
from voice_control.settings_access import get_voice_settings_backend

logger = logging.getLogger(__name__)


class SpeechRecognitionWidget(QWidget):
    """
    Widget for speech recognition.
    """

    def __init__(self, settings_manager, parent=None, *, session_runtime=None):
        """
        Initialization of the speech recognition widget.

        Args:
            settings_manager: Settings manager
            parent: Parent widget (None by default)
        """
        super().__init__(parent)
        if session_runtime is None:
            raise ValueError(
                "SpeechRecognitionWidget requires an injected host voice "
                "session runtime"
            )
        runtime_settings = getattr(
            session_runtime,
            "settings_adapter",
            None,
        )
        self.settings_manager = runtime_settings or settings_manager
        self.session_runtime = session_runtime
        self._main_settings_service = VoiceMainSettingsService(
            self.settings_manager
        )
        # Component initialization
        self.init_ui()

    def init_ui(self):
        """Initialization of the user interface."""
        # Main layout
        main_layout = QVBoxLayout(self)

        # Create the tabs
        self.tab_widget = QTabWidget()

        # Main settings tab
        self.main_settings_tab = MainSettingsTab(self.settings_manager)
        self.main_settings_tab.settings_changed.connect(self.on_main_settings_changed)

        # Settings tab
        self.settings_tab = SettingsTabRecognizer(self.settings_manager)
        self.settings_tab.settings_applied.connect(self.on_settings_applied)

        # The microphone presenter and its readiness checks are needed only
        # when the user opens the recognition tab.
        self.recognition_tab = None
        self._recognition_placeholder = QWidget(self.tab_widget)

        # Information tab
        self.info_tab = InfoTab()

        self.tab_widget.addTab(self.main_settings_tab, "")
        self.tab_widget.addTab(self.settings_tab, "")
        self.tab_widget.addTab(self._recognition_placeholder, "")
        self.tab_widget.addTab(self.info_tab, "")
        self.tab_widget.currentChanged.connect(self._on_tab_changed)

        main_layout.addWidget(self.tab_widget)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Updates the tab titles and their contents."""
        self.tab_widget.setTabText(0, self.tr("Основные"))
        self.tab_widget.setTabText(1, self.tr("Настройки"))
        self.tab_widget.setTabText(2, self.tr("Распознавание"))
        self.tab_widget.setTabText(3, self.tr("Информация"))

        # Update the translation in child tabs
        self.main_settings_tab.retranslate_ui()
        self.settings_tab.retranslate_ui()
        if self.recognition_tab is not None:
            self.recognition_tab.retranslate_ui()
        self.info_tab.retranslate_ui()

    @Slot(int)
    def _on_tab_changed(self, index: int) -> None:
        if index != 2 or self.recognition_tab is not None:
            return
        tab = RecognitionTab(
            self.settings_manager,
            session_runtime=self.session_runtime,
        )
        self.recognition_tab = tab
        self.tab_widget.removeTab(2)
        self.tab_widget.insertTab(2, tab, self.tr("Распознавание"))
        self.tab_widget.setCurrentIndex(2)
        self._recognition_placeholder.deleteLater()
        self._recognition_placeholder = None

    @Slot(dict)
    def on_main_settings_changed(self, settings):
        """
        Handler of a settings change in the main tab.

        Args:
            settings: Dictionary with the changed settings
        """
        if not self._main_settings_service.apply(settings):
            logger.warning(
                "Failed to save the main voice settings; keys=%s",
                sorted(str(key) for key in settings),
            )
            return
        logger.debug(
            "Main settings updated; keys=%s",
            sorted(str(key) for key in settings),
        )

    @Slot(object)
    def on_settings_applied(self, recognizer: object):
        """
        Settings apply handler.

        Args:
            recognizer: Speech recognizer
        """
        # Pass the recognizer to the recognition tab
        if self.recognition_tab is not None:
            self.recognition_tab.set_recognizer(recognizer)

        # Autosave refreshes the next session; it must not navigate away from
        # the settings field the user is still editing.

class SpeechRecognitionWindow(QDialog):
    """Main window for speech recognition."""

    def __init__(self, settings_manager=None, *, session_runtime=None):
        """Initialization of the main window."""
        super().__init__()
        if session_runtime is None:
            raise ValueError(
                "SpeechRecognitionWindow requires an injected host voice "
                "session runtime"
            )

        # Initialize the translation system
        if settings_manager:
            self.settings_manager = settings_manager
        else:
            self.settings_manager = get_voice_settings_backend()
        # Create the speech recognition widget
        self.recognition_widget = SpeechRecognitionWidget(
            self.settings_manager,
            session_runtime=session_runtime,
        )
        self.finished.connect(self._on_window_finished)
        # The embedded voice widget needs compatible direct access to
        # subscribe to the live settings of the current window.
        self.settings_tab = self.recognition_widget.settings_tab

        self.translation_manager = get_translation_manager(
            settings_manager=self.settings_manager
        )
        self.translation_manager.language_changed.connect(self.retranslate_ui)

        # Window setup
        self.setWindowTitle(
            QCoreApplication.translate("SpeechRecognitionWindow", "Распознавание речи")
        )
        self.setMinimumSize(800, 600)

        # Create the control buttons
        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.accept)
        self.open_vosk_settings_button = QPushButton()
        self.open_vosk_settings_button.clicked.connect(
            self.open_selected_provider_settings
        )
        self.recognition_widget.settings_tab.settings_applied.connect(
            lambda _recognizer: self._update_provider_settings_button()
        )

        # Main layout
        layout = QVBoxLayout(self)
        layout.addWidget(self.recognition_widget)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(self.open_vosk_settings_button)
        btn_row.addWidget(self.close_button)
        layout.addLayout(btn_row)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Updates all texts in the window."""
        self.setWindowTitle(
            QCoreApplication.translate("SpeechRecognitionWindow", "Распознавание речи")
        )
        self.close_button.setText(self.tr("Закрыть"))
        self._update_provider_settings_button()

        self.recognition_widget.retranslate_ui()
        logger.info(
            f"Voice recognition interface language changed to {self.translation_manager.get_current_language()}"
        )

    def _open_provider_settings(self, provider_id: str) -> None:
        try:
            self.recognition_widget.tab_widget.setCurrentIndex(1)
            st = getattr(self.recognition_widget, "settings_tab", None)
            if (
                st
                and hasattr(st, "recognizer_type_combo")
                and hasattr(st, "settings_pages")
                and hasattr(st, "stacked_widget")
            ):
                idx = st.recognizer_type_combo.findData(provider_id)
                if idx != -1:
                    st.recognizer_type_combo.setCurrentIndex(idx)
                page = st.settings_pages.get(provider_id)
                if page:
                    st.stacked_widget.setCurrentWidget(page)
        except Exception:
            pass

    def open_vosk_settings(self):
        self._open_provider_settings("vosk")

    def open_selected_provider_settings(self):
        selection = VoiceRecognizerRuntimeState.load(self.settings_manager)
        self._open_provider_settings(selection.recognizer_type)

    def _update_provider_settings_button(self) -> None:
        try:
            provider_id = VoiceRecognizerRuntimeState.load(
                self.settings_manager
            ).recognizer_type
        except Exception:
            provider_id = "vosk"
        provider = {
            "vosk": "Vosk",
            "yandex": "Yandex",
            "google": "Google",
            "openai": "OpenAI",
            "chatgpt": "ChatGPT / Codex",
        }.get(provider_id, provider_id)
        self.open_vosk_settings_button.setText(
            self.tr("Настройки {provider}").format(provider=provider)
        )

    @Slot(int)
    def _on_window_finished(self, _result: int) -> None:
        cancel = getattr(self.recognition_widget.recognition_tab, "cancel_voice_session", None)
        if callable(cancel):
            cancel()
