"""Selection of already captured, closed UI metadata for support delivery."""

from __future__ import annotations

from dataclasses import replace
import json

from ui_common.context_picker.contracts import (CAPTION_KINDS, MAX_CAPTION, Observation, ProjectedUIObservation,
                                                canonical_bytes)


UI_KINDS = frozenset({"widget", "choice", "button", "combo", "field", "tabs",
                      "menu", "menu_action", "tab"})
FIELD_ORDER = ("caption", "size", "position", "enabled", "checked")
UI_SCHEMA = "ui-feedback.v2"
CAPTION_SCHEMA = "ui-feedback.v3"


def valid_caption(value: object, kind: object) -> bool:
    return (kind in CAPTION_KINDS and type(value) is str and 1 <= len(value) <= MAX_CAPTION
            and value == value.strip() and value.isprintable())


def _captured_properties(observation: Observation) -> dict:
    if (type(observation) is not Observation or observation.target.kind != "ui"
            or observation.level != "ui" or observation.status != "ready"
            or observation.target.owner != observation.surface_id):
        raise ValueError("UI selection requires a ready captured UI observation")
    properties = json.loads(observation.properties_json)
    if (type(properties) is not dict or not {"kind", "enabled"} <= set(properties)
            or set(properties) - {"kind", "enabled", "checked", "caption"}
            or type(properties["kind"]) is not str or properties["kind"] not in UI_KINDS
            or type(properties["enabled"]) is not bool
            or "checked" in properties and type(properties["checked"]) is not bool
            or "caption" in properties and not valid_caption(properties["caption"], properties["kind"])):
        raise ValueError("Unsupported captured UI metadata")
    return properties


def available_fields(observation: Observation) -> tuple[str, ...]:
    properties = _captured_properties(observation)
    return tuple(field for field in FIELD_ORDER if field in ("size", "position") or field in properties)


def default_fields(observation: Observation) -> tuple[str, ...]:
    """What a new object carries until the person changes it in its menu."""
    return tuple(field for field in ("caption", "size") if field in available_fields(observation))


def normalize_selected_fields(observation: Observation, fields) -> tuple[str, ...]:
    if type(fields) not in (tuple, list, set, frozenset) or any(type(item) is not str for item in fields):
        raise ValueError("Invalid selected UI fields")
    chosen = tuple(fields)
    if len(chosen) != len(set(chosen)) or not set(chosen) <= set(available_fields(observation)):
        raise ValueError("Unavailable UI field selected")
    return tuple(field for field in FIELD_ORDER if field in chosen)


def project_ui_observation(observation: Observation, fields) -> ProjectedUIObservation:
    chosen = normalize_selected_fields(observation, fields)
    captured = _captured_properties(observation)
    properties = {"schema": CAPTION_SCHEMA if "caption" in chosen else UI_SCHEMA, "kind": captured["kind"]}
    for field in ("enabled", "checked", "caption"):
        if field in chosen:
            properties[field] = captured[field]
    return ProjectedUIObservation(
        observation.id, observation.target, observation.surface_id,
        observation.captured_at, observation.label,
        canonical_bytes(properties).decode("utf-8"),
        (observation.rect.width, observation.rect.height) if "size" in chosen else None,
        (observation.rect.x, observation.rect.y) if "position" in chosen else None,
    )


def without_caption(observation: ProjectedUIObservation) -> ProjectedUIObservation:
    properties = json.loads(observation.properties_json)
    if properties.pop("caption", None) is None:
        return observation
    properties["schema"] = UI_SCHEMA
    return replace(observation, properties_json=canonical_bytes(properties).decode("utf-8"))


def validate_projected_ui(observation: ProjectedUIObservation) -> None:
    if type(observation) is not ProjectedUIObservation:
        raise ValueError("Expected projected UI observation")
    properties = json.loads(observation.properties_json)
    schema = properties.get("schema") if type(properties) is dict else None
    optional = {"enabled", "checked"} | ({"caption"} if schema == CAPTION_SCHEMA else set())
    if (schema not in (UI_SCHEMA, CAPTION_SCHEMA)
            or not {"schema", "kind"} <= set(properties) or set(properties) - {"schema", "kind"} - optional
            or type(properties["kind"]) is not str or properties["kind"] not in UI_KINDS
            or "enabled" in properties and type(properties["enabled"]) is not bool
            or "checked" in properties and type(properties["checked"]) is not bool
            or "caption" in properties and not valid_caption(properties["caption"], properties["kind"])):
        raise ValueError("Unsupported projected UI metadata")
