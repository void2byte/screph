from __future__ import annotations

import json
import math
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file


@dataclass(slots=True)
class TimelineModuleSettings:
    implementation: str = "advanced"
    show_filmstrip: bool = True
    auto_sync_on_show: bool = True
    emit_hover_events: bool = True
    emit_debug_events: bool = False
    zoom_step: float = 1.15
    min_zoom: float = 0.25
    max_zoom: float = 32.0
    default_zoom: float = 1.0
    show_action_track: bool = True
    show_derived_before: bool = True
    show_quality_warnings: bool = True
    presentation_mode: str = "expanded"
    interaction_tool: str = "selection"
    track_order: list[str] = field(default_factory=list)
    hidden_tracks: list[str] = field(default_factory=list)
    track_profiles: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    live_hover_preview: bool = False
    hover_popup_preview: bool = True
    # A snapshot of the frame's markup drawn on every frame preview.
    thumbnail_markup: bool = True
    active_track_profile: str = ""

    def normalized_implementation(self) -> str:
        return "legacy" if self.implementation == "legacy" else "advanced"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["implementation"] = self.normalized_implementation()
        return payload


def timeline_settings_path() -> Path:
    return get_runtime_file("screen_selector", "cv", "timeline_settings.json")


def settings_from_mapping(data: Mapping[str, Any] | None) -> TimelineModuleSettings:
    if not data:
        return TimelineModuleSettings()
    settings = TimelineModuleSettings()
    implementation = (
        str(data.get("implementation") or settings.implementation).strip().lower()
    )
    # The old opt-in flag saved the legacy timeline as the implicit default.
    # After inversion, that stale saved default should not pin the UI to legacy.
    if data.get("advanced_enabled") is False and implementation == "legacy":
        implementation = "advanced"
    settings.implementation = "legacy" if implementation == "legacy" else "advanced"
    settings.show_filmstrip = bool(
        data.get("show_filmstrip", settings.show_filmstrip)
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
    settings.show_action_track = bool(
        data.get("show_action_track", settings.show_action_track)
    )
    settings.show_derived_before = bool(
        data.get("show_derived_before", settings.show_derived_before)
    )
    settings.show_quality_warnings = bool(
        data.get("show_quality_warnings", settings.show_quality_warnings)
    )
    for key in PRESENTATION_FIELDS:
        setattr(settings, key, deepcopy(data.get(key, getattr(settings, key))))
    _validate_presentation_preferences(asdict(settings))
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
    *, history=None,
) -> Path:
    target_path = path or timeline_settings_path()
    with _timeline_write_lock(target_path):
        _save_timeline_settings(asdict(settings), target_path, history=history)
    return target_path


class TimelineSettingsError(RuntimeError):
    """Strict owner operations never replace damaged preferences with defaults."""


PRESENTATION_FIELDS = (
    "presentation_mode", "interaction_tool", "track_order", "hidden_tracks",
    "track_profiles", "active_track_profile",
    "live_hover_preview", "hover_popup_preview", "thumbnail_markup",
)
PRESENTATION_MODES = ("compact", "on_hover", "expanded")
INTERACTION_TOOLS = ("selection", "navigation")


def _validate_track_ids(value) -> None:
    if (type(value) is not list or len(value) > 64
            or any(type(item) is not str or not item or len(item) > 160 for item in value)
            or len(set(value)) != len(value)):
        raise TimelineSettingsError("timeline.settings.invalid_track_ids")


def _validate_presentation_preferences(values) -> None:
    for key in ("live_hover_preview", "hover_popup_preview", "thumbnail_markup"):
        if type(values[key]) is not bool:
            raise TimelineSettingsError("timeline.settings.invalid_boolean")
    if values["presentation_mode"] not in PRESENTATION_MODES:
        raise TimelineSettingsError("timeline.settings.invalid_presentation_mode")
    if values["interaction_tool"] not in INTERACTION_TOOLS:
        raise TimelineSettingsError("timeline.settings.invalid_interaction_tool")
    for key in ("track_order", "hidden_tracks"):
        _validate_track_ids(values[key])
    profiles = values["track_profiles"]
    if type(profiles) is not dict or len(profiles) > 24:
        raise TimelineSettingsError("timeline.settings.invalid_track_profiles")
    for name, profile in profiles.items():
        if (type(name) is not str or not name.strip() or name != name.strip()
                or len(name) > 80 or type(profile) is not dict
                or set(profile) != {"order", "hidden"}):
            raise TimelineSettingsError("timeline.settings.invalid_track_profile")
        _validate_track_ids(profile["order"])
        _validate_track_ids(profile["hidden"])
    active = values["active_track_profile"]
    if type(active) is not str or (active and active not in profiles):
        raise TimelineSettingsError("timeline.settings.invalid_active_track_profile")


