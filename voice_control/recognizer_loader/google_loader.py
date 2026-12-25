"""Load Google recognizers without leaking backend imports into UI."""

from __future__ import annotations

import logging
from typing import Any

from voice_control.recognizer_loader.errors import (
    RecognizerCapabilityUnavailableError,
)
from voice_control.recognizers.google_recognizer import GoogleSpeechRecognizer
from voice_control.runtime_settings import GoogleRecognizerRuntimeSettings

_GOOGLE_STREAMING_IMPORT_ERROR: Exception | None = None
try:
    from voice_control.recognizers.google_streaming_recognizer import (
        GoogleStreamingRecognizer,
    )
except Exception as exc:
    GoogleStreamingRecognizer = None
    _GOOGLE_STREAMING_IMPORT_ERROR = exc

_GOOGLE_ASYNC_IMPORT_ERROR: Exception | None = None
try:
    from voice_control.recognizers.google_async_recognizer import (
        GoogleAsyncRecognizer,
    )
except Exception as exc:
    GoogleAsyncRecognizer = None
    _GOOGLE_ASYNC_IMPORT_ERROR = exc

_GOOGLE_BACKEND_IMPORT_ERROR: Exception | None = None
try:
    from voice_control.recognizers.google_backend_recognizer import (
        GoogleBackendRecognizer,
    )
except Exception as exc:
    GoogleBackendRecognizer = None
    _GOOGLE_BACKEND_IMPORT_ERROR = exc


logger = logging.getLogger(__name__)


def _build_google_config(settings_manager: Any) -> dict[str, Any]:
    runtime_settings = GoogleRecognizerRuntimeSettings.load(settings_manager)
    return runtime_settings.to_loader_config()


def create_google_recognizer(config: dict[str, Any]) -> Any:
    mode = str(config.get("mode", "sdk") or "sdk")
    use_backend = bool(config.get("use_backend", False))

    if use_backend:
        if GoogleBackendRecognizer is not None:
            logger.info("Loading Google backend recognizer")
            return GoogleBackendRecognizer()
        error = _capability_unavailable(
            capability="backend",
            import_error=_GOOGLE_BACKEND_IMPORT_ERROR,
        )
        logger.error("Google backend recognizer is unavailable: %s", error)
        raise error from _GOOGLE_BACKEND_IMPORT_ERROR

    if mode == "streaming":
        if GoogleStreamingRecognizer is None:
            error = _capability_unavailable(
                capability="streaming",
                import_error=_GOOGLE_STREAMING_IMPORT_ERROR,
            )
            logger.error(
                "Google streaming recognizer is unavailable: %s",
                error,
            )
            raise error from _GOOGLE_STREAMING_IMPORT_ERROR
        return GoogleStreamingRecognizer(config)
    if mode == "async":
        if GoogleAsyncRecognizer is None:
            error = _capability_unavailable(
                capability="async",
                import_error=_GOOGLE_ASYNC_IMPORT_ERROR,
            )
            logger.error("Google async recognizer is unavailable: %s", error)
            raise error from _GOOGLE_ASYNC_IMPORT_ERROR
        return GoogleAsyncRecognizer(config)

    return GoogleSpeechRecognizer(config=config)


def _capability_unavailable(
    *,
    capability: str,
    import_error: Exception | None,
) -> RecognizerCapabilityUnavailableError:
    detail = "requested runtime class is unavailable"
    if import_error is not None:
        detail = f"{type(import_error).__name__}: {import_error}"
    return RecognizerCapabilityUnavailableError(
        recognizer="google",
        capability=capability,
        detail=detail,
    )


def load_google_recognizer(settings_manager: Any) -> Any:
    """Create a Google recognizer from persisted voice settings."""

    config = _build_google_config(settings_manager)
    logger.info(
        "Loading Google recognizer with mode=%s, backend=%s",
        config.get("mode"),
        config.get("use_backend"),
    )
    return create_google_recognizer(config)
