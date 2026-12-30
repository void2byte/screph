"""Serialization: elements."""

from __future__ import annotations

import uuid
from typing import Any, Dict
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.markup_types import migrate_removed_gui_markup_type
from screen_selector.selector.application.authoring.cv_state import (
    PROPERTY_KEY as CV_RESULT_PROPERTY_KEY, read_saved_processing, validate_receipt,
)

from screen_selector.selector.domain.models import (
    ElementType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.selection_area import (
    is_selection_area,
    selection_area_membership_policy,
)
from screen_selector.selector.domain.semantic_command_audit import (
    compact_properties_for_project,
)

from .contracts import logger


def image_annotation_entry_to_dict(entry: ImageAnnotationEntry) -> Dict[str, Any]:
    try:
        from screen_selector.selector.application.image_series_annotation_targets import (
            refresh_image_series_annotation_state,
        )

        refresh_image_series_annotation_state(entry)
    except Exception as exc:
        logger.debug("Could not refresh image annotation state before save: %s", exc)
    data = {
        "image_path": entry.image_path,
        "annotation": entry.annotation,
        "region_id": entry.region_id,
        "timestamp": entry.timestamp,
    }
    if getattr(entry, "cv_metadata_path", ""):
        data["cv_metadata_path"] = entry.cv_metadata_path
    if getattr(entry, "cv_run_id", ""):
        data["cv_run_id"] = entry.cv_run_id
    if getattr(entry, "output_kind", ""):
        data["output_kind"] = entry.output_kind
    if getattr(entry, "assets", None):
        data["assets"] = [
            dict(asset) for asset in list(entry.assets or []) if isinstance(asset, dict)
        ]
    if getattr(entry, "annotation_target_id", ""):
        data["annotation_target_id"] = str(entry.annotation_target_id or "")
    if getattr(entry, "annotation_state", ""):
        data["annotation_state"] = str(entry.annotation_state or "")
    if getattr(entry, "annotation_origin", ""):
        data["annotation_origin"] = str(entry.annotation_origin or "")
    data["annotation_needs_review"] = bool(
        getattr(entry, "annotation_needs_review", False)
    )
    if getattr(entry, "annotation_request_action", ""):
        data["annotation_request_action"] = str(entry.annotation_request_action or "")
    if getattr(entry, "annotation_request_target_kind", ""):
        data["annotation_request_target_kind"] = str(
            entry.annotation_request_target_kind or ""
        )
    if getattr(entry, "cv_metadata", None):
        data["cv_metadata"] = dict(entry.cv_metadata or {})
    return data


def _image_series_artifact_ref_from_assets(data: Dict[str, Any]) -> str:
    assets = [
        dict(asset)
        for asset in list(data.get("assets", []) or [])
        if isinstance(asset, dict)
    ]
    output_kind = str(data.get("output_kind") or "").strip().lower()
    if output_kind:
        for asset in assets:
            asset_kind = str(asset.get("kind") or asset.get("role") or "").lower()
            if asset_kind == output_kind:
                return str(asset.get("artifact_ref") or asset.get("ref") or "")
    for asset in assets:
        asset_kind = str(asset.get("kind") or "").strip().lower()
        asset_role = str(asset.get("role") or "").strip().lower()
        if asset_role == "image_series" or asset_kind == "element_view":
            return str(asset.get("artifact_ref") or asset.get("ref") or "")
    for asset in assets:
        ref = str(asset.get("artifact_ref") or asset.get("ref") or "")
        if ref:
            return ref
    return str(data.get("artifact_ref") or data.get("ref") or "")


def image_annotation_entry_from_dict(data: Dict[str, Any]) -> ImageAnnotationEntry:
    entry = ImageAnnotationEntry(
        image_path=data.get("image_path", ""),
        annotation=data.get("annotation", ""),
        region_id=data.get("region_id", ""),
        timestamp=data.get("timestamp", ""),
        cv_metadata=dict(data.get("cv_metadata", {}) or {}),
        cv_metadata_path=data.get("cv_metadata_path", ""),
        cv_run_id=data.get("cv_run_id", ""),
        artifact_ref=_image_series_artifact_ref_from_assets(data),
        output_kind=data.get("output_kind", ""),
        assets=[
            dict(asset)
            for asset in list(data.get("assets", []) or [])
            if isinstance(asset, dict)
        ],
        write_report=dict(data.get("write_report", {}) or {}),
        annotation_target_id=str(data.get("annotation_target_id") or ""),
        annotation_state=str(data.get("annotation_state") or ""),
        annotation_origin=str(data.get("annotation_origin") or ""),
        annotation_needs_review=bool(data.get("annotation_needs_review") or False),
        annotation_request_action=str(data.get("annotation_request_action") or ""),
        annotation_request_target_kind=str(
            data.get("annotation_request_target_kind") or ""
        ),
    )
    try:
        from screen_selector.selector.application.image_series_annotation_targets import (
            refresh_image_series_annotation_state,
        )

        refresh_image_series_annotation_state(entry)
    except Exception as exc:
        logger.debug("Could not refresh image annotation state after load: %s", exc)
    return entry


def screen_element_to_dict(element: ScreenElement) -> Dict[str, Any]:
    validate_screen_element(element)
    return screen_element_data(element)


def validate_screen_element(element: ScreenElement) -> None:
    """Refuse an element whose CV, lifecycle, dataset or area state cannot be saved."""
    element_binding(element)
    receipt = (getattr(element, "properties", None) or {}).get(CV_RESULT_PROPERTY_KEY)
    if receipt is not None:
        validate_receipt(receipt)
    from screen_selector.selector.domain.dataset_annotations import dataset_annotation
    from screen_selector.selector.domain.dataset_relations import dataset_binding

    dataset_binding(element)
    dataset_annotation(element)
    if is_selection_area(element):
        selection_area_membership_policy(element)


def screen_element_data(element: ScreenElement) -> Dict[str, Any]:
    """The saved fields of an element, without the checks of saving.

    A project revision restates every element on each agent call; the checks
    cost most of that and do not change the fields. One function keeps a new
    saved field in both.
    """
    geometry = element.geometry_v1
    bounds = geometry.bounds
    data: Dict[str, Any] = {
        "id": element.id,
        "uuid_val": element.uuid_val,
        "display_id": element.display_id or element.id or None,
        "name": element.name,
        "bounding_box": {
            "x1": int(round(bounds.left)),
            "y1": int(round(bounds.top)),
            "width": int(round(bounds.width)),
            "height": int(round(bounds.height)),
        },
        "geometry": geometry.to_payload(),
        "description_human": element.description_human,
        "parent_id": element.parent_id,
        "children_ids": element.children_ids,
        "image_series": [
            image_annotation_entry_to_dict(entry) for entry in element.image_series
        ],
    }
    if element.element_type != ElementType.GENERIC:
        data["element_type"] = element.element_type.value
    if getattr(element, "type_namespace", ""):
        data["type_namespace"] = str(element.type_namespace)
    if getattr(element, "type_catalog_id", ""):
        data["type_catalog_id"] = str(element.type_catalog_id)
    if getattr(element, "type_id", ""):
        data["type_id"] = str(element.type_id)
    if element.description_llm_prompt:
        data["description_llm_prompt"] = element.description_llm_prompt
    if element.ocr_text:
        data["ocr_text"] = element.ocr_text
    if element.ocr_confidence != 0.0:
        data["ocr_confidence"] = element.ocr_confidence
    source_properties = dict(element.properties or {})
    properties = compact_properties_for_project(source_properties)
    for geometry_property in (
        "geometry_revision",
        "geometry_source_revision",
        "geometry_source_size_px",
        "geometry_coordinate_space",
    ):
        properties.pop(geometry_property, None)
    if properties:
        data["properties"] = properties
    return data


def screen_element_from_dict(data: Dict[str, Any]) -> ScreenElement:
    removed = {"voice_annotation_text", "main_annotation"}
    present = sorted(removed.intersection(data))
    if present:
        raise ValueError(
            "Removed screen-element fields are not supported: " + ", ".join(present)
        )
    bbox = data.get("bounding_box", {})
    uuid_value = data.get("uuid_val", data.get("id", str(uuid.uuid4())))
    if not isinstance(uuid_value, str):
        uuid_value = str(uuid_value)

    numerical_id = data.get("id", "")
    if data.get("uuid_val") is None and data.get("id") == uuid_value:
        numerical_id = ""
    element_type, type_catalog_id, type_id = migrate_removed_gui_markup_type(
        data.get("element_type", "generic"), data.get("type_catalog_id", ""), data.get("type_id", ""))

    element = ScreenElement(
        id=numerical_id,
        uuid_val=uuid_value,
        display_id=data.get("display_id"),
        name=data.get("name", data.get("label", "")),
        element_type=ElementType.from_string(element_type),
        x1=int(bbox.get("x1", 0)),
        y1=int(bbox.get("y1", 0)),
        x2=int(bbox.get("x1", 0)) + int(bbox.get("width", 0)),
        y2=int(bbox.get("y1", 0)) + int(bbox.get("height", 0)),
        description_human=data.get("description_human", ""),
        description_llm_prompt=data.get("description_llm_prompt", ""),
        ocr_text=data.get("ocr_text", ""),
        ocr_confidence=float(data.get("ocr_confidence", 0.0)),
        parent_id=data.get("parent_id"),
        children_ids=data.get("children_ids", []),
        image_series=[
            image_annotation_entry_from_dict(entry)
            for entry in data.get("image_series", [])
        ],
        type_namespace=data.get("type_namespace", ""),
        type_catalog_id=type_catalog_id,
        type_id=type_id,
        properties=read_saved_processing(data.get("properties", {})),
    )
    geometry_payload = data.get("geometry")
    if not isinstance(geometry_payload, dict):
        raise ValueError("Screen element Geometry V1 payload is required.")
    from screen_selector.selector.domain.geometry import GeometryV1

    element.geometry_v1 = GeometryV1.from_payload(geometry_payload)
    from screen_selector.selector.domain.dataset_annotations import dataset_annotation
    from screen_selector.selector.domain.dataset_relations import dataset_binding

    dataset_binding(element)
    dataset_annotation(element)
    element_binding(element)
    receipt = (getattr(element, "properties", None) or {}).get(CV_RESULT_PROPERTY_KEY)
    if receipt is not None:
        validate_receipt(receipt)
    return element
