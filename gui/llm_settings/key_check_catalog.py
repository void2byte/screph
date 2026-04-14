"""Catalog of advanced API-key checks for the LLM settings GUI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderCheckOption:
    """One selectable key-check mode in the settings UI."""

    key: str
    label: str
    description: str = ""


_COMMON_OPTIONS = (
    ProviderCheckOption(
        key="quick",
        label="Quick check",
        description="Verify that the key can authenticate against the API.",
    ),
    ProviderCheckOption(
        key="models",
        label="Model access",
        description="Show whether the provider returns visible models for this key.",
    ),
    ProviderCheckOption(
        key="capabilities",
        label="Capability summary",
        description="Show a short summary of available model families and features.",
    ),
)


def get_provider_key_check_options(provider: str) -> tuple[ProviderCheckOption, ...]:
    """Return available API-key check modes for the provider."""

    normalized = str(provider or "").strip().lower()
    if normalized in {"openai", "anthropic", "gemini"}:
        return _COMMON_OPTIONS
    return (_COMMON_OPTIONS[0],)
