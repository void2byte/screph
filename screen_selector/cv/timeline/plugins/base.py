from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..tracks import TimelineTrackRegistry
from .context import TimelinePluginContext, TimelinePluginEvent


@runtime_checkable
class TimelinePlugin(Protocol):
    @property
    def plugin_id(self) -> str: ...

    def register(self, track_registry: TimelineTrackRegistry) -> None: ...

    def unregister(self, track_registry: TimelineTrackRegistry) -> None: ...


@runtime_checkable
class TimelineLifecyclePlugin(Protocol):
    def on_activate(self, context: TimelinePluginContext) -> None: ...

    def on_deactivate(self) -> None: ...


@runtime_checkable
class TimelineEventAwarePlugin(Protocol):
    def on_event(
        self,
        event: TimelinePluginEvent,
        context: TimelinePluginContext,
    ) -> None: ...
