from typing import Any
import logging

logger = logging.getLogger(__name__)


class RecognizerLoader:
    """Р—Р°РіСЂСѓР·РєР°/РїРµСЂРµР·Р°РіСЂСѓР·РєР° СЂР°СЃРїРѕР·РЅР°РІР°С‚РµР»СЏ Рё СЂРµРіРёСЃС‚СЂР°С†РёСЏ РєРѕР»Р±СЌРєРѕРІ СЃС‚СЂРёРјРёРЅРіР°."""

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
        recognizer_type = settings_manager.get_setting(
            "voice_recognition.recognizer_type", "vosk"
        )
        try:
            if recognizer_type == "yandex":
                yandex_settings = settings_manager.get_setting(
                    "voice_recognition.yandex", {}
                )
                use_backend = yandex_settings.get("use_backend", False)
                if use_backend:
                    recognizer = load_yandex_backend_fn(settings_manager)
                else:
                    recognizer = load_yandex_recognizer_fn(
                        settings_manager, model.audio_quality
                    )

                # Р РµРіРёСЃС‚СЂРёСЂСѓРµРј РѕР±СЂР°Р±РѕС‚С‡РёРєРё СЂРµР·СѓР»СЊС‚Р°С‚РѕРІ С‡РµСЂРµР· РїРѕС‚РѕРєРѕР±РµР·РѕРїР°СЃРЅС‹Р№ РјРѕСЃС‚ РєРѕРЅС‚СЂРѕР»Р»РµСЂР°
                RecognizerLoader._register_streaming_callbacks(
                    recognizer, streaming_controller
                )

                # РџСЂРѕРІРµСЂРєР° IAM-С‚РѕРєРµРЅР°/API-РєР»СЋС‡Р° Рё Folder ID вЂ” РїРѕРґСЃРєР°Р·РєР° РїРѕР»СЊР·РѕРІР°С‚РµР»СЋ
                try:
                    yandex_notify_cb()
                except Exception:
                    pass
            elif recognizer_type == "vosk":
                recognizer = load_vosk_fn(settings_manager)

                # Р РµРіРёСЃС‚СЂРёСЂСѓРµРј РєРѕР»Р±РµРєРё СЃС‚СЂРёРјРёРЅРіР° РґР»СЏ Vosk (РµСЃР»Рё РїРѕРґРґРµСЂР¶РёРІР°РµС‚СЃСЏ)
                if recognizer and getattr(recognizer, "supports_streaming", False):
                    RecognizerLoader._register_streaming_callbacks(
                        recognizer, streaming_controller
                    )
                    logger.info(
                        "Р—Р°СЂРµРіРёСЃС‚СЂРёСЂРѕРІР°РЅС‹ РєРѕР»Р±РµРєРё СЃС‚СЂРёРјРёРЅРіР° РґР»СЏ VoskStreamingRecognizer"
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
                # РќРµРёР·РІРµСЃС‚РЅС‹Р№ С‚РёРї вЂ” РІРѕР·РІСЂР°С‰Р°РµРј None
                recognizer = None
        except Exception as e:
            error_message = f"РћС€РёР±РєР° РїСЂРё Р·Р°РіСЂСѓР·РєРµ СЂР°СЃРїРѕР·РЅР°РІР°С‚РµР»СЏ: {e}"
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
        """Р РµРіРёСЃС‚СЂРёСЂСѓРµС‚ РєРѕР»Р±РµРєРё СЃС‚СЂРёРјРёРЅРіР° РґР»СЏ СЂР°СЃРїРѕР·РЅР°РІР°С‚РµР»СЏ."""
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
