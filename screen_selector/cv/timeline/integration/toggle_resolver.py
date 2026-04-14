from __future__ import annotations

from ..settings import TimelineModuleSettings


class TimelineToggleResolver:
    def resolve(self, settings: TimelineModuleSettings) -> str:
        return resolve_timeline_implementation(settings)


def resolve_timeline_implementation(settings: TimelineModuleSettings) -> str:
    if not settings.advanced_enabled:
        return "legacy"
    if settings.normalized_implementation() == "advanced":
        return "advanced"
    return "legacy"
