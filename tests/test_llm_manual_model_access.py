"""Catalog availability is not proof of access to a configured manual model."""

import pytest

from llm.core.access import LLMAccessService
from llm.core.catalog import LLMModelCatalogService
from llm.core.connections import LLMConnectionService
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from test_llm_connection_service import FakeSettingsManager


@pytest.mark.parametrize("listed_ids", [[], ["server-model"], ["manual-model"]])
def test_manual_model_remains_selectable_without_becoming_server_verified(monkeypatch, listed_ids):
    profiles = LLMProfileService(FakeSettingsManager(), read_secret=lambda *_: "")
    profile = LLMProfile("local-fixture", "Local fixture", "direct", "manual-model",
                         api_base="http://127.0.0.1:1234/v1")
    profiles.save_profile(profile)
    monkeypatch.setattr(
        "llm.core.catalog._get_json",
        lambda *_args, **_kwargs: {"data": [{"id": model_id} for model_id in listed_ids]},
    )
    catalog = LLMModelCatalogService(profiles)
    status = LLMAccessService(profiles, catalog).check_profile(profile)
    assert status.authenticated
    assert status.allowed_models == tuple(listed_ids)

    connections = LLMConnectionService(profiles)
    connections.record_access_status(profile, status)
    rows = connections._profile_model_rows("agent", profile, "saved_profile", profile.label)
    by_id = {row.model_id: row for row in rows}
    assert set(by_id) == set(listed_ids) | {"manual-model"}
    for model_id, row in by_id.items():
        if model_id in listed_ids:
            assert row.source == "verified" and not row.warning
        else:
            assert row.source == "configured" and row.warning


@pytest.mark.parametrize("model", ["gemini/custom", "anthropic/custom", "openrouter/custom", "ollama/custom"])
def test_explicit_openai_compatible_url_wins_over_alias_and_port(monkeypatch, model):
    profiles = LLMProfileService(FakeSettingsManager(), read_secret=lambda *_: "fixture")
    profile = LLMProfile("custom_openai_compat", "Fixture", "direct", model,
                         api_base="http://localhost:11434/custom/v1")
    urls = []

    def request(url, **_):
        urls.append(url)
        return {"data": [{"id": "another"}]}

    monkeypatch.setattr("llm.core.catalog._get_json", request)
    items = LLMModelCatalogService(profiles).list_models(profile)
    assert urls == ["http://localhost:11434/custom/v1/models"]
    assert [item.id for item in items] == ["another"]


def test_access_check_uses_the_override_for_a_local_role(monkeypatch):
    from test_llm_settings_profiles import _FakeSettingsManager

    profiles = LLMProfileService(_FakeSettingsManager(), read_secret=lambda *_: "")
    profiles.save_profile(LLMProfile("mixed", "Mixed", "direct", "openai/remote"))
    profiles.set_role_selection("agent", "mixed", "ollama_chat/local")
    urls = []

    def request(url, **_):
        urls.append(url)
        return {"models": []}

    monkeypatch.setattr("llm.core.catalog._get_json", request)
    status = LLMAccessService(profiles).check_role("agent")
    assert status.authenticated and status.model == "ollama_chat/local"
    assert urls == ["http://127.0.0.1:11434/api/tags"]
