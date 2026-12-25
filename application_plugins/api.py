"""Public contracts for user contributions; no Qt or application owner imports."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

API_VERSION = 1


@dataclass
class PluginHandle:
    """Retained lifecycle. shutdown requests Stop; blocker remains until drain.

    Application hosts retain each distinct handle registered by own_lifecycle
    or returned by install. Each receives Stop once; every blocker must clear.
    The returned handle remains the published refresh owner.
    """
    refresh: Callable[[], None] = lambda: None
    transition_blocker: Callable[[], str | None] = lambda: None
    shutdown: Callable[[], None] = lambda: None


class ContributionHost(Protocol):
    """Scoped GUI-thread API. Only the live describe() catalog grants a slot."""
    parent: Any

    def add_widget(self, widget: Any, *, slot: str) -> None: ...
    def add_action(self, action: Any, *, slot: str) -> None: ...
    def service(self, name: str) -> Any: ...
    def describe(self) -> dict: ...
    def require_active(self) -> None: ...
    def own_lifecycle(self, handle: PluginHandle) -> None:
        """Retain this exact resource before fallible installation; identity-deduped."""
        ...


@dataclass(frozen=True)
class PluginContribution:
    """Passive descriptor for an application, Code or explicit workspace host."""
    id: str
    title: str
    install: Callable[[ContributionHost], PluginHandle]
    hidden_surfaces: frozenset[str] = frozenset()
    translation_context: str = "ApplicationPlugins"
    api_version: int = API_VERSION


def runtime_diagnostics() -> list[dict]:
    """Read at most 1024 detached failure records of live hosts on the GUI thread.

    Records contain plugin/host/workspace/instance identity, stage, error_type
    and a finite error_code; never exception text, paths or document contents.
    This observation grants no access to owners and performs no discovery.
    """
    from .diagnostics import runtime_diagnostics as collect
    return collect()


__all__ = ["API_VERSION", "ContributionHost", "PluginContribution", "PluginHandle", "runtime_diagnostics"]
