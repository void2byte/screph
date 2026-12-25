from typing import Any
import logging

from voice_control.runtime_settings import VoiceRecognizerRuntimeState
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class RecognizerLoader:
    """Loading/reloading the recognizer and registering the streaming callbacks."""

    @staticmethod
    def load(
        settings_manager,
        model,
        streaming_controller,
        load_yandex_recognizer_fn,
        load_yandex_backend_fn,
        load_vosk_fn,
        load_openai_fn,
        yandex_notify_cb,
        load_error_cb=None,
        load_google_fn=None,
    ) -> Any:
        recognizer = None
        runtime_state = VoiceRecognizerRuntimeState.load(settings_manager)
        recognizer_type = runtime_state.recognizer_type
        try:
            if recognizer_type == "yandex":
                if runtime_state.yandex_use_backend:
                    recognizer = load_yandex_backend_fn(settings_manager)
                else:
                    recognizer = load_yandex_recognizer_fn(
                        settings_manager, model.audio_quality
                    )

                # Register the result handlers through the controller's thread-safe bridge
                RecognizerLoader._register_streaming_callbacks(
                    recognizer, streaming_controller
                )

                # Check of the IAM token/API key and Folder ID: a hint to the user
                try:
                    yandex_notify_cb()
                except Exception:
                    pass
            elif recognizer_type == "vosk":
                recognizer = load_vosk_fn(settings_manager)

                # Register the streaming callbacks for Vosk (if supported)
                if recognizer and getattr(recognizer, "supports_streaming", False):
                    RecognizerLoader._register_streaming_callbacks(
                        recognizer, streaming_controller
                    )
                    logger.info(
                        "Streaming callbacks registered for VoskStreamingRecognizer"
                    )
            elif recognizer_type == "openai":
                recognizer = load_openai_fn(settings_manager)
            elif recognizer_type == "google":
                if load_google_fn is None:
                    raise RuntimeError("Google recognizer loader is not configured")
                recognizer = load_google_fn(settings_manager)
                RecognizerLoader._register_streaming_callbacks(
                    recognizer, streaming_controller
                )
            else:
                # Unknown type: return None
                recognizer = None
        except Exception as e:
            error_message = translate(
                "VoiceMessages",
                "Ошибка при загрузке распознавателя: {e}",
            ).format(e=e)
            logger.error(error_message)
            if load_error_cb is not None:
                try:
                    load_error_cb(error_message)
                except Exception:
                    logger.debug(
                        "Failed to notify UI about recognizer load error.",
                        exc_info=True,
                    )
            recognizer = None
        return recognizer

    @staticmethod
    def _register_streaming_callbacks(recognizer, streaming_controller):
        """Registers the streaming callbacks for the recognizer."""
        if recognizer is None:
            return

        if hasattr(recognizer, "add_partial_callback"):
            try:
                recognizer.add_partial_callback(
                    streaming_controller.get_partial_callback()
                )
            except Exception:
                pass
        if hasattr(recognizer, "add_final_callback"):
            try:
                recognizer.add_final_callback(streaming_controller.get_final_callback())
            except Exception:
                pass
        if hasattr(recognizer, "add_error_callback"):
            try:
                recognizer.add_error_callback(streaming_controller.get_error_callback())
            except Exception:
                pass
