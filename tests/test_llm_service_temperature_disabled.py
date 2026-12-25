from types import SimpleNamespace

import pytest

from llm.core.contracts import LLMInvokeRequest
from llm.core.profiles import LLMProfileService
from llm.core.service import invoke_llm
from settings_core.stores import get_nested, set_nested


class _SettingsManager:
    def __init__(self, model: str):
        self.data = {
            "llm": {
                "profiles": {
                    "direct": {
                        "label": "Direct OpenAI",
                        "kind": "direct",
                        "model": model,
                    }
                }
            }
        }

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


@pytest.mark.parametrize("model", ["openai/gpt-4o-mini", "openai/gpt-5.4"])
def test_invoke_llm_forwards_explicit_temperature_to_current_runtime(
    monkeypatch,
    model,
):
    captured = {}

    async def _fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=None,
        )

    monkeypatch.setattr("litellm.acompletion", _fake_completion)
    settings_manager = _SettingsManager(model)
    profile_service = LLMProfileService(
        settings_manager=settings_manager,
        read_secret=lambda _key, _default="": "sk-test",
    )

    response = invoke_llm(
        LLMInvokeRequest(
            profile_id="direct",
            feature="test",
            system_prompt="system",
            user_prompt="user",
            temperature=0.3,
        ),
        profile_service=profile_service,
    )

    assert response.text == "ok"
    assert captured["model"] == model
    assert captured["temperature"] == 0.3
