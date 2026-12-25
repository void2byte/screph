from __future__ import annotations

from llm.core.catalog import LLMModelInfo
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


class FakeCatalogService:
    def __init__(self):
        self.calls = []

    def list_models(self, profile):
        self.calls.append(profile.id)
        if profile.id == "openai_direct":
            return [
                LLMModelInfo(
                    id="openai/gpt-5-mini",
                    label="gpt-5-mini",
                    source="openai",
                ),
                LLMModelInfo(
                    id="openai/gpt-4.1-mini",
                    label="gpt-4.1-mini",
                    source="openai",
                ),
            ]
        return [LLMModelInfo(id=profile.model, label=profile.model, source="manual")]


class FakeAccessService:
    def check_profile(self, profile):
        authenticated = profile.id == "openai_direct"
        return type(
            "Status",
            (),
            {
                "configured": True,
                "authenticated": authenticated,
                "details": "OK" if authenticated else "Not ready",
                "allowed_models": ("openai/gpt-5-mini",) if authenticated else (),
                "budget": {},
                "rate_limits": {},
            },
        )()


def test_connection_service_maps_simple_connection_to_managed_profile_and_secret():
    manager = FakeSettingsManager()
    written = {}
    profile_service = LLMProfileService(
        settings_manager=manager,
        write_secret=lambda key, value: written.setdefault(key, value) or True,
    )
    service = LLMConnectionService(
        profile_service=profile_service,
        catalog_service=FakeCatalogService(),
        access_service=FakeAccessService(),
    )

    profile = service.save_connection(
        "openai",
        api_key="sk-openai",
        refresh_models=True,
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
    service = LLMConnectionService(
        profile_service=profile_service,
        catalog_service=FakeCatalogService(),
        access_service=FakeAccessService(),
    )

    rows = service.list_available_models(role="test")

    assert rows
    assert {row.connection_id for row in rows} == {"openai"}
    assert rows[0].profile_id == "openai_direct"
    assert rows[0].model_id.startswith("openai/")
    assert rows[0].authenticated is False
    assert service.catalog_service.calls == []


def test_connection_service_lists_secret_only_connection_without_persisting_profile():
    manager = FakeSettingsManager()
    profile_service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": (
            "sk-openai" if key == "LLM_PROFILE_OPENAI_DIRECT_API_KEY" else ""
        ),
    )
    service = LLMConnectionService(
        profile_service=profile_service,
        catalog_service=FakeCatalogService(),
        access_service=FakeAccessService(),
    )

    rows = service.list_available_models(role="cv")

    assert rows
    assert rows[0].profile_id == "openai_direct"
    assert get_nested(manager.data, "llm.profiles.openai_direct.label", None) is None
    assert service.catalog_service.calls == []
