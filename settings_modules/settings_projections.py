"""Finite weak registry of explicitly participating settings draft owners.

This module is Qt-free. Ports own GUI-thread and lifecycle validation.
"""

from weakref import ref


class SettingsProjectionRegistry:
    def __init__(self):
        self._ports = {}

    def register(self, port):
        self._prune()
        self._ports[id(port)] = ref(port)

    def unregister(self, port):
        self._ports.pop(id(port), None)

    def _prune(self):
        self._ports = {
            key: value for key, value in self._ports.items() if value() is not None
        }

    def _snapshot(self, manager):
        self._prune()
        return tuple(
            value
            for value in self._ports.values()
            if value() is not None and value().manager is manager
        )

    def prepare(self, manager, patch):
        for reference in self._snapshot(manager):
            port = reference()
            if port is not None and port.is_active():
                port.prepare(patch)

    def notify(self, manager, patch):
        projected = []
        for reference in self._snapshot(manager):
            port = reference()
            if port is not None and port.is_active():
                result = port.sync(patch)
                if port.is_active():
                    projected.append(result)
        return projected


settings_projection_registry = SettingsProjectionRegistry()
