from __future__ import annotations

import pytest
from llm.core.connections import LLMConnectionService
from llm.core.profiles import LLMProfileService, profile_secret_key
from settings_core.stores import get_nested, set_nested


class FakeSettingsManager:
    def __init__(self, data=None):
        self.data = data or {}

    def get_setting(self, key, default=None, expected_type=None):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


@pytest.fixture(autouse=True)
def _no_implicit_discovery(monkeypatch):
    monkeypatch.setattr(
        "llm.core.catalog.LLMModelCatalogService.list_models",
        lambda *_: pytest.fail("Unexpected discovery"),
    )


def test_connection_service_maps_simple_connection_to_managed_profile_and_secret():
    manager = FakeSettingsManager()
    written = {}
    profile_service = LLMProfileService(
        settings_manager=manager,
        write_secret=lambda key, value: written.setdefault(key, value) or True,
    )
    service = LLMConnectionService(profile_service)

    profile = service.save_connection(
        "openai",
        api_key="sk-openai",
    )

    assert profile.id == "openai_direct"
    assert profile.model == "openai/gpt-5-mini"
    assert get_nested(manager.data, "llm.profiles.openai_direct.label") == "OpenAI"
    assert get_nested(manager.data, "llm.profiles.openai_direct.kind") == "direct"
    assert written[profile_secret_key("openai_direct")] == "sk-openai"


def test_connection_service_lists_available_models_only_for_configured_inputs():
    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "openai_direct": {
                        "label": "OpenAI",
                        "kind": "direct",
                        "model": "openai/gpt-4.1-mini",
                    }
                }
            }
        }
    )
    profile_service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": (
            "sk-openai" if key == "LLM_PROFILE_OPENAI_DIRECT_API_KEY" else ""
        ),
    )
    service = LLMConnectionService(profile_service)

    rows = service.list_available_models(role="test")

    assert rows
    assert {row.connection_id for row in rows} == {"openai"}
    assert rows[0].profile_id == "openai_direct"
    assert rows[0].model_id.startswith("openai/")
    assert rows[0].authenticated is False


def test_connection_service_lists_secret_only_connection_without_persisting_profile():
    manager = FakeSettingsManager()
    profile_service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": (
            "sk-openai" if key == "LLM_PROFILE_OPENAI_DIRECT_API_KEY" else ""
        ),
    )
    service = LLMConnectionService(profile_service)

    rows = service.list_available_models(role="cv")

    assert rows
    assert rows[0].profile_id == "openai_direct"
    assert get_nested(manager.data, "llm.profiles.openai_direct.label", None) is None


def test_task_pickers_read_each_connection_once_without_assigning_roles():
    reads = []
    manager = FakeSettingsManager()

    def read_key(key, default):
        reads.append(key)
        return "fixture" if key == "LLM_PROFILE_OPENAI_DIRECT_API_KEY" else default

    service = LLMConnectionService(LLMProfileService(manager, read_secret=read_key))
    catalogs = service.models_by_role(("agent", "cv", "model_training"))
    assert reads.count("LLM_PROFILE_OPENAI_DIRECT_API_KEY") == 1
    assert len(reads) == len(set(reads))
    for role, rows in catalogs.items():
        assert any(row.profile_id == "openai_direct" and row.role == role for row in rows)
    assert manager.data == {}
