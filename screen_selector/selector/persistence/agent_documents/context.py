"""Agent documents: context."""

from __future__ import annotations

from pathlib import Path
from copy import deepcopy
from typing import Any, Mapping

from .contracts import (
    AGENT_DOCUMENT_SCHEMA_URI,
    AGENT_DOCUMENT_SCHEMA_VERSION,
    _ProjectionAudit,
    _SourceDocument,
)
from .entities import (
    _project_element,
    _project_feature,
    _project_generic_entity,
    _project_section,
    _project_source_images,
)
from .io import _project_relative_ref
from .profile import _requires_cv_code
from .resources import _collect_resource_catalog, _result_summaries
from .sanitizing import (
    _bounded_text,
    _drop_empty,
    _drop_empty_recursive,
    _mapping,
    _bounded_value,
)


def _build_context_payload(
    *,
    canonical_path: Path,
    canonical_payload: Mapping[str, Any],
    canonical_digest: str,
    projection_root: Path,
    projection_id: str,
    profile: Mapping[str, Any],
    source_documents: tuple[_SourceDocument, ...],
    audit: _ProjectionAudit,
) -> dict[str, Any]:
    project_info = _mapping(canonical_payload.get("project_info"))
    coordinate_contract = _mapping(canonical_payload.get("coordinate_contract"))
    geometry_defaults = {
        key: coordinate_contract[key]
        for key in ("space", "origin", "units")
        if key in coordinate_contract
    }
    project = _drop_empty(
        {
            "project_id": str(
                project_info.get("project_id")
                or canonical_payload.get("project_id")
                or ""
            ),
            "name": str(project_info.get("name") or canonical_path.stem),
            "description_human": _bounded_text(
                project_info.get("description")
                or project_info.get("description_human")
                or canonical_payload.get("description_human"),
                path="project.description_human",
                profile=profile,
                audit=audit,
            ),
            "program_mode": str(
                _mapping(canonical_payload.get("save_profile")).get("target_id")
                or canonical_payload.get("program_mode")
                or ""
            ),
        }
    )
    target = canonical_payload.get("platform_target")
    if target:
        from mode_plugins.project_target import validate_target_state
        # Target requirements are mandatory immutable delivery context; compact
        # document profiles must not truncate or omit a custom target contract.
        project["platform_target"] = deepcopy(validate_target_state(target)["active"])

    entities = {
        "elements": _project_section(
            canonical_payload.get("gui_elements"),
            source_name="gui_elements",
            projector=lambda item, path: _project_element(
                item,
                path=path,
                profile=profile,
                geometry_defaults=geometry_defaults,
                audit=audit,
            ),
            profile=profile,
            audit=audit,
        ),
        "features": _project_section(
            canonical_payload.get("image_features"),
            source_name="image_features",
            projector=lambda item, path: _project_feature(
                item,
                path=path,
                profile=profile,
                geometry_defaults=geometry_defaults,
                audit=audit,
            ),
            profile=profile,
            audit=audit,
        ),
        "feature_matches": _project_section(
            canonical_payload.get("feature_matches"),
            source_name="feature_matches",
            projector=lambda item, path: _project_generic_entity(
                item,
                path=path,
                keys=(
                    "id",
                    "feature_id",
                    "owner_element_id",
                    "kind",
                    "source_id",
                    "target_id",
                    "score",
                    "confidence",
                    "status",
                    "source",
                    "target_point",
                    "coordinate_contract",
                    "geometry",
                    "bounding_box",
                    "bbox",
                ),
                profile=profile,
                geometry_defaults=geometry_defaults,
                audit=audit,
            ),
            profile=profile,
            audit=audit,
        ),
        "groups": _project_section(
            canonical_payload.get("markup_groups"),
            source_name="markup_groups",
            projector=lambda item, path: _project_generic_entity(
                item,
                path=path,
                keys=(
                    "id",
                    "name",
                    "label",
                    "type_id",
                    "type_namespace",
                    "group_kind",
                    "description_human",
                    "children_ids",
                    "member_ids",
                    "members",
                    "geometry",
                    "bounding_box",
                    "bbox",
                ),
                profile=profile,
                geometry_defaults=geometry_defaults,
                audit=audit,
            ),
            profile=profile,
            audit=audit,
        ),
    }
    if bool(profile["include_relations"]):
        from screen_selector.selector.domain.dataset_relations import (
            project_dataset_model_relation,
        )

        entities["relations"] = _project_section(
            canonical_payload.get("edges"),
            source_name="edges",
            projector=lambda item, path: _project_generic_entity(
                project_dataset_model_relation(item),
                path=path,
                keys=(
                    "id",
                    "name",
                    "label",
                    "type",
                    "relation_type",
                    "edge_type",
                    "source",
                    "target",
                    "canvas_anchors",
                    "source_id",
                    "target_id",
                    "description",
                    "description_human",
                    "properties",
                ),
                profile=profile,
                geometry_defaults=geometry_defaults,
                audit=audit,
            ),
            profile=profile,
            audit=audit,
        )
    elif canonical_payload.get("edges"):
        audit.omitted_sections["edges"] = "disabled_by_profile"

    source_images = _project_source_images(
        canonical_payload.get("source_images"),
        profile=profile,
        audit=audit,
    )
    resources = (
        _collect_resource_catalog(
            source_documents,
            project_dir=canonical_path.parent,
            profile=profile,
            audit=audit,
        )
        if bool(profile["include_visual_resource_catalog"])
        else []
    )
    if not bool(profile["include_visual_resource_catalog"]):
        audit.omitted_sections["resource_catalog"] = "disabled_by_profile"

    context: dict[str, Any] = {
        "$schema": AGENT_DOCUMENT_SCHEMA_URI,
        "json_role": "agent_document_projection",
        "schema_version": AGENT_DOCUMENT_SCHEMA_VERSION,
        "projection_id": projection_id,
        "canonical_sha256_bytes": canonical_digest,
        "profile": dict(profile),
        "source_documents": {
            "base": "canonical_project_directory",
            "manifest_ref": _project_relative_ref(
                canonical_path.parent,
                projection_root / "current" / "manifest.json",
            ),
            "items": [item.public_payload() for item in source_documents],
        },
        "project": project,
        "geometry_defaults": geometry_defaults,
        "entities": entities,
        "source_images": source_images,
        "resources": resources,
    }
    if _requires_cv_code(canonical_payload):
        context["cv_delivery"] = {
            "mode": "code",
            "coverage": "complete",
            "read_before_use": True,
            "source_ids": [
                item.source_id for item in source_documents if item.required_for_cv_code
            ],
        }
    if bool(profile["include_cv_summaries"]):
        context["result_summaries"] = _result_summaries(
            source_documents,
            profile=profile,
            audit=audit,
        )
    else:
        audit.omitted_sections["result_summaries"] = "disabled_by_profile"
    if bool(profile["include_capture_context"]):
        context["capture"] = _drop_empty(
            {
                "context": _bounded_value(
                    canonical_payload.get("context"),
                    path="capture.context",
                    profile=profile,
                    audit=audit,
                ),
                "capture_context": _bounded_value(
                    canonical_payload.get("capture_context"),
                    path="capture.capture_context",
                    profile=profile,
                    audit=audit,
                ),
            }
        )
    else:
        for name in ("context", "capture_context"):
            if canonical_payload.get(name):
                audit.omitted_sections[name] = "disabled_by_profile"
    if bool(profile["include_ui_state"]):
        context["editor_state"] = _drop_empty(
            {
                key: _bounded_value(
                    canonical_payload.get(key),
                    path=f"editor_state.{key}",
                    profile=profile,
                    audit=audit,
                )
                for key in (
                    "canvas_object_state",
                    "canvas_layer_state",
                    "timeline_selection",
                )
            }
        )
    else:
        for name in (
            "canvas_object_state",
            "canvas_layer_state",
            "timeline_selection",
        ):
            if canonical_payload.get(name):
                audit.omitted_sections[name] = "disabled_by_profile"
    if bool(profile["include_diagnostics"]):
        context["diagnostics"] = _bounded_value(
            canonical_payload.get("metadata"),
            path="diagnostics",
            profile=profile,
            audit=audit,
        )
    elif canonical_payload.get("metadata"):
        audit.omitted_sections["metadata"] = "disabled_by_profile"

    handled = {
        "$schema",
        "json_role",
        "schema_version",
        "project_info",
        "project_id",
        "program_mode",
        "platform_target",
        "description_human",
        "artifact_root",
        "coordinate_contract",
        "gui_elements",
        "image_features",
        "feature_matches",
        "markup_groups",
        "edges",
        "source_images",
        "context",
        "capture_context",
        "canvas_object_state",
        "canvas_layer_state",
        "timeline_selection",
        "metadata",
        "save_profile",
        "regions",
    }
    for key, value in canonical_payload.items():
        if key not in handled and value not in (None, "", [], {}):
            audit.omitted_sections.setdefault(key, "not_in_projection_contract")
    if canonical_payload.get("regions"):
        audit.omitted_sections["regions"] = (
            "deduplicated_into_elements_and_resource_catalog"
        )
    context["coverage"] = {
        "section_counts": audit.section_counts,
        "omitted_sections": [
            {"path": key, "reason": value}
            for key, value in sorted(audit.omitted_sections.items())
        ],
        "truncated_fields": list(audit.truncated_fields),
        "removed_absolute_paths": audit.removed_absolute_paths,
        "collapsed_resource_duplicates": audit.collapsed_resource_duplicates,
        "canonical_available_in_archive": True,
    }
    result = _drop_empty_recursive(
        context,
        keep_empty=bool(profile["include_empty_sections"]),
    )
    if target:
        result["project"]["platform_target"] = deepcopy(project["platform_target"])
    return result
