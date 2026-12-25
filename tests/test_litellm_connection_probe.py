from voice_control.utils.litellm_connection_probe import (
    build_litellm_transcription_debug_example,
    classify_litellm_connection_error,
    probe_litellm_transcription_connection,
)


class _ProbeError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def test_probe_litellm_transcription_connection_returns_success(monkeypatch):
    monkeypatch.setattr(
        "voice_control.utils.litellm_connection_probe._call_litellm_transcription",
        lambda **kwargs: {"text": "ok"},
    )

    result = probe_litellm_transcription_connection(
        model_id="groq/whisper-large-v3",
        custom_llm_provider="groq",
        provider_api_key="secret",
        api_base="https://api.groq.com/openai/v1",
    )

    assert result.ok is True
    assert result.status == "ok"
    assert result.provider_id == "groq"


def test_classify_litellm_connection_error_detects_auth():
    status, message = classify_litellm_connection_error(
        _ProbeError("Invalid API key", status_code=401)
    )

    assert status == "auth"
    assert "Invalid API key" in message


def test_classify_litellm_connection_error_detects_missing_runtime_dependency():
    status, message = classify_litellm_connection_error(
        ModuleNotFoundError("No module named 'jinja2.sandbox'")
    )

    assert status == "runtime_dependency"
    assert "jinja2.sandbox" in message


def test_build_litellm_transcription_debug_example_masks_real_key():
    example = build_litellm_transcription_debug_example(
        model_id="groq/whisper-large-v3",
        custom_llm_provider="groq",
        provider_api_key="super-secret",
        api_base="https://api.groq.com/openai/v1",
        language="ru",
        max_retries=2,
    )

    assert "super-secret" not in example
    assert "${VOICE_GROQ_API_KEY}" in example
    assert 'model=groq/whisper-large-v3' in example
    assert '"max_retries": 2' in example
