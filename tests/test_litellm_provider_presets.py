from voice_control.utils.litellm_provider_presets import (
    format_expected_env_names,
    get_litellm_model_placeholder,
    get_litellm_provider_preset,
)


def test_get_litellm_provider_preset_returns_groq_defaults():
    preset = get_litellm_provider_preset("groq")

    assert preset is not None
    assert preset.provider_id == "groq"
    assert preset.display_name == "Groq"
    assert preset.default_api_base == "https://api.groq.com/openai/v1"
    assert preset.default_custom_llm_provider == "groq"
    assert preset.model_placeholders == ("groq/whisper-large-v3",)


def test_provider_preset_helpers_return_expected_values():
    assert get_litellm_model_placeholder("openrouter") == (
        "openrouter/openai/gpt-4o-mini-transcribe"
    )
    assert "VOICE_OPENROUTER_API_KEY" in format_expected_env_names("openrouter")
