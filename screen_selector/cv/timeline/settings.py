from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file


@dataclass(slots=True)
class TimelineModuleSettings:
    implementation: str = "legacy"
    advanced_enabled: bool = False
    auto_sync_on_show: bool = True
    emit_hover_events: bool = True
    emit_debug_events: bool = False
    zoom_step: float = 1.15
    min_zoom: float = 0.25
    max_zoom: float = 32.0
    default_zoom: float = 1.0

    def normalized_implementation(self) -> str:
        return "advanced" if self.implementation == "advanced" else "legacy"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def timeline_settings_path() -> Path:
    return get_runtime_file("screen_selector", "cv", "timeline_settings.json")


def settings_from_mapping(data: Mapping[str, Any] | None) -> TimelineModuleSettings:
    if not data:
        return TimelineModuleSettings()
    settings = TimelineModuleSettings()
    implementation = str(data.get("implementation") or settings.implementation).strip().lower()
    settings.implementation = "advanced" if implementation == "advanced" else "legacy"
    settings.advanced_enabled = bool(
        data.get("advanced_enabled", settings.advanced_enabled)
    )
    settings.auto_sync_on_show = bool(
        data.get("auto_sync_on_show", settings.auto_sync_on_show)
    )
    settings.emit_hover_events = bool(
        data.get("emit_hover_events", settings.emit_hover_events)
    )
    settings.emit_debug_events = bool(
        data.get("emit_debug_events", settings.emit_debug_events)
    )
    settings.zoom_step = max(1.01, float(data.get("zoom_step", settings.zoom_step)))
    settings.min_zoom = max(0.01, float(data.get("min_zoom", settings.min_zoom)))
    settings.max_zoom = max(
        settings.min_zoom,
        float(data.get("max_zoom", settings.max_zoom)),
    )
    settings.default_zoom = min(
        settings.max_zoom,
        max(settings.min_zoom, float(data.get("default_zoom", settings.default_zoom))),
    )
    return settings


def load_timeline_settings(path: Path | None = None) -> TimelineModuleSettings:
    target_path = path or timeline_settings_path()
    try:
        if not target_path.exists():
            return TimelineModuleSettings()
        raw = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return TimelineModuleSettings()
    if isinstance(raw, Mapping):
        return settings_from_mapping(raw)
    return TimelineModuleSettings()


def save_timeline_settings(
    settings: TimelineModuleSettings,
    path: Path | None = None,
) -> Path:
    target_path = path or timeline_settings_path()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        json.dumps(settings.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target_path
