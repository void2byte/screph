from __future__ import annotations

from collections.abc import Callable

from ..tracks import (
    TimelineTrackContext,
    TimelineTrackProvider,
    TimelineTrackRegistry,
    TimelineTrackSlice,
)
from ..settings import TimelineModuleSettings
from ..state import TimelineRuntimeState
from .base import (
    TimelineEventAwarePlugin,
    TimelineLifecyclePlugin,
    TimelinePlugin,
)
from .context import TimelinePluginContext, TimelinePluginEvent
from .registry import TimelinePluginRegistry


class TimelinePluginHost:
    def __init__(self, context: TimelinePluginContext | None = None) -> None:
        self._context = context or TimelinePluginContext()
        self._track_registry = TimelineTrackRegistry()
        self._plugin_registry = TimelinePluginRegistry()

    def activate(self, plugin: TimelinePlugin) -> None:
        existing = self._plugin_registry.remove(plugin.plugin_id)
        if existing is not None:
            existing.unregister(self._track_registry)
            if isinstance(existing, TimelineLifecyclePlugin):
                existing.on_deactivate()
        plugin.register(self._track_registry)
        if isinstance(plugin, TimelineLifecyclePlugin):
            plugin.on_activate(self._context)
        self._plugin_registry.add(plugin)

    def register_track_provider(self, provider: TimelineTrackProvider) -> None:
        """Register one provider through the host-owned registry seam.

        Adapters should normally register a plugin when they need lifecycle
        ownership.  This small method is intentionally public so a host can
        expose the existing provider registry without making callers reach
        into ``_track_registry``.
        """

        self._track_registry.register(provider)

    def unregister_track_provider(self, track_id: str) -> None:
        """Remove a provider previously registered through the public seam."""

        self._track_registry.unregister(str(track_id or ""))

    def deactivate(self, plugin_id: str) -> None:
        plugin = self._plugin_registry.remove(plugin_id)
        if plugin is not None:
            plugin.unregister(self._track_registry)
            if isinstance(plugin, TimelineLifecyclePlugin):
                plugin.on_deactivate()

    def set_context(self, context: TimelinePluginContext) -> None:
        self._context = context

    def update_runtime_state(self, runtime_state: TimelineRuntimeState) -> None:
        self._context.runtime_state = runtime_state

    def update_settings(self, settings: TimelineModuleSettings) -> None:
        self._context.settings = settings

    def dispatch_event(self, event: TimelinePluginEvent) -> None:
        for plugin in self._plugin_registry.values():
            if isinstance(plugin, TimelineEventAwarePlugin):
                plugin.on_event(event, self._context)

    def build_slices(
        self,
        context: TimelineTrackContext,
        *,
        provider_filter: Callable[[str], bool] | None = None,
    ) -> list[TimelineTrackSlice]:
        return self._track_registry.build_slices(context, provider_filter=provider_filter)
