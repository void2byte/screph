"""OpenCodex connection preferences; provider accounts remain owned by OpenCodex."""

from urllib.parse import urlsplit, urlunsplit

from settings_core import FallbackPolicy, SettingSpec, SettingsScope

DEFAULT_URL = "http://127.0.0.1:10101/v1"


def normalize_url(value: str) -> str:
    try:
        url = urlsplit(value.strip())
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.path.rstrip("/") != "/v1"
                or (url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"})
                or (url.port is not None and not 0 < url.port < 65536)):
            raise ValueError()
    except ValueError:
        raise ValueError("Use an HTTPS OpenCodex /v1 URL or a local loopback HTTP /v1 URL") from None
    return urlunsplit((url.scheme, url.netloc.lower(), "/v1", "", ""))


def valid_url(value):
    try:
        return len(value) <= 2048 and bool(normalize_url(value))
    except (ValueError, AttributeError):
        return False


def opencodex_specs():
    return (
        SettingSpec(key="codex_agent.opencodex.mode", value_type=str, default="managed",
                    choices=("managed", "external"), scope=SettingsScope.USER,
                    owner="codex_agent", fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="Use the optional Screph runtime or an existing OpenCodex server."),
        SettingSpec(key="codex_agent.opencodex.base_url", value_type=str, default=DEFAULT_URL,
                    validator=valid_url, scope=SettingsScope.USER, owner="codex_agent", redact=True,
                    fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="External OpenCodex Responses API endpoint; no credentials in URL."),
    )
