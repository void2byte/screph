import logging

from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer
from voice_control.recognizers.yandex_streaming_recognizer import (
    YandexStreamingRecognizer,
)
from voice_control.recognizers.yandex_async_recognizer import YandexAsyncRecognizer
from voice_control.runtime_settings import YandexRecognizerRuntimeSettings
from voice_control.utils.safe_logging import safe_config_summary
from voice_control.recognizers.screph_cloud_speech_recognizer import (
    ScrephCloudSpeechRecognizer,
)

logger = logging.getLogger(__name__)


def load_yandex_recognizer(settings_manager, audio_quality):
    """Loading the Yandex recognizer.

    Supported modes:
    - sdk (synchronous SDK)
    - streaming (streaming gRPC v3)
    - async (asynchronous gRPC v3)

    Secrets are loaded ONLY from the encrypted storage (secrets_config).
    """
    yandex_settings = YandexRecognizerRuntimeSettings.load(settings_manager)

    logger.info(
        "Loading the Yandex recognizer. Method: %s; API key: %s; IAM: %s; Folder: %s",
        yandex_settings.auth_method,
        "***" if yandex_settings.api_key else "None",
        "set" if yandex_settings.iam_token else "None",
        "set" if yandex_settings.folder_id else "None",
    )

    if yandex_settings.auth_method == "api" and not yandex_settings.api_key:
        logger.warning(
            "The selected authentication method requires an API key, which is not set"
        )
        return None
    if yandex_settings.auth_method == "iam" and not yandex_settings.iam_token:
        logger.warning(
            "The selected authentication method requires an IAM token, which is not set"
        )
        return None

    config = yandex_settings.to_loader_config(audio_quality)

    logger.debug(
        "Configuration for the Yandex recognizer (%s): %s",
        yandex_settings.mode,
        safe_config_summary(
            config,
            allowed_keys=(
                "language_code",
                "model",
                "audio_format_hint",
                "sample_rate_hertz",
            ),
        ),
    )
    if yandex_settings.mode == "streaming":
        return YandexStreamingRecognizer(config)
    if yandex_settings.mode == "async":
        return YandexAsyncRecognizer(config)
    return YandexSpeechRecognizer(config)


def load_yandex_backend_recognizer(settings_manager):
    """Load the versioned Screph Cloud speech adapter."""
    get_setting = getattr(settings_manager, "get_setting", None)
    if not callable(get_setting):
        raise ValueError("Screph Cloud speech requires an injected settings manager")

    def read_setting(key, default, expected_type):
        try:
            value = get_setting(key, default, expected_type=expected_type)
        except TypeError:
            value = get_setting(key, default)
        return default if value is None else value

    return ScrephCloudSpeechRecognizer(
        {
            "settings_manager": settings_manager,
            "language_code": read_setting(
                "voice_recognition.yandex.language_code", "ru-RU", str
            ),
            "model": read_setting("voice_recognition.yandex.model", "general", str),
            "audio_format_hint": read_setting(
                "voice_recognition.yandex.audio_format", "lpcm", str
            ),
            "sample_rate_hertz": read_setting(
                "voice_recognition.yandex.sample_rate_hertz", 16000, int
            ),
        }
    )


def is_yandex_backend_available() -> bool:
    return True
