import uuid
from typing import Any, Dict

from screen_selector.selector.domain.models import (
    Edge,
    EdgeType,
    ElementType,
    ImageAnnotationEntry,
    PathLink,
    ScreenElement,
)


def image_annotation_entry_to_dict(entry: ImageAnnotationEntry) -> Dict[str, Any]:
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
    if getattr(entry, "artifact_ref", ""):
        data["artifact_ref"] = entry.artifact_ref
    if getattr(entry, "output_kind", ""):
        data["output_kind"] = entry.output_kind
    if getattr(entry, "cv_metadata", None):
        data["cv_metadata"] = dict(entry.cv_metadata or {})
    return data


def image_annotation_entry_from_dict(data: Dict[str, Any]) -> ImageAnnotationEntry:
    return ImageAnnotationEntry(
        image_path=data.get("image_path", ""),
        annotation=data.get("annotation", ""),
        region_id=data.get("region_id", ""),
        timestamp=data.get("timestamp", ""),
        cv_metadata=dict(data.get("cv_metadata", {}) or {}),
        cv_metadata_path=data.get("cv_metadata_path", ""),
        cv_run_id=data.get("cv_run_id", ""),
        artifact_ref=data.get("artifact_ref", ""),
        output_kind=data.get("output_kind", ""),
    )


def path_link_to_dict(link: PathLink) -> Dict[str, Any]:
    return {
        "target_element_id": link.target_element_id,
        "relationship_type": link.relationship_type,
        "annotation": link.annotation,
    }


def path_link_from_dict(data: Dict[str, Any]) -> PathLink:
    return PathLink(
        target_element_id=data.get("target_element_id", ""),
        relationship_type=data.get("relationship_type", ""),
        annotation=data.get("annotation", ""),
    )


def screen_element_to_dict(element: ScreenElement) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": element.id,
        "uuid_val": element.uuid_val,
        "display_id": element.display_id,
        "name": element.name,
        "bounding_box": {
            "x1": element.x1,
            "y1": element.y1,
            "width": element.width,
            "height": element.height,
        },
        "description_human": element.description_human,
        "parent_id": element.parent_id,
        "children_ids": element.children_ids,
        "image_series": [image_annotation_entry_to_dict(entry) for entry in element.image_series],
        "path_links": [path_link_to_dict(link) for link in element.path_links],
    }
    gtype = getattr(element, "geometry_type", "rect")
    gdata = getattr(element, "geometry_data", None)
    if gtype and gtype != "rect":
        data["geometry_type"] = gtype
    if gdata:
        data["geometry_data"] = gdata
    if element.element_type != ElementType.GENERIC:
        data["element_type"] = element.element_type.value
    if element.description_llm_prompt:
        data["description_llm_prompt"] = element.description_llm_prompt
    if element.voice_annotation_text:
        data["voice_annotation_text"] = element.voice_annotation_text
    if element.ocr_text:
        data["ocr_text"] = element.ocr_text
    if element.ocr_confidence != 0.0:
        data["ocr_confidence"] = element.ocr_confidence
    if element.properties:
        data["properties"] = element.properties
    return data


def screen_element_from_dict(data: Dict[str, Any]) -> ScreenElement:
    bbox = data.get("bounding_box", {})
    uuid_value = data.get("uuid_val", data.get("id", str(uuid.uuid4())))
    if not isinstance(uuid_value, str):
        uuid_value = str(uuid_value)

    numerical_id = data.get("id", "")
    if data.get("uuid_val") is None and data.get("id") == uuid_value:
        numerical_id = ""

    element = ScreenElement(
        id=numerical_id,
        uuid_val=uuid_value,
        display_id=data.get("display_id"),
        name=data.get("name", data.get("label", "")),
        element_type=ElementType.from_string(data.get("element_type", "generic")),
        x1=int(bbox.get("x1", 0)),
        y1=int(bbox.get("y1", 0)),
        x2=int(bbox.get("x1", 0)) + int(bbox.get("width", 0)),
        y2=int(bbox.get("y1", 0)) + int(bbox.get("height", 0)),
        description_human=data.get("description_human", data.get("main_annotation", "")),
        description_llm_prompt=data.get("description_llm_prompt", ""),
        voice_annotation_text=data.get("voice_annotation_text", ""),
        ocr_text=data.get("ocr_text", ""),
        ocr_confidence=float(data.get("ocr_confidence", 0.0)),
        parent_id=data.get("parent_id"),
        children_ids=data.get("children_ids", []),
        image_series=[image_annotation_entry_from_dict(entry) for entry in data.get("image_series", [])],
        path_links=[path_link_from_dict(entry) for entry in data.get("path_links", [])],
        properties=data.get("properties", {}),
    )
    gtype = data.get("geometry_type")
    gdata = data.get("geometry_data")
    if gtype:
        setattr(element, "geometry_type", gtype)
    if gdata is not None:
        setattr(element, "geometry_data", gdata)
    return element


def edge_to_dict(edge: Edge) -> Dict[str, Any]:
    return {
        "id": edge.id,
        "source_element_id": edge.source_element_id,
        "target_element_id": edge.target_element_id,
        "edge_type": edge.edge_type.value,
        "description": edge.description,
        "properties": edge.properties,
    }


def edge_from_dict(data: Dict[str, Any]) -> Edge:
    return Edge(
        id=data.get("id", str(uuid.uuid4())),
        source_element_id=data.get("source_element_id", ""),
        target_element_id=data.get("target_element_id", ""),
        edge_type=EdgeType.from_string(data.get("edge_type", "generic_relationship")),
        description=data.get("description", ""),
        properties=data.get("properties", {}),
    )
