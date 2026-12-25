import logging
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QThread

from voice_control.recognizers.openai_recognizer import OpenAISpeechRecognizer


class TestOpenAIRecognizer(unittest.TestCase):
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_init_raises_when_speech_models_are_not_visible(
        self,
        mock_resolve_key,
        mock_list_models,
    ):
        mock_resolve_key.return_value = SimpleNamespace(
            api_key="test-key",  # pragma: allowlist secret
            source="llm_openai_profile",
        )
        mock_list_models.return_value = (
            [],
            "OpenAI key is valid, but speech models are not visible via /v1/models.",
        )

        with self.assertRaises(ValueError):
            OpenAISpeechRecognizer({"model": "whisper-1", "language": "ru"})

    @patch("litellm.transcription")
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_recognize_audio_data_success(
        self,
        mock_resolve_key,
        mock_list_models,
        mock_transcription,
    ):
        mock_resolve_key.return_value = SimpleNamespace(
            api_key="test-key",  # pragma: allowlist secret
            source="voice_override",
        )
        mock_list_models.return_value = (["whisper-1"], "")

        mock_transcription.return_value = MagicMock(text="hello from openai")

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "whisper-1",
                "language": "en",
                "use_separate_key": True,
                "voice_api_key_override": "override-key",  # pragma: allowlist secret
            }
        )
        result = recognizer.recognize_audio_data(
            audio_data=b"\x01\x00\x02\x00" * 100,
            sample_rate=16000,
            channels=1,
            sample_width=2,
        )

        self.assertEqual(result, [{"text": "hello from openai", "confidence": 1.0, "words": []}])
        mock_transcription.assert_called_once()
        self.assertEqual(
            mock_transcription.call_args.kwargs["model"],
            "openai/whisper-1",
        )
        self.assertEqual(mock_transcription.call_args.kwargs["language"], "en")
        self.assertEqual(mock_transcription.call_args.kwargs["file"][0], "audio.wav")
        self.assertEqual(
            mock_transcription.call_args.kwargs["api_key"],
            "test-key",
        )

    @patch("litellm.transcription")
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_recognize_audio_data_raises_quota_error(
        self,
        mock_resolve_key,
        mock_list_models,
        mock_transcription,
    ):
        mock_resolve_key.return_value = SimpleNamespace(
            api_key="test-key",  # pragma: allowlist secret
            source="llm_openai_profile",
        )
        mock_list_models.return_value = (["whisper-1"], "")

        error = RuntimeError(
            "You exceeded your current quota, please check your plan and billing details."
        )
        error.status_code = 429
        mock_transcription.side_effect = error

        recognizer = OpenAISpeechRecognizer({"model": "whisper-1", "language": "auto"})

        with self.assertRaises(RuntimeError) as exc_info:
            recognizer.recognize_audio_data(
                audio_data=b"\x01\x00\x02\x00" * 100,
                sample_rate=16000,
                channels=1,
                sample_width=2,
            )

        error_message = str(exc_info.exception).lower()
        self.assertIn("429", error_message)
        self.assertIn("quota", error_message)
        self.assertIn("billing", error_message)
        self.assertIn("status=quota", error_message)
        self.assertIn("provider=openai", error_message)

    @patch("litellm.transcription")
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_recognize_audio_data_auto_language_omits_language_hint(
        self,
        mock_resolve_key,
        mock_list_models,
        mock_transcription,
    ):
        mock_resolve_key.return_value = SimpleNamespace(
            api_key="test-key",  # pragma: allowlist secret
            source="llm_openai_profile",
        )
        mock_list_models.return_value = (["whisper-1"], "")

        mock_transcription.return_value = MagicMock(text="hello from openai")

        recognizer = OpenAISpeechRecognizer({"model": "whisper-1", "language": "auto"})
        recognizer.recognize_audio_data(
            audio_data=b"\x01\x00\x02\x00" * 100,
            sample_rate=16000,
            channels=1,
            sample_width=2,
        )

        self.assertNotIn("language", mock_transcription.call_args.kwargs)

    @patch("litellm.transcription")
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_litellm_payload_logging_is_suppressed_during_transcription(
        self,
        mock_resolve_key,
        mock_list_models,
        mock_transcription,
    ):
        import litellm
        import litellm._logging as litellm_logging

        mock_resolve_key.return_value = SimpleNamespace(
            api_key="test-key",  # pragma: allowlist secret
            source="llm_openai_profile",
        )
        mock_list_models.return_value = (["whisper-1"], "")

        previous = {
            "set_verbose": litellm.set_verbose,
            "turn_off_message_logging": litellm.turn_off_message_logging,
            "suppress_debug_info": litellm.suppress_debug_info,
            "logging_set_verbose": litellm_logging.set_verbose,
            "logger_level": litellm_logging.verbose_logger.level,
            "logger_disabled": litellm_logging.verbose_logger.disabled,
        }

        def fake_transcription(**_kwargs):
            self.assertFalse(litellm.set_verbose)
            self.assertTrue(litellm.turn_off_message_logging)
            self.assertTrue(litellm.suppress_debug_info)
            self.assertFalse(litellm_logging.set_verbose)
            self.assertEqual(litellm_logging.verbose_logger.level, logging.WARNING)
            self.assertTrue(litellm_logging.verbose_logger.disabled)
            return MagicMock(text="hello without payload log")

        try:
            litellm.set_verbose = True
            litellm.turn_off_message_logging = False
            litellm.suppress_debug_info = False
            litellm_logging.set_verbose = True
            litellm_logging.verbose_logger.disabled = False
            litellm_logging.verbose_logger.setLevel(logging.DEBUG)
            mock_transcription.side_effect = fake_transcription

            recognizer = OpenAISpeechRecognizer(
                {"model": "whisper-1", "language": "auto"}
            )
            result = recognizer.recognize_audio_data(
                audio_data=b"\x01\x00\x02\x00" * 100,
                sample_rate=16000,
                channels=1,
                sample_width=2,
            )
            restored = {
                "set_verbose": litellm.set_verbose,
                "turn_off_message_logging": litellm.turn_off_message_logging,
                "suppress_debug_info": litellm.suppress_debug_info,
                "logging_set_verbose": litellm_logging.set_verbose,
                "logger_level": litellm_logging.verbose_logger.level,
                "logger_disabled": litellm_logging.verbose_logger.disabled,
            }
        finally:
            litellm.set_verbose = previous["set_verbose"]
            litellm.turn_off_message_logging = previous["turn_off_message_logging"]
            litellm.suppress_debug_info = previous["suppress_debug_info"]
            litellm_logging.set_verbose = previous["logging_set_verbose"]
            litellm_logging.verbose_logger.setLevel(previous["logger_level"])
            litellm_logging.verbose_logger.disabled = previous["logger_disabled"]

        self.assertEqual(
            result,
            [{"text": "hello without payload log", "confidence": 1.0, "words": []}],
        )
        self.assertEqual(restored["set_verbose"], True)
        self.assertEqual(restored["turn_off_message_logging"], False)
        self.assertEqual(restored["suppress_debug_info"], False)
        self.assertEqual(restored["logging_set_verbose"], True)
        self.assertEqual(restored["logger_level"], logging.DEBUG)
        self.assertEqual(restored["logger_disabled"], False)

    @patch("litellm.transcription")
    @patch("voice_control.recognizers.openai_recognizer.list_visible_openai_speech_models")
    @patch("voice_control.recognizers.openai_recognizer.resolve_openai_voice_api_key")
    def test_non_openai_model_skips_openai_key_resolution(
        self,
        mock_resolve_key,
        mock_list_models,
        mock_transcription,
    ):
        mock_transcription.return_value = MagicMock(text="hello from deepgram")

        recognizer = OpenAISpeechRecognizer(
            {"model": "deepgram/nova-2", "language": "en"}
        )
        result = recognizer.recognize_audio_data(
            audio_data=b"\x01\x00\x02\x00" * 100,
            sample_rate=16000,
            channels=1,
            sample_width=2,
        )

        self.assertEqual(result, [{"text": "hello from deepgram", "confidence": 1.0, "words": []}])
        mock_resolve_key.assert_not_called()
        mock_list_models.assert_not_called()
        self.assertEqual(mock_transcription.call_args.kwargs["model"], "deepgram/nova-2")
        self.assertNotIn("api_key", mock_transcription.call_args.kwargs)

    @patch("litellm.transcription")
    def test_non_openai_error_is_classified_in_runtime_message(
        self,
        mock_transcription,
    ):
        error = RuntimeError("Invalid API key")
        error.status_code = 401
        mock_transcription.side_effect = error

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "groq/whisper-large-v3",
                "custom_llm_provider": "groq",
                "provider_api_key": "secret",  # pragma: allowlist secret
            }
        )

        with self.assertRaises(RuntimeError) as exc_info:
            recognizer.recognize_audio_data(
                audio_data=b"\x01\x00\x02\x00" * 100,
                sample_rate=16000,
                channels=1,
                sample_width=2,
            )

        error_message = str(exc_info.exception).lower()
        self.assertIn("status=auth", error_message)
        self.assertIn("provider=groq", error_message)
        self.assertIn("groq/whisper-large-v3", error_message)

    @patch("voice_control.recognizers.openai_recognizer.logger.error")
    @patch.object(OpenAISpeechRecognizer, "_show_runtime_error_dialog")
    @patch("litellm.transcription")
    def test_runtime_error_is_logged_once_at_public_api_boundary(
        self,
        mock_transcription,
        mock_show_dialog,
        mock_logger_error,
    ):
        error = RuntimeError("Invalid API key")
        error.status_code = 401
        mock_transcription.side_effect = error

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "groq/whisper-large-v3",
                "custom_llm_provider": "groq",
                "provider_api_key": "secret",  # pragma: allowlist secret
            }
        )

        with self.assertRaises(RuntimeError):
            recognizer.recognize_audio_data(
                audio_data=b"\x01\x00\x02\x00" * 100,
                sample_rate=16000,
                channels=1,
                sample_width=2,
            )

        self.assertEqual(mock_logger_error.call_count, 1)
        self.assertEqual(
            mock_logger_error.call_args.args[0],
            "OpenAI speech in-memory recognition failed: %s",
        )
        self.assertIn(
            "Speech transcription failed [status=auth, provider=groq",
            str(mock_logger_error.call_args.args[1]),
        )
        mock_show_dialog.assert_called_once()

    @patch("PySide6.QtWidgets.QMessageBox")
    @patch("PySide6.QtWidgets.QApplication")
    def test_runtime_error_dialog_opens_openai_settings(
        self,
        mock_application,
        mock_message_box_class,
    ):
        settings_host = MagicMock()
        mock_application.instance.return_value = SimpleNamespace(
            thread=QThread.currentThread,
            activeWindow=lambda: None,
            property=lambda _name: False,
        )
        message_box = MagicMock()
        open_settings_button = object()
        finished_callbacks = []
        message_box.finished.connect.side_effect = finished_callbacks.append
        message_box.addButton.side_effect = [open_settings_button, object()]
        message_box.clickedButton.return_value = open_settings_button
        mock_message_box_class.return_value = message_box

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "groq/whisper-large-v3",
                "custom_llm_provider": "groq",
                "provider_api_key": "secret",  # pragma: allowlist secret
                "parent_widget": settings_host,
            }
        )

        recognizer._show_runtime_error_dialog("full details")

        message_box.setWindowTitle.assert_called_once_with("Ошибка распознавания речи")
        message_box.setText.assert_called_once_with(
            "Не удалось распознать речь через OpenAI Speech / LiteLLM."
        )
        message_box.setDetailedText.assert_called_once_with("full details")
        message_box.show.assert_called_once_with()
        self.assertEqual(len(finished_callbacks), 1)
        finished_callbacks[0](0)
        settings_host.open_openai_settings.assert_called_once_with()

    @patch("PySide6.QtCore.QThread")
    @patch("PySide6.QtWidgets.QMessageBox")
    @patch("PySide6.QtWidgets.QApplication")
    def test_runtime_error_dialog_is_not_shown_from_worker_thread(
        self,
        mock_application,
        mock_message_box_class,
        mock_qthread,
    ):
        gui_thread = object()
        worker_thread = object()
        settings_host = MagicMock()
        mock_application.instance.return_value = SimpleNamespace(
            thread=lambda: gui_thread,
            activeWindow=lambda: settings_host,
        )
        mock_qthread.currentThread.return_value = worker_thread

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "groq/whisper-large-v3",
                "custom_llm_provider": "groq",
                "provider_api_key": "secret",  # pragma: allowlist secret
                "parent_widget": settings_host,
            }
        )

        recognizer._show_runtime_error_dialog("full details")

        mock_message_box_class.assert_not_called()
        settings_host.open_openai_settings.assert_not_called()

    @patch("PySide6.QtWidgets.QMessageBox")
    @patch("PySide6.QtWidgets.QApplication")
    def test_runtime_error_dialog_requires_explicit_parent_widget(
        self,
        mock_application,
        mock_message_box_class,
    ):
        settings_host = MagicMock()
        mock_application.instance.return_value = SimpleNamespace(
            thread=lambda: None,
            activeWindow=lambda: settings_host,
        )

        recognizer = OpenAISpeechRecognizer(
            {
                "model": "groq/whisper-large-v3",
                "custom_llm_provider": "groq",
                "provider_api_key": "secret",  # pragma: allowlist secret
            }
        )

        recognizer._show_runtime_error_dialog("full details")

        mock_message_box_class.assert_not_called()
        settings_host.open_openai_settings.assert_not_called()


if __name__ == "__main__":
    unittest.main()
