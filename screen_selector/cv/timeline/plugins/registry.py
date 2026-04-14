from __future__ import annotations

from .base import TimelinePlugin


class TimelinePluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, TimelinePlugin] = {}

    def add(self, plugin: TimelinePlugin) -> None:
        self._plugins[plugin.plugin_id] = plugin

    def remove(self, plugin_id: str) -> TimelinePlugin | None:
        return self._plugins.pop(plugin_id, None)

    def values(self) -> list[TimelinePlugin]:
        return list(self._plugins.values())
