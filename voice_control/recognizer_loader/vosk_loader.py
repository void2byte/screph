import logging
from voice_control.recognizers.vosk_recognizer import VoskSpeechRecognizer

# Импорт потокового распознавателя Vosk
try:
    from voice_control.recognizers.vosk_streaming_recognizer import (
        VoskStreamingRecognizer,
    )

    VOSK_STREAMING_AVAILABLE = True
except ImportError:
    VoskStreamingRecognizer = None
    VOSK_STREAMING_AVAILABLE = False

# Импорт локального конфига voice_control
try:
    from voice_control.utils import get_voice_control_config, resolve_vosk_settings

    _LOCAL_CONFIG_AVAILABLE = True
except ImportError:
    get_voice_control_config = None
    resolve_vosk_settings = None
    _LOCAL_CONFIG_AVAILABLE = False

logger = logging.getLogger(__name__)


def load_vosk_recognizer(settings_manager):
    """Загрузка Vosk распознавателя.

    Настройки читаются из локального конфига voice_control_config.json.
    Legacy ключи читаются только через централизованный compatibility helper.

    Поддерживаемые режимы:
    - batch (по умолчанию): пакетное распознавание через VoskSpeechRecognizer
    - streaming: потоковое real-time распознавание через VoskStreamingRecognizer
    """
    local_config = None
    if _LOCAL_CONFIG_AVAILABLE:
        try:
            local_config = get_voice_control_config()
        except Exception as e:
            logger.warning(f"Не удалось загрузить локальный конфиг: {e}")

    if resolve_vosk_settings is None:
        logger.error("resolve_vosk_settings недоступен")
        return None

    vosk_settings, legacy_keys = resolve_vosk_settings(
        settings_manager,
        config_helper=local_config,
        default_mode="batch",
    )
    if legacy_keys:
        logger.warning(
            "Используются legacy настройки Vosk: %s. Нужна миграция на voice_recognition.vosk",
            ", ".join(legacy_keys),
        )
    else:
        logger.debug(f"Настройки Vosk: {vosk_settings}")

    model_path = vosk_settings.get("model_path", "")
    language = vosk_settings.get("language", "ru")
    sample_rate = vosk_settings.get("sample_rate", 16000)
    mode = vosk_settings.get("mode", "batch")  # batch | streaming

    if not model_path:
        logger.warning("Путь к модели Vosk не указан в настройках")
        return None

    # Настройки пунктуации
    punctuation_enabled = vosk_settings.get("punctuation_enabled", False)
    punctuation_model_path = vosk_settings.get("punctuation_model_path", "")

    config = {
        "model_path": model_path,
        "language": language,
        "sample_rate": sample_rate,
        "punctuation_enabled": punctuation_enabled,
        "punctuation_model_path": punctuation_model_path,
    }

    logger.info(f"Конфигурация для Vosk распознавателя (mode={mode}): {config}")

    # Выбор режима работы
    if mode == "streaming":
        if VOSK_STREAMING_AVAILABLE:
            logger.info("Загрузка VoskStreamingRecognizer (потоковый режим)")
            return VoskStreamingRecognizer(config)
        else:
            logger.warning(
                "VoskStreamingRecognizer недоступен, используется batch-режим. "
                "Проверьте наличие файла vosk_streaming_recognizer.py"
            )

    return VoskSpeechRecognizer(config)
