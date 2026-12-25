from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import logging

logger = logging.getLogger(__name__)

from .app_mode import parse_app_mode


class CVModeAgentProviderRegistryError(ValueError):
    pass


@dataclass
class CVModeAgentProviderRegistry:
    _providers: dict[str, Any] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)

    def register(self, provider: Any) -> None:
        raw_mode = str(getattr(provider, "cv_mode", "") or "").strip()
        if not raw_mode:
            raise CVModeAgentProviderRegistryError(
                "CV mode agent provider must declare cv_mode."
            )
        try:
            mode = parse_app_mode(raw_mode).value
        except ValueError as exc:
            raise CVModeAgentProviderRegistryError(str(exc)) from exc
        existing = self._providers.get(mode)
        if existing is not None and existing is not provider:
            raise CVModeAgentProviderRegistryError(
                f"Duplicate CV mode agent provider for mode {mode!r}."
            )
        self._providers[mode] = provider

    def require(self, cv_mode: Any) -> Any:
        try:
            mode = parse_app_mode(cv_mode).value
        except ValueError as exc:
            raise CVModeAgentProviderRegistryError(str(exc)) from exc
        provider = self._providers.get(mode)
        if provider is None:
            raise CVModeAgentProviderRegistryError(
                f"No CV mode agent provider registered for mode {mode!r}. "
                f"{self.unavailable.get(mode, 'provider_unavailable')}"
            )
        return provider

    def get(self, cv_mode: Any) -> Any | None:
        try:
            return self._providers.get(parse_app_mode(cv_mode).value)
        except ValueError:
            return None

    def providers(self) -> tuple[Any, ...]:
        return tuple(self._providers[mode] for mode in sorted(self._providers))


_GLOBAL_REGISTRY: CVModeAgentProviderRegistry | None = None


def get_cv_mode_agent_provider_registry() -> CVModeAgentProviderRegistry:
    global _GLOBAL_REGISTRY
    if _GLOBAL_REGISTRY is None:
        registry = CVModeAgentProviderRegistry()
        from mode_plugins.catalog import get_registry

        for spec in get_registry().modes():
            if spec.agent_provider is None:
                continue
            try:
                registry.register(spec.agent_provider())
            except Exception as exc:
                registry.unavailable[spec.mode] = str(exc)
                logger.exception("CV agent contribution unavailable plugin=%s", spec.id)
        _GLOBAL_REGISTRY = registry
    return _GLOBAL_REGISTRY


def reset_cv_mode_agent_provider_registry_for_tests() -> None:
    global _GLOBAL_REGISTRY
    _GLOBAL_REGISTRY = None
