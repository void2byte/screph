"""Closed, portable contract shared by desktop and isolated ML workers."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from pathlib import Path
import re
from types import MappingProxyType

PROTOCOL_VERSION = "1.0"
MAX_FRAME_BYTES = 64 * 1024 * 1024
MAX_VIDEO_FRAMES = 201
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
ADAPTER_MODELS = {
    "ultralytics.bytetrack": ("yolo11n", "yolo11s"),
    "ultralytics.botsort": ("yolo11n", "yolo11s"),
    "torchvision.raft_small": ("raft-small",),
    "torchvision.raft_large": ("raft-large",),
    "meta.sam2": ("sam2.1-tiny",),
}


class SequenceModelError(RuntimeError):
    """A terminal model or transport contract failure."""


class SequenceInferenceCancelledError(SequenceModelError):
    pass


def reason_token(value: str) -> str:
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) is None:
        raise ValueError("reason must be a bounded ASCII token")
    return value


def bounded_int(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in [{minimum}, {maximum}]")
    return value


def finite_number(value, name, minimum, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be finite in [{minimum}, {maximum}]")
    return float(value)


def model_parameters(adapter_id, parameters):
    if not isinstance(parameters, Mapping) or any(type(key) is not str for key in parameters):
        raise ValueError("parameters must be a string-keyed object")
    if adapter_id.startswith("ultralytics."):
        spec = {
            "confidence": (0.1, 0.001, 1.0), "iou": (0.7, 0.0, 1.0),
            "image_size": (640, 128, 2048), "max_detections": (300, 1, 1000),
            "track_high_thresh": (0.25, 0.0, 1.0), "track_low_thresh": (0.1, 0.0, 1.0),
            "new_track_thresh": (0.25, 0.0, 1.0), "track_buffer": (30, 1, 1000),
            "match_thresh": (0.8, 0.0, 1.0), "frame_rate": (30, 1, 240),
        }
    elif adapter_id.startswith("torchvision."):
        spec = {"num_flow_updates": (12, 1, 32), "grid_step": (24, 1, 1024),
                "max_vectors": (400, 0, 10000)}
    else:
        spec = {}
    if set(parameters) - set(spec):
        raise ValueError("unsupported sequence model parameters: " + ", ".join(sorted(set(parameters) - set(spec))))
    result = {}
    for key, (default, low, high) in spec.items():
        value = parameters.get(key, default)
        result[key] = (bounded_int if type(default) is int else finite_number)(value, key, low, high)
    if "track_low_thresh" in result and result["track_low_thresh"] >= result["track_high_thresh"]:
        raise ValueError("track_low_thresh must be below track_high_thresh")
    if "confidence" in result and result["confidence"] > result["track_low_thresh"]:
        raise ValueError("detector confidence must admit the tracker's low confidence association")
    return result


@dataclass(frozen=True, slots=True)
class SequenceModelConfig:
    adapter_id: str
    model_id: str
    checkpoint_path: str
    checkpoint_sha256: str
    device: str
    parameters: Mapping[str, object]

    def __post_init__(self):
        if type(self.adapter_id) is not str or type(self.model_id) is not str or self.adapter_id not in ADAPTER_MODELS or self.model_id not in ADAPTER_MODELS[self.adapter_id]:
            raise ValueError("unsupported adapter/model combination")
        if type(self.checkpoint_path) is not str or not self.checkpoint_path or not Path(self.checkpoint_path).is_absolute():
            raise ValueError("checkpoint_path must be an absolute file path")
        if type(self.checkpoint_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", self.checkpoint_sha256) is None:
            raise ValueError("checkpoint_sha256 must be lowercase SHA-256")
        if type(self.device) is not str or self.device not in {"cpu", "cuda"}:
            raise ValueError("device must be explicitly cpu or cuda")
        object.__setattr__(self, "parameters", MappingProxyType(model_parameters(self.adapter_id, self.parameters)))

    def to_document(self):
        return {"adapter_id": self.adapter_id, "model_id": self.model_id,
                "checkpoint_path": self.checkpoint_path, "checkpoint_sha256": self.checkpoint_sha256,
                "device": self.device, "parameters": dict(self.parameters)}

    @classmethod
    def from_document(cls, document):
        if not isinstance(document, Mapping) or set(document) != {
            "adapter_id", "model_id", "checkpoint_path", "checkpoint_sha256", "device", "parameters"
        }:
            raise ValueError("expected exact SequenceModelConfig document")
        return cls(**document)


def validate_prediction(document, adapter_id, width, height):
    """Validate bounded output values before temporal consumers can publish them."""
    if type(document) is not dict or document.get("width") != width or document.get("height") != height:
        raise ValueError("prediction dimensions do not match the submitted frame")
    if type(document["width"]) is not int or type(document["height"]) is not int:
        raise ValueError("prediction dimensions must be exact integers")
    if adapter_id.startswith("ultralytics."):
        if set(document) != {"kind","width","height","tracks","with_reid"} or document["kind"] != "tracks" or document["with_reid"] is not False:
            raise ValueError("unsupported tracker prediction document")
        tracks = document["tracks"]
        if type(tracks) is not list or len(tracks) > 1000:
            raise ValueError("tracker predictions exceed their budget")
        ids = set()
        for row in tracks:
            if type(row) is not dict or set(row) != {"track_id","bbox_xywh","confidence","class_id","class_name","state"}:
                raise ValueError("unsupported track document")
            identity = row["track_id"]
            if type(identity) is not str or not identity.isascii() or not identity.isdecimal() or not 0 < len(identity) <= 20 or identity in ids:
                raise ValueError("invalid or duplicate tracker identity")
            ids.add(identity)
            if row["state"] != "tracked" or type(row["class_name"]) is not str or len(row["class_name"]) > 256:
                raise ValueError("invalid track class or state")
            bounded_int(row["class_id"],"class_id",0,100000)
            finite_number(row["confidence"],"confidence",0,1)
            box = row["bbox_xywh"]
            if type(box) is not list or len(box) != 4:
                raise ValueError("bbox_xywh must have four numbers")
            for value in box:
                finite_number(value,"bbox_xywh",-1e9,1e9)
            if box[2] <= 0 or box[3] <= 0:
                raise ValueError("tracked bbox must have positive dimensions")
    elif adapter_id.startswith("torchvision."):
        base = {"kind","width","height","empty","vectors","padded_width","padded_height"}
        extra = {"mean_dx","mean_dy","mean_magnitude","max_magnitude","mean_angle_radians","coordinate_space"}
        if type(document.get("empty")) is not bool or set(document) != (base if document["empty"] else base | extra) or document["kind"] != "flow":
            raise ValueError("unsupported flow prediction document")
        for name, value in (("padded_width",width),("padded_height",height)):
            expected = max(128,(value+7)//8*8)
            bounded_int(document[name],name,expected,expected)
        vectors = document["vectors"]
        if type(vectors) is not list or len(vectors) > 10000 or document["empty"] and vectors:
            raise ValueError("flow vectors exceed their budget")
        if not document["empty"]:
            if document["coordinate_space"] != "processed_pixels":
                raise ValueError("flow must use processed pixel coordinates")
            for name in ("mean_dx","mean_dy","mean_magnitude","max_magnitude","mean_angle_radians"):
                finite_number(document[name],name,-1e9,1e9)
            if min(document["mean_magnitude"],document["max_magnitude"]) < 0:
                raise ValueError("flow magnitudes cannot be negative")
        for vector in vectors:
            if type(vector) is not dict or set(vector) != {"x","y","dx","dy"}:
                raise ValueError("unsupported flow vector document")
            bounded_int(vector["x"],"x",0,width-1)
            bounded_int(vector["y"],"y",0,height-1)
            finite_number(vector["dx"],"dx",-1e9,1e9)
            finite_number(vector["dy"],"dy",-1e9,1e9)
    else:
        raise ValueError("SAM2 has no per-frame prediction command")
    return document
