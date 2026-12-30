"""Saved CV processing of one object: its recipe, without the image it was set up on.

The object itself names its frame (``geometry_source_*``). Repeating the image
here made every move, save and import of a frame break the processing.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from .authoring_json import encode_authoring_json

PROPERTY_KEY = "cv_compute_binding"
FORMAT = "screph.cv-compute-binding.v2"
FORMAT_V1 = "screph.cv-compute-binding.v1"
_FIELDS = {
    "format",
    "mode",
    "ui_mode",
    "cv_mode",
    "params",
    "pipeline",
    "graph",
    "full_image",
}
_V1_IMAGE_FIELDS = {
    "source_ref",
    "source_sha256",
    "presentation_id",
    "presentation_recipe_hash",
}


def binding_recipe_hash(binding: dict) -> str:
    encoded = json.dumps(
        binding, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _without_image(value: object) -> object:
    """A binding saved by an earlier version differs only by the address of its image."""
    if (
        not isinstance(value, dict)
        or value.get("format") != FORMAT_V1
        or set(value) != _FIELDS | _V1_IMAGE_FIELDS
    ):
        return value
    return {**{key: value[key] for key in _FIELDS}, "format": FORMAT}


def validate_binding(value: object) -> dict:
    """Return the binding in the current format; a v1 record and an older graph are converted."""
    value = _without_image(value)
    if (
        not isinstance(value, dict)
        or set(value) != _FIELDS
        or value.get("format") != FORMAT
    ):
        raise ValueError("Invalid CV compute binding format")
    if value["ui_mode"] not in {"single_method", "pipeline_linear", "pipeline_graph"}:
        raise ValueError("Invalid CV compute binding mode")
    for key in ("mode", "cv_mode"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError(f"CV compute binding requires {key}")
    if type(value["full_image"]) is not bool:
        raise ValueError("Invalid CV compute binding scope")
    for key in ("params", "pipeline", "graph"):
        if not isinstance(value[key], dict):
            raise ValueError(f"CV compute binding {key} must be an object")
    if (value["mode"] == "Pipeline") != (value["ui_mode"] != "single_method"):
        raise ValueError("CV compute binding method/runtime mismatch")
    if value["ui_mode"] == "pipeline_linear" and not value["pipeline"]:
        raise ValueError("CV compute binding requires a linear pipeline")
    if value["ui_mode"] == "pipeline_graph":
        if not value["graph"]:
            raise ValueError("CV compute binding requires a method graph")
        from .pipeline.method_graph_ui.models import current_graph_payload

        value = {**value, "graph": current_graph_payload(value["graph"])}
    encode_authoring_json(value, "CV compute binding")
    return deepcopy(value)


def binding_from_request(request) -> dict:
    return validate_binding(
        {
            "format": FORMAT,
            "mode": request.mode,
            "ui_mode": request.ui_mode,
            "cv_mode": request.cv_app_mode,
            "params": json.loads(request.params_json),
            "pipeline": json.loads(request.pipeline_json or "{}"),
            "graph": json.loads(request.method_flow_json or "{}"),
            "full_image": request.is_full_image,
        }
    )


def reads_processed_view(request) -> bool:
    """The calculation read a processed view, not the image the object is drawn on."""
    return request.roi_input_token().get("presentation_kind") == "processed_raster"


def binding_matches_request(binding: dict | None, request) -> bool:
    """Whether ``request`` computed the processing that ``binding`` names."""
    return (
        binding is not None
        and not reads_processed_view(request)
        and binding == binding_from_request(request)
    )


def element_binding(element) -> dict | None:
    properties = getattr(element, "properties", None) or {}
    value = properties.get(PROPERTY_KEY)
    return validate_binding(value) if value is not None else None
