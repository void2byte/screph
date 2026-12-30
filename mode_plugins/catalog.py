"""Finite bundled catalog and installed Python entry points (trusted code).

An absent/broken extension is isolated at discovery. Resolving a saved context
never falls back to a broader policy or rewrites the saved preference.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module, metadata
import logging
import re

from .api import API_VERSION, PluginSpec, ProcessingPolicy

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class BundledPlugin:
    module: str


BUNDLED_PLUGINS = (
    BundledPlugin(module="mode_plugins.builtin.general"),
    BundledPlugin(module="mode_plugins.builtin.gui_automation"),
    BundledPlugin(module="mode_plugins.builtin.industrial"),
    BundledPlugin(module="mode_plugins.builtin.uav"),
    BundledPlugin(module="mode_plugins.builtin.ground_robotics"),
    BundledPlugin(module="cnc_runtime.plugin"),
    BundledPlugin(module="mode_plugins.welding.plugin"),
)
BUILTIN_MODULES = tuple(target.module for target in BUNDLED_PLUGINS)

ENGINE_DOMAINS = frozenset({"general", "gui_automation", "industrial", "uav", "ground_robotics"})
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")


class PluginUnavailable(ValueError):
    pass


class PluginRegistry:
    def __init__(self, specs=(), *, errors=None):
        self._plugins: dict[tuple[str, str], PluginSpec] = {}
        self.errors = dict(errors or {})
        self._ids: set[str] = set()
        for spec in specs:
            self.register(spec)

    def register(self, spec: PluginSpec) -> None:
        if not isinstance(spec, PluginSpec) or spec.api_version != API_VERSION:
            raise ValueError("mode_plugin_api_version_unsupported")
        if spec.mode not in ENGINE_DOMAINS:
            raise ValueError("mode_plugin_engine_domain_unsupported")
        if not all(_IDENTIFIER.fullmatch(value) for value in (spec.id, spec.context)):
            raise ValueError("mode_plugin_invalid_identifier")
        if spec.key in self._plugins or spec.id in self._ids:
            raise ValueError("mode_plugin_duplicate_identity")
        if not isinstance(spec.policy, ProcessingPolicy):
            raise ValueError("mode_plugin_invalid_policy")
        from .platforms import validate_platform_catalog
        validate_platform_catalog(spec)
        self._plugins[spec.key] = spec
        self._ids.add(spec.id)

    def modes(self) -> tuple[PluginSpec, ...]:
        return tuple(item for item in self._plugins.values() if item.context == "default")

    def mode(self, mode: object) -> PluginSpec:
        return self.resolve(mode, "default")

    def contexts(self, mode: object) -> tuple[PluginSpec, ...]:
        key = str(getattr(mode, "value", mode))
        return tuple(item for item in self._plugins.values() if item.mode == key)

    def resolve(self, mode: object, context: object = "default") -> PluginSpec:
        key = (str(getattr(mode, "value", mode)), str(getattr(context, "value", context)))
        try:
            return self._plugins[key]
        except KeyError as exc:
            raise PluginUnavailable(f"mode_plugin_unavailable:{key[0]}/{key[1]}") from exc

    def policy(self, mode: object, context: object = "default") -> ProcessingPolicy:
        base = self.mode(mode)
        selected = self.resolve(mode, context)
        if not base.selectable or not selected.selectable:
            raise PluginUnavailable(selected.unavailable_reason or base.unavailable_reason or "mode_plugin_disabled")
        return base.policy.intersect(selected.policy)


def discover_plugins(*, modules=BUILTIN_MODULES, external=True) -> PluginRegistry:
    registry = PluginRegistry()
    for module_name in modules:
        try:
            registry.register(import_module(module_name).plugin())
        except Exception as exc:
            registry.errors[module_name] = f"{type(exc).__name__}: {exc}"
            logger.warning("Mode plugin unavailable: %s: %s", module_name, exc)
    if external:
        try:
            entries = metadata.entry_points(group="screph.mode_plugins")
        except Exception as exc:
            registry.errors["entry_points"] = str(exc)
            entries = ()
        for entry in entries:
            try:
                registry.register(entry.load()())
            except Exception as exc:
                registry.errors[f"entry_point:{entry.name}"] = f"{type(exc).__name__}: {exc}"
                logger.warning("Mode entry point unavailable: %s: %s", entry.name, exc)
        from application_plugins.catalog import load_mode_plugins

        personal_specs, errors = load_mode_plugins()
        registry.errors.update({f"personal:{key}": value for key, value in errors.items()})
        for spec in personal_specs:
            try:
                registry.register(spec)
            except Exception as exc:
                registry.errors[f"personal:{spec.id}"] = f"{type(exc).__name__}: {exc}"
    return registry


@lru_cache(maxsize=1)
def get_registry() -> PluginRegistry:
    return discover_plugins()
