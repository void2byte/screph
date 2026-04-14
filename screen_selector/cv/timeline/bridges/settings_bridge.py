from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QObject, Signal, Slot

from ..settings import (
    TimelineModuleSettings,
    load_timeline_settings,
    settings_from_mapping,
)


class SettingsBridge(QObject):
    settings_changed = Signal(object)

    def __init__(self, settings_provider: object | None, parent: QObject | None = None):
        super().__init__(parent)
        self._settings_provider = settings_provider

    def resolve_settings(self) -> TimelineModuleSettings:
        provider = self._settings_provider
        if isinstance(provider, TimelineModuleSettings):
            return provider
        if isinstance(provider, Mapping):
            return settings_from_mapping(provider)

        getter = getattr(provider, "get_timeline_settings", None)
        if callable(getter):
            value = getter()
            if isinstance(value, TimelineModuleSettings):
                return value
            if isinstance(value, Mapping):
                return settings_from_mapping(value)

        loader = getattr(provider, "load_timeline_settings", None)
        if callable(loader):
            value = loader()
            if isinstance(value, TimelineModuleSettings):
                return value
            if isinstance(value, Mapping):
                return settings_from_mapping(value)

        raw_settings = getattr(provider, "timeline_settings", None)
        if isinstance(raw_settings, TimelineModuleSettings):
            return raw_settings
        if isinstance(raw_settings, Mapping):
            return settings_from_mapping(raw_settings)
        return load_timeline_settings()

    @Slot()
    def sync_now(self) -> None:
        self.settings_changed.emit(self.resolve_settings())
