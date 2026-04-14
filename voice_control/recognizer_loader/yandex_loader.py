import logging
import os
from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer
from voice_control.recognizers.yandex_streaming_recognizer import (
    YandexStreamingRecognizer,
)
from voice_control.recognizers.yandex_async_recognizer import YandexAsyncRecognizer

# YandexBackendRecognizer - приватный модуль, может отсутствовать в публичной версии
try:
    from voice_control.recognizers.yandex_backend_recognizer import (
        YandexBackendRecognizer,
    )

    _YANDEX_BACKEND_AVAILABLE = True
except ImportError:
    YandexBackendRecognizer = None
    _YANDEX_BACKEND_AVAILABLE = False

# Импорт системы секретов
try:
    from secrets_config import secrets

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

logger = logging.getLogger(__name__)


def load_yandex_recognizer(settings_manager, audio_quality):
    """Загрузка Yandex распознавателя.

    Поддерживаются режимы:
    - sdk (синхронный SDK)
    - streaming (потоковый gRPC v3)
    - async (асинхронный gRPC v3)

    Секреты загружаются ТОЛЬКО из зашифрованного хранилища (secrets_config).
    """
    yandex_settings = settings_manager.get_setting("voice_recognition.yandex", {})

    # Загружаем секреты ТОЛЬКО из зашифрованного хранилища или переменных окружения
    if _SECRETS_AVAILABLE:
        api_key = secrets.get("YANDEX_API_KEY", "")
        iam_token = secrets.get("YANDEX_IAM_TOKEN", "")
        folder_id = secrets.get("YANDEX_FOLDER_ID", "")
    else:
        # Только переменные окружения если secrets_config недоступен
        api_key = os.environ.get("YANDEX_API_KEY", "")
        iam_token = os.environ.get("YC_IAM_TOKEN", "")
        folder_id = os.environ.get("YANDEX_FOLDER_ID", "")
        logger.warning(
            "secrets_config недоступен - секреты загружаются только из переменных окружения"
        )

    auth_method = yandex_settings.get("auth_method", "")
    if not auth_method:
        auth_method = "iam" if (not api_key and iam_token) else "api"

    logger.info(
        f"Загрузка Yandex распознавателя. Метод: {auth_method}; API-ключ: {'***' if api_key else 'None'}; IAM: {'set' if iam_token else 'None'}; Folder: {'set' if folder_id else 'None'}"
    )

    if auth_method == "api" and not api_key:
        logger.warning(
            "Для выбранного метода аутентификации требуется API ключ — не установлен"
        )
        return None
    if auth_method == "iam" and not iam_token:
        logger.warning(
            "Для выбранного метода аутентификации требуется IAM токен — не установлен"
        )
        return None

    language = yandex_settings.get(
        "language", yandex_settings.get("language_code", "ru-RU")
    )
    model = yandex_settings.get("model", "general")
    audio_format = yandex_settings.get(
        "audio_format", yandex_settings.get("audio_format_hint", "lpcm")
    )
    sample_rate = yandex_settings.get("sample_rate_hertz", 16000)
    mode = yandex_settings.get("mode", "sdk")  # sdk | streaming | async

    if audio_quality == "low":
        audio_format = "lpcm"
        sample_rate = 8000
    elif audio_quality == "high":
        audio_format = "oggopus"
        sample_rate = 48000

    config = {
        "api_key": api_key,
        "iam_token": iam_token,
        "folder_id": folder_id,
        "language_code": language,
        "model": model,
        "audio_format_hint": audio_format,
        "sample_rate_hertz": sample_rate,
    }

    logger.debug(f"Конфигурация для Yandex распознавателя ({mode}): {config}")
    if mode == "streaming":
        return YandexStreamingRecognizer(config)
    if mode == "async":
        return YandexAsyncRecognizer(config)
    return YandexSpeechRecognizer(config)


def load_yandex_backend_recognizer(settings_manager):
    """Загрузка Yandex распознавателя через бэкенд.

    Возвращает None если модуль YandexBackendRecognizer недоступен
    (приватный модуль, отсутствует в публичной версии).
    """
    if not _YANDEX_BACKEND_AVAILABLE:
        logger.warning("YandexBackendRecognizer недоступен (приватный модуль)")
        return None

    return YandexBackendRecognizer()


def is_yandex_backend_available() -> bool:
    """Проверяет доступность YandexBackendRecognizer."""
    return _YANDEX_BACKEND_AVAILABLE
