"""Small capability registry; plugins have no dependency on the Evidence UI."""

from __future__ import annotations

from .contracts import InspectionCapability, InspectionPluginDescriptor, InspectionRequest


class InspectionPluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, tuple[InspectionPluginDescriptor, object]] = {}

    def register(self, descriptor: InspectionPluginDescriptor, inspector) -> None:
        if descriptor.plugin_id in self._plugins:
            raise ValueError(f"Inspection plugin is already registered: {descriptor.plugin_id}")
        if not callable(inspector):
            raise TypeError("inspector must be callable")
        self._plugins[descriptor.plugin_id] = (descriptor, inspector)

    def descriptors(self, capability: InspectionCapability | None = None):
        values = tuple(item[0] for item in self._plugins.values())
        if capability is None:
            return values
        return tuple(item for item in values if capability in item.capabilities)

    def has_plugin(self, plugin_id: str) -> bool:
        return str(plugin_id or "") in self._plugins

    def inspect(self, plugin_id: str, request: InspectionRequest):
        try:
            _descriptor, inspector = self._plugins[plugin_id]
        except KeyError as exc:
            raise KeyError(f"Unknown inspection plugin: {plugin_id}") from exc
        return inspector(request)
