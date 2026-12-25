import logging
from PySide6.QtCore import QObject, Signal
from voice_control.settings_access import get_voice_settings_backend
from voice_control.runtime_settings import VoiceAnnotationRuntimeSettings

logger = logging.getLogger(__name__)

DEFAULT_MAX_DURATION_SEC = 300


class VoiceAnnotationModel(QObject):
    # Signals for change notification
    text_changed = Signal(str)
    is_recording_changed = Signal(bool)
    is_recognizing_changed = Signal(bool)
    error_message_changed = Signal(str)
    settings_loaded = Signal()

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)
        self.settings_manager = (
            settings_manager
            if settings_manager is not None
            else get_voice_settings_backend()
        )
        self._current_text = ""
        self._is_recording = False
        self._is_recognizing = False
        self._error_message = ""
        self._annotation_emitted_once = False

        # Default settings (will be overwritten on load)
        self.max_duration_sec = DEFAULT_MAX_DURATION_SEC
        self.auto_recognition_enabled = True
        self.audio_quality = "medium"
        self.vosk_model_size = "small"

        self.load_settings()

    @property
    def current_text(self) -> str:
        return self._current_text

    @current_text.setter
    def current_text(self, value: str):
        if self._current_text != value:
            self._current_text = value
            self.text_changed.emit(self._current_text)

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @is_recording.setter
    def is_recording(self, value: bool):
        if self._is_recording != value:
            self._is_recording = value
            self.is_recording_changed.emit(self._is_recording)

    @property
    def is_recognizing(self) -> bool:
        return self._is_recognizing

    @is_recognizing.setter
    def is_recognizing(self, value: bool):
        if self._is_recognizing != value:
            self._is_recognizing = value
            self.is_recognizing_changed.emit(self._is_recognizing)

    @property
    def error_message(self) -> str:
        return self._error_message

    @error_message.setter
    def error_message(self, value: str):
        if self._error_message != value:
            self._error_message = value
            self.error_message_changed.emit(self._error_message)

    @property
    def annotation_emitted_once(self) -> bool:
        return self._annotation_emitted_once

    @annotation_emitted_once.setter
    def annotation_emitted_once(self, value: bool):
        self._annotation_emitted_once = value

    def _load_max_duration_sec(self) -> int:
        return VoiceAnnotationRuntimeSettings.load(self.settings_manager).max_duration_sec

    def load_settings(self):
        if not self.settings_manager:
            logger.warning(
                self.tr(
                    "VoiceAnnotationModel: Менеджер настроек не предоставлен. Используются значения по умолчанию."
                )
            )
            self.settings_loaded.emit()  # Report that the (default) settings are "loaded"
            return
        try:
            runtime_settings = VoiceAnnotationRuntimeSettings.load(self.settings_manager)
            self.max_duration_sec = runtime_settings.max_duration_sec
            self.auto_recognition_enabled = runtime_settings.auto_recognition_enabled
            self.audio_quality = runtime_settings.audio_quality
            self.vosk_model_size = runtime_settings.vosk_model_size

            logger.info(
                self.tr(
                    "VoiceAnnotationModel: Настройки загружены: max_duration={}, auto_rec={}, audio_quality={}"
                ).format(
                    self.max_duration_sec,
                    self.auto_recognition_enabled,
                    self.audio_quality,
                )
            )
            self.settings_loaded.emit()
        except Exception as e:
            # get_setting already logs errors, but a general log can be kept too
            logger.error(
                self.tr(
                    "VoiceAnnotationModel: Ошибка при загрузке настроек (общая): {}"
                ).format(e)
            )
            # On error, the attributes keep the default values set in __init__
            self.settings_loaded.emit()  # Emit anyway so that the UI can continue working

    def reset_state(self):
        """Resets model state to default values."""
        self.current_text = ""
        self.is_recording = False
        self.is_recognizing = False
        self.error_message = ""
        self.annotation_emitted_once = False
        logger.debug(self.tr("VoiceAnnotationModel: Состояние сброшено."))
