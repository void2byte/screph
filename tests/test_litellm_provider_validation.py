from voice_control.utils.litellm_provider_validation import (
    validate_litellm_provider_settings,
)


def test_validate_litellm_provider_settings_rejects_bad_api_base():
    result = validate_litellm_provider_settings(
        model_id="groq/whisper-large-v3",
        custom_llm_provider="groq",
        api_base="not-a-url",
        provider_api_key="secret",
    )

    assert not result.is_valid
    assert "API base должен быть полным URL." in result.errors


def test_validate_litellm_provider_settings_requires_api_version_for_azure():
    result = validate_litellm_provider_settings(
        model_id="azure/whisper-1",
        custom_llm_provider="azure",
        api_base="https://example.openai.azure.com",
        provider_api_key="secret",
    )

    assert not result.is_valid
    assert "Для Azure необходимо указать API version." in result.errors


def test_validate_litellm_provider_settings_accepts_resolved_secret():
    result = validate_litellm_provider_settings(
        model_id="groq/whisper-large-v3",
        custom_llm_provider="groq",
        api_base="https://api.groq.com/openai/v1",
        has_resolved_provider_key=True,
    )

    assert result.is_valid
