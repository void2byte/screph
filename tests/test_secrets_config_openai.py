from utils import secrets_config


def test_get_openai_api_key_prefers_llm_profile_secret(monkeypatch):
    values = {
        "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "fresh-llm-profile-key",  # pragma: allowlist secret
    }

    monkeypatch.setattr(
        secrets_config.secrets,
        "get",
        lambda key, default=None: values.get(key, default),
    )

    assert secrets_config.get_openai_api_key() == "fresh-llm-profile-key"


def test_get_openai_api_key_ignores_removed_legacy_openai_key(monkeypatch):
    removed_legacy_key = "OPENAI" + "_API_KEY"
    values = {
        removed_legacy_key: "legacy-key",  # pragma: allowlist secret
    }

    monkeypatch.setattr(
        secrets_config.secrets,
        "get",
        lambda key, default=None: values.get(key, default),
    )

    assert secrets_config.get_openai_api_key() is None
