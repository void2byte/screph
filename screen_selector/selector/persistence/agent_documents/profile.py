"""Agent documents: profile."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Mapping

from .contracts import AgentDocumentAdapterError


def _embedded_profile(canonical_payload: Mapping[str, Any]) -> dict[str, Any]:
    save_profile = canonical_payload.get("save_profile")
    if not isinstance(save_profile, Mapping):
        return _profile_payload(None)
    result_project = save_profile.get("result_project")
    if not isinstance(result_project, Mapping):
        return _profile_payload(None)
    return _profile_payload(result_project.get("agent_documents"))


def _requires_cv_code(payload: Mapping[str, Any]) -> bool:
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

    return project_cv_delivery_profile(payload).mode == "code"


def _profile_payload(profile: object) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "enabled": False,
        "use_for_agent_handoff": True,
        "detail_level": "balanced",
        "archive_referenced_json": True,
        "include_geometry": True,
        "include_relations": True,
        "include_visual_resource_catalog": True,
        "include_cv_summaries": True,
        "include_capture_context": False,
        "include_ui_state": False,
        "include_diagnostics": False,
        "include_empty_sections": False,
        "pretty_print": False,
        "max_entities_per_section": 500,
        "max_text_chars": 4000,
    }
    if profile is None:
        raw: Mapping[str, Any] = {}
    elif isinstance(profile, Mapping):
        raw = profile
    elif is_dataclass(profile):
        raw = asdict(profile)
    else:
        raw = {key: getattr(profile, key) for key in defaults if hasattr(profile, key)}
    result = dict(defaults)
    bool_keys = {
        "enabled",
        "use_for_agent_handoff",
        "archive_referenced_json",
        "include_geometry",
        "include_relations",
        "include_visual_resource_catalog",
        "include_cv_summaries",
        "include_capture_context",
        "include_ui_state",
        "include_diagnostics",
        "include_empty_sections",
        "pretty_print",
    }
    for key in bool_keys:
        if key in raw:
            if not isinstance(raw[key], bool):
                raise AgentDocumentAdapterError(f"{key} must be a boolean")
            result[key] = raw[key]
    raw_detail = raw.get("detail_level", defaults["detail_level"])
    if not isinstance(raw_detail, str):
        raise AgentDocumentAdapterError("detail_level must be a string")
    detail = raw_detail.strip()
    if detail not in {"compact", "balanced", "audit"}:
        raise AgentDocumentAdapterError(
            f"unsupported agent document detail_level: {detail!r}"
        )
    result["detail_level"] = detail
    result["max_entities_per_section"] = _bounded_integer(
        raw.get("max_entities_per_section", defaults["max_entities_per_section"]),
        minimum=1,
        maximum=10_000,
        name="max_entities_per_section",
    )
    result["max_text_chars"] = _bounded_integer(
        raw.get("max_text_chars", defaults["max_text_chars"]),
        minimum=128,
        maximum=65_536,
        name="max_text_chars",
    )
    return result


def _bounded_integer(
    value: object,
    *,
    minimum: int,
    maximum: int,
    name: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AgentDocumentAdapterError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise AgentDocumentAdapterError(f"{name} must be in [{minimum}, {maximum}]")
    return value
