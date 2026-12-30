"""Contracts for strict graph data/raster operations, independent of Qt forms."""
from collections.abc import Mapping

from vision.cv_algorithms.raster_composition import MASK_OPERATIONS, blend_images, combine_masks, validate_blend_percent
from ...programmable.values import CVValuePayload
from ...programmable.value_paths import pointer_tokens, scalar_at_path, scalar_kind

DATA_OPERATIONS = {
    "collect_detections": {},
    "place_roi_masks": {"mask_key": "mask"},
    "mask_combine": {"operation": "union"},
    "image_blend": {"percent_b": 50.0},
    "extract_value": {"path": "", "value_type": "any"},
}
VALUE_TYPES = ("any", "number", "text", "boolean", "null")


def validate_data_operation_params(node_type, params):
    defaults = DATA_OPERATIONS[node_type]
    if not isinstance(params, Mapping):
        raise ValueError("Data operation parameters must be a mapping.")
    if set(params) - set(defaults):
        raise ValueError("Unknown data operation parameters.")
    values = {**defaults, **params}
    if node_type == "place_roi_masks" and (not isinstance(values["mask_key"], str) or not values["mask_key"].strip()):
        raise ValueError("Specify the ROI mask output key.")
    if node_type == "mask_combine" and values["operation"] not in MASK_OPERATIONS:
        raise ValueError("Choose union, intersection, A minus B, or XOR.")
    if node_type == "image_blend":
        validate_blend_percent(values["percent_b"])
    if node_type == "extract_value":
        pointer_tokens(values["path"])
        if values["value_type"] not in VALUE_TYPES:
            raise ValueError("Unknown scalar type.")
    return values


def evaluate_data_operation(node_type, params, inputs, *, input_frames=None, source_ports=()):
    values = validate_data_operation_params(node_type, params)
    if node_type == "collect_detections":
        from .roi_operations import collect_detections
        return {"detections": collect_detections(inputs.get("detections"), source_ports, input_frames)}
    if node_type == "place_roi_masks":
        from .roi_operations import place_roi_masks
        return place_roi_masks(inputs.get("values"), values["mask_key"], input_frames["image"])
    if node_type == "mask_combine":
        return {"mask": combine_masks(inputs.get("mask_a"), inputs.get("mask_b"), values["operation"])}
    if node_type == "image_blend":
        return {"image": blend_images(inputs.get("image_a"), inputs.get("image_b"), values["percent_b"])}
    value = scalar_at_path(inputs.get("values"), values["path"])
    if values["value_type"] != "any" and scalar_kind(value) != values["value_type"]:
        raise ValueError(f"Selected field is {scalar_kind(value)}, but {values['value_type']} is required.")
    return {"values": CVValuePayload(value)}