def validate_timeline_settings(data: Mapping[str, Any]) -> TimelineModuleSettings:
    defaults = asdict(TimelineModuleSettings())
    if not isinstance(data, dict) or set(data) - set(defaults):
        raise TimelineSettingsError("timeline.settings.invalid_fields")
    values = {**defaults, **data}
    if type(values["implementation"]) is not str or values["implementation"] not in {"legacy", "advanced"}:
        raise TimelineSettingsError("timeline.settings.invalid_implementation")
    for key, default in defaults.items():
        value = values[key]
        if type(default) is bool and type(value) is not bool:
            raise TimelineSettingsError("timeline.settings.invalid_boolean")
        if type(default) is float:
            try:
                valid = type(value) in {int, float} and math.isfinite(value)
            except OverflowError:
                valid = False
            if not valid:
                raise TimelineSettingsError("timeline.settings.invalid_number")
    if not (values["zoom_step"] >= 1.01 and values["min_zoom"] >= 0.01
            and values["min_zoom"] <= values["default_zoom"] <= values["max_zoom"]):
        raise TimelineSettingsError("timeline.settings.invalid_zoom_bounds")
    _validate_presentation_preferences(values)
    return TimelineModuleSettings(**values)


def load_timeline_settings_strict(path: Path | None = None) -> TimelineModuleSettings:
    target = path or timeline_settings_path()
    try:
        with target.open("rb") as source:
            raw = source.read(131073)
    except FileNotFoundError:
        return TimelineModuleSettings()
    except OSError as exc:
        raise TimelineSettingsError("timeline.settings.read_failed") from exc
    if len(raw) > 131072:
        raise TimelineSettingsError("timeline.settings.store_too_large")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise TimelineSettingsError("timeline.settings.damaged_store") from exc
    return validate_timeline_settings(data)


@contextmanager
def _timeline_write_lock(target):
    from project_core.locking import AdvisoryFileLock
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        lock = AdvisoryFileLock(target.with_suffix(target.suffix + ".lock"))
        lock.acquire()
    except (OSError, ValueError, RuntimeError) as exc:
        raise TimelineSettingsError("timeline.settings.store_busy") from exc
    try:
        yield
    finally:
        lock.release()


def _history_values(values):
    from settings_core import SettingSpec, SettingsRegistry
    from settings_modules.change_history import safe_settings_values

    registry = SettingsRegistry()
    for key, default in asdict(TimelineModuleSettings()).items():
        registry.register(SettingSpec(key="timeline_module." + key, default=default,
                                      value_type=type(default), owner="timeline_module"))
    return safe_settings_values({"timeline_module": values}, registry)


def _save_timeline_settings(data, target, *, history=None):
    settings = validate_timeline_settings(data)
    from settings_modules.change_history import get_settings_history
    journal = history if history is not None else get_settings_history()
    before = _history_values(asdict(load_timeline_settings_strict(target)))
    after = _history_values(asdict(settings))
    temporary = target.with_suffix(target.suffix + ".tmp")
    serialized = json.dumps(asdict(settings), ensure_ascii=False, indent=2, allow_nan=False)
    if len(serialized.encode("utf-8")) > 131072:
        raise TimelineSettingsError("timeline.settings.store_too_large")
    try:
        with journal.track_write("timeline", before, after,
                                 apply_boundaries={key: "timeline_recreation" for key in after}):
            temporary.write_text(serialized, encoding="utf-8")
            os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise TimelineSettingsError("timeline.settings.write_failed") from exc
    return settings


def update_timeline_settings(transform, path: Path | None = None, *, history=None) -> TimelineModuleSettings:
    target = path or timeline_settings_path()
    with _timeline_write_lock(target):
        current = load_timeline_settings_strict(target)
        return _save_timeline_settings(transform(asdict(current)), target, history=history)


def save_timeline_settings_draft(implementation, baseline: TimelineModuleSettings,
                                 path: Path | None = None, *, history=None,
                                 thumbnail_markup: bool | None = None) -> TimelineModuleSettings:
    """Save the fields a settings page edits; ``None`` leaves a field alone.

    Only fields changed against ``baseline`` are written. A field changed
    elsewhere since the page read ``baseline`` is a conflict, not overwritten.
    """
    if type(implementation) is not str or implementation not in {"advanced", "legacy"}:
        raise TimelineSettingsError("timeline.settings.invalid_implementation")
    if thumbnail_markup is not None and type(thumbnail_markup) is not bool:
        raise TimelineSettingsError("timeline.settings.invalid_boolean")
    edited = {"implementation": implementation}
    if thumbnail_markup is not None:
        edited["thumbnail_markup"] = thumbnail_markup
    def transform(current):
        for key, value in edited.items():
            if value == getattr(baseline, key):
                continue
            if current[key] != getattr(baseline, key):
                raise TimelineSettingsError("timeline.settings.draft_conflict")
            current[key] = value
        return current
    return update_timeline_settings(transform, path, history=history)
