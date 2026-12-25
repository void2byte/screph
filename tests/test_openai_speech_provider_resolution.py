from voice_control.utils.openai_speech import (
    get_litellm_provider_secret_names,
)


def test_get_litellm_provider_secret_names_prefers_preset_names():
    secret_names = get_litellm_provider_secret_names("groq")

    assert secret_names[0] == "VOICE_GROQ_API_KEY"
    assert "GROQ_API_KEY" in secret_names
    assert "VOICE_LITELLM_PROVIDER_API_KEY" in secret_names


def test_get_litellm_provider_secret_names_uses_llm_profile_for_openai():
    secret_names = get_litellm_provider_secret_names("openai")

    assert secret_names[0] == "LLM_PROFILE_OPENAI_DIRECT_API_KEY"
    assert "VOICE_OPENAI_API_KEY" in secret_names
    assert ("OPENAI" + "_API_KEY") not in secret_names
