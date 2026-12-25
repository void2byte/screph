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

    connections = LLMConnectionService(profiles, catalog)
    connections.record_access_status(profile, status)
    rows = connections._profile_model_rows("agent", profile, "saved_profile", profile.label)
    by_id = {row.model_id: row for row in rows}
    assert set(by_id) == set(listed_ids) | {"manual-model"}
    for model_id, row in by_id.items():
        if model_id in listed_ids:
            assert row.source == "verified" and not row.warning
        else:
            assert row.source == "configured" and row.warning
