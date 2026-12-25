import unittest
from unittest.mock import MagicMock, patch

from voice_control.utils.openai_speech import (
    get_litellm_provider_id,
    invalidate_openai_speech_cache,
    list_visible_openai_speech_models,
    resolve_litellm_provider_api_key,
    resolve_openai_speech_model,
    resolve_openai_voice_api_key,
)


class TestOpenAISpeechHelpers(unittest.TestCase):
    def setUp(self):
        invalidate_openai_speech_cache()

    @patch("voice_control.utils.openai_speech.get_secret")
    def test_resolve_openai_voice_key_prefers_override(self, mock_get_secret):
        mock_get_secret.side_effect = lambda key, default="": {
            "VOICE_OPENAI_API_KEY": "voice-secret",  # pragma: allowlist secret
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "llm-profile-secret",  # pragma: allowlist secret
        }.get(key, default)

        resolution = resolve_openai_voice_api_key(
            use_separate_key=True,
            override_key="override-secret",
        )

        self.assertEqual(resolution.api_key, "override-secret")
        self.assertEqual(resolution.source, "voice_override")

    @patch("voice_control.utils.openai_speech.get_secret")
    def test_resolve_openai_voice_key_prefers_llm_profile_key(self, mock_get_secret):
        mock_get_secret.side_effect = lambda key, default="": {
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "fresh-llm-profile-secret",  # pragma: allowlist secret
        }.get(key, default)

        resolution = resolve_openai_voice_api_key(use_separate_key=False)

        self.assertEqual(resolution.api_key, "fresh-llm-profile-secret")
        self.assertEqual(resolution.source, "llm_openai_profile")

    @patch("voice_control.utils.openai_speech.get_secret")
    def test_resolve_openai_voice_key_ignores_removed_legacy_key(
        self, mock_get_secret
    ):
        removed_legacy_key = "OPENAI" + "_API_KEY"
        mock_get_secret.side_effect = lambda key, default="": {
            removed_legacy_key: "legacy-secret",  # pragma: allowlist secret
        }.get(key, default)

        resolution = resolve_openai_voice_api_key(use_separate_key=False)

        self.assertEqual(resolution.api_key, "")
        self.assertEqual(resolution.source, "missing")

    @patch("voice_control.utils.openai_speech.requests.get")
    def test_list_visible_models_uses_server_order_for_speech_like_models(
        self,
        mock_get,
    ):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "data": [
                {"id": "gpt-4.1-transcribe"},
                {"id": "gpt-4o"},
                {"id": "gpt-live-transcribe"},
                {"id": "whisper-1"},
            ]
        }
        mock_get.return_value = response

        models, error_message = list_visible_openai_speech_models(
            "test-openai-key",
            force_refresh=True,
        )

        self.assertEqual(models, ["gpt-4.1-transcribe", "whisper-1"])
        self.assertEqual(error_message, "")
        mock_get.assert_called_once()

    def test_resolve_openai_speech_model_auto_uses_first_visible_model(self):
        resolved_model = resolve_openai_speech_model(
            "auto",
            ["gpt-4o-transcribe", "whisper-1"],
        )

        self.assertEqual(resolved_model, "gpt-4o-transcribe")

    @patch("voice_control.utils.openai_speech.get_secret")
    def test_resolve_litellm_provider_key_uses_provider_specific_secret(
        self, mock_get_secret
    ):
        mock_get_secret.side_effect = lambda key, default="": {
            "VOICE_GROQ_API_KEY": "groq-voice-secret",
            "GROQ_API_KEY": "groq-env-secret",
        }.get(key, default)

        resolution = resolve_litellm_provider_api_key(model_id="groq/whisper-large-v3")

        self.assertEqual(resolution.provider_id, "groq")
        self.assertEqual(resolution.api_key, "groq-voice-secret")
        self.assertEqual(resolution.source, "provider_secret")
        self.assertEqual(resolution.secret_name, "VOICE_GROQ_API_KEY")

    @patch("voice_control.utils.openai_speech.get_secret")
    def test_resolve_litellm_openai_provider_prefers_llm_profile_key(
        self, mock_get_secret
    ):
        mock_get_secret.side_effect = lambda key, default="": {
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "fresh-llm-profile-secret",  # pragma: allowlist secret
        }.get(key, default)

        resolution = resolve_litellm_provider_api_key(
            model_id="custom-openai-model",
            custom_llm_provider="openai",
        )

        self.assertEqual(resolution.provider_id, "openai")
        self.assertEqual(resolution.api_key, "fresh-llm-profile-secret")
        self.assertEqual(
            resolution.secret_name,
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY",
        )

    def test_get_litellm_provider_id_prefers_custom_provider(self):
        provider_id = get_litellm_provider_id(
            "hosted_vllm/whisper-large-v3",
            custom_llm_provider="azure",
        )

        self.assertEqual(provider_id, "azure")


if __name__ == "__main__":
    unittest.main()
