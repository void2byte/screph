"""Strict metadata-only Selector policy at the desktop delivery boundary."""

import json
import math
import re


def _fields(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError("Unsupported Selector metadata fields")


def _choice(value, choices):
    if type(value) is not str or value not in choices:
        raise ValueError("Unsupported Selector metadata value")


def validate_domain_metadata(item, properties):
    """Validate refs and bounded geometry; never accept arbitrary owner data."""
    if type(properties) is not dict:
        raise ValueError("Domain metadata must be an object")
    target = item["target"]
    schema = properties.get("schema")
    if schema == "cv-result-feedback.v1":
        from .cv_result_policy import validate_cv_result_metadata
        return validate_cv_result_metadata(item, properties)
    if schema == "learning-entity-feedback.v1":
        from .learning_entity_policy import validate_learning_entity_metadata
        return validate_learning_entity_metadata(item, properties)
    if schema in ("selector-group-feedback.v1", "capture-track-feedback.v1"):
        from .collection_policy import validate_collection_metadata
        return validate_collection_metadata(item, properties)
    if (type(properties.get("schema")) is str
            and properties["schema"] in {"learning-artifact-feedback.v1", "cv-run-feedback.v1"}):
        from .artifact_policy import validate_artifact_metadata
        return validate_artifact_metadata(item, properties)
    if target.get("owner") in {"cv", "capture", "learning"}:
        from .authoring_policy import validate_authoring_metadata
        return validate_authoring_metadata(item, properties)
    if (item["level"] != "domain" or item["status"] != "ready"
            or target["kind"] != "domain" or target["owner"] != "selector"
            or target["revision"] != ""):
        raise ValueError("Unsupported Selector observation")
    _fields(properties, {"schema", "source", "object_kind", "entity_kind", "revision_status",
                         "geometry", "relation", "selection", "context"})
    if properties["schema"] != "selector-feedback.v1" or properties["revision_status"] != "unknown":
        raise ValueError("Unsupported Selector revision")
    _choice(properties["source"], {"canvas", "tree", "selection"})
    source_context = properties["context"]
    _fields(source_context, {"coordinate_space", "geometry_source_fingerprint", "source_fingerprint",
                             "frame_fingerprint", "presentation_fingerprint", "identity_status"})
    _choice(source_context["coordinate_space"], {"screenshot_raw_px", "canvas_logical_px",
        "screen_physical_px", "screen_logical_px", "window_logical_px", "window_client_logical_px", "unknown"})
    fingerprints = [source_context[field] for field in ("geometry_source_fingerprint",
                     "source_fingerprint", "frame_fingerprint", "presentation_fingerprint")]
    if any(type(value) is not str or (value and not re.fullmatch(r"[0-9a-f]{64}", value))
           for value in fingerprints):
        raise ValueError("Invalid Selector source fingerprint")
    if source_context["identity_status"] != ("opaque" if any(fingerprints) else "unknown"):
        raise ValueError("Invalid Selector source identity status")
    _choice(properties["object_kind"], {"element", "feature", "edge"})
    expected_entities = {"element": {"element", "selection_area"},
                         "feature": {"feature"}, "edge": {"relation"}}
    _choice(properties["entity_kind"], expected_entities[properties["object_kind"]])
    try:
        key = json.loads(target["key"])
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Invalid Selector object key") from exc
    if (type(key) is not list or len(key) != 4
            or any(type(part) is not str or len(part) > 256 for part in key)
            or not re.fullmatch(r"[A-Za-z0-9_-]+", key[0])
            or not re.fullmatch(r"[A-Za-z0-9_-]+", key[2])
            or key != [target["project_id"], properties["object_kind"], key[2], ""]
            or json.dumps(key, ensure_ascii=False, separators=(",", ":")) != target["key"]):
        raise ValueError("Invalid Selector object identity")
    selection = properties["selection"]
    _fields(selection, {"active", "in_set"})
    if any(type(value) is not bool for value in selection.values()):
        raise ValueError("Invalid Selector selection")
    relation = properties["relation"]
    geometry = properties["geometry"]
    if properties["object_kind"] == "edge":
        if geometry is not None:
            raise ValueError("Relations cannot carry geometry")
        _fields(relation, {"kind", "source_kind", "target_kind"})
        _choice(relation["kind"], {"hierarchy", "association", "dataset_model"})
        for field in ("source_kind", "target_kind"):
            _choice(relation[field], {"element", "feature", "dataset_model"})
    elif relation is not None:
        raise ValueError("Only relations carry relation metadata")
    if geometry is None:
        if properties["object_kind"] == "element":
            raise ValueError("Element geometry is required")
        return
    _fields(geometry, {"kind", "bounds", "point_count", "closed", "geometry_revision"})
    _choice(geometry["kind"], {"rect", "ellipse", "polygon", "polyline"})
    if (type(geometry["closed"]) is not bool
            or type(geometry["point_count"]) is not int or not 0 <= geometry["point_count"] <= 8192
            or type(geometry["geometry_revision"]) is not int
            or not 0 <= geometry["geometry_revision"] <= 2**53 - 1):
        raise ValueError("Invalid Selector geometry metadata")
    bounds = geometry["bounds"]
    _fields(bounds, {"x", "y", "width", "height"})
    for value in bounds.values():
        if (type(value) not in (int, float) or not -(2**31) <= value <= 2**31 - 1
                or not math.isfinite(value)):
            raise ValueError("Invalid Selector geometry bounds")
    if (bounds["width"] < 0 or bounds["height"] < 0
            or bounds["width"] == bounds["height"] == 0):
        raise ValueError("Invalid Selector geometry extent")
