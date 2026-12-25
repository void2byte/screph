"""An external chat without provider usage does not load a model SDK in Qt."""

import builtins

from ai_agent.chat.usage import AgentUsageAccumulator


def test_empty_external_usage_is_unknown_without_sdk_import(monkeypatch):
    original = builtins.__import__

    def no_provider_import(name, *args, **kwargs):
        assert not name.startswith(("openai", "llm._vendor.openai_agents_usage"))
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_provider_import)
    usage = AgentUsageAccumulator()
    usage.begin_turn("external")
    usage.observe({}, request_id="external")
    snapshot = usage.snapshot()
    assert snapshot["cost_usd"] is None
    assert snapshot["usage_complete"] is False
    assert "total_tokens" not in snapshot
