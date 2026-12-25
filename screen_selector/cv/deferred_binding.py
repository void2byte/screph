"""Versioned authored CV intent for a region whose calculation was deferred."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

PROPERTY_KEY = "cv_compute_binding"
FORMAT = "screph.cv-compute-binding.v1"
_FIELDS = {
    "format",
    "mode",
    "ui_mode",
    "cv_mode",
    "params",
    "pipeline",
    "graph",
    "full_image",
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


def validate_binding(value: object) -> dict:
    if (
        not isinstance(value, dict)
        or set(value) != _FIELDS
        or value.get("format") != FORMAT
    ):
        raise ValueError("Invalid CV compute binding format")
    if value["ui_mode"] not in {"single_method", "pipeline_linear", "pipeline_graph"}:
        raise ValueError("Invalid CV compute binding mode")
    for key in ("mode", "cv_mode", "source_ref"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError(f"CV compute binding requires {key}")
    if (
        not all(
            isinstance(value[key], str)
            for key in ("source_sha256", "presentation_id", "presentation_recipe_hash")
        )
        or type(value["full_image"]) is not bool
    ):
        raise ValueError("Invalid CV compute binding source/scope")
    for key in ("params", "pipeline", "graph"):
        if not isinstance(value[key], dict):
            raise ValueError(f"CV compute binding {key} must be an object")
    if (value["mode"] == "Pipeline") != (value["ui_mode"] != "single_method"):
        raise ValueError("CV compute binding method/runtime mismatch")
    if value["ui_mode"] == "pipeline_linear" and not value["pipeline"]:
        raise ValueError("CV compute binding requires a linear pipeline")
    if value["ui_mode"] == "pipeline_graph" and not value["graph"]:
        raise ValueError("CV compute binding requires a method graph")
    if len(json.dumps(value, allow_nan=False).encode()) > 512 * 1024:
        raise ValueError("CV compute binding exceeds its metadata budget")
    return deepcopy(value)


def binding_from_request(request) -> dict:
    token = request.roi_input_token()
    derived = token.get("presentation_kind") == "processed_raster"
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
            "source_ref": request.execution_recipe().lineage.canonical_source_ref,
            "source_sha256": str(token.get("canonical_source_sha256") or ""),
            "presentation_id": (
                str(token.get("presentation_id") or "") if derived else ""
            ),
            "presentation_recipe_hash": (
                str(token.get("execution_recipe_hash") or "") if derived else ""
            ),
        }
    )


def binding_matches_request(binding: dict | None, request) -> bool:
    """Whether ``request`` computed the processing that ``binding`` names.

    The source location may differ from the request's: publishing the same
    bytes elsewhere (Save As writes the source under another artifact folder)
    moves the binding's ``source_ref``. That is the same source only when the
    byte identity ``source_sha256`` is known and equal on both sides.
    """
    if binding is None:
        return False
    produced = binding_from_request(request)
    if binding == produced:
        return True
    return (
        bool(binding["source_sha256"])
        and binding["source_sha256"] == produced["source_sha256"]
        and {**produced, "source_ref": binding["source_ref"]} == binding
    )


def element_binding(element) -> dict | None:
    properties = getattr(element, "properties", None) or {}
    value = properties.get(PROPERTY_KEY)
    return validate_binding(value) if value is not None else None
