"""Owned ROS images and an explicit, bounded file-exchange format."""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import numpy as np

from .image_codec import decode_image, encode_image

MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 24 * 1024 * 1024
FRAME_SCHEMA = "screph.ros.frame.v1"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _header(value):
    if not isinstance(value, dict) or set(value) != {"sec", "nanosec", "frame_id"}:
        raise ValueError("Invalid ROS image header")
    return SimpleNamespace(stamp=SimpleNamespace(sec=value["sec"], nanosec=value["nanosec"]),
                           frame_id=value["frame_id"])


@dataclass(frozen=True)
class RosFrame:
    image: np.ndarray
    header: dict
    metadata: dict

    def __post_init__(self):
        # Validate through the same source-delivered Image adapter. Keep owned
        # bytes/metadata; frozen dataclass alone would still alias mutable arrays.
        encoding = "mono8" if isinstance(self.image, np.ndarray) and self.image.ndim == 2 else "bgr8"
        message = encode_image(self.image, encoding=encoding, header=_header(self.header),
                               image_type=SimpleNamespace, max_bytes=MAX_IMAGE_BYTES)
        if not isinstance(self.metadata, dict) or len(_json(self.metadata)) > 16 * 1024:
            raise ValueError("Frame metadata exceeds its contract")
        owned = decode_image(message, output_encoding=encoding, max_bytes=MAX_IMAGE_BYTES)
        owned.flags.writeable = False
        object.__setattr__(self, "image", owned)
        object.__setattr__(self, "header", deepcopy(self.header))
        object.__setattr__(self, "metadata", deepcopy(self.metadata))


def frame_from_wire(image, *, metadata=None):
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("Frame metadata must be an object")
    required = {"height", "width", "encoding", "is_bigendian", "step", "data_base64", "header"}
    if not isinstance(image, dict) or set(image) != required:
        raise ValueError("Invalid ROS image fields")
    encoded = image["data_base64"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError("ROS image data exceeds its limit")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid ROS image base64") from exc
    message = SimpleNamespace(**{k: v for k, v in image.items() if k not in {"data_base64", "header"}},
                              data=data, header=_header(image["header"]))
    target = "mono8" if image["encoding"] == "mono8" else "bgr8"
    pixels = decode_image(message, output_encoding=target, max_bytes=MAX_IMAGE_BYTES)
    context = {"source_encoding": image["encoding"], **(metadata or {}), "pixel_encoding": target}
    return RosFrame(pixels, image["header"], context)


def wire_from_frame(frame: RosFrame):
    encoding = "mono8" if frame.image.ndim == 2 else "bgr8"
    message = encode_image(frame.image, encoding=encoding, header=_header(frame.header),
                           image_type=SimpleNamespace, max_bytes=MAX_IMAGE_BYTES)
    return {"height": message.height, "width": message.width, "encoding": message.encoding,
            "is_bigendian": message.is_bigendian, "step": message.step,
            "data_base64": base64.b64encode(message.data).decode("ascii"),
            "header": deepcopy(frame.header)}


def save_frame(frame: RosFrame, directory: str | Path) -> Path:
    root = Path(directory).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Select a frame output directory")
    body = {"schema": FRAME_SCHEMA, "image": wire_from_frame(frame), "metadata": deepcopy(frame.metadata)}
    document = {**body, "sha256": hashlib.sha256(_json(body)).hexdigest()}
    data = _json(document) + b"\n"
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Frame file exceeds its byte limit")
    path = root / f"ros-frame-{uuid4().hex}.json"
    created = False
    try:
        with path.open("xb") as stream:
            created = True
            stream.write(data)
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise
    return path


def load_frame(path: str | Path) -> RosFrame:
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Frame file exceeds its byte limit")
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid frame document") from exc
    if not isinstance(value, dict) or set(value) != {"schema", "image", "metadata", "sha256"}:
        raise ValueError("Invalid frame document fields")
    if not isinstance(value["metadata"], dict):
        raise ValueError("Frame metadata must be an object")
    body = {key: value[key] for key in ("schema", "image", "metadata")}
    if value["schema"] != FRAME_SCHEMA or hashlib.sha256(_json(body)).hexdigest() != value["sha256"]:
        raise ValueError("Frame schema or integrity mismatch")
    return frame_from_wire(value["image"], metadata=value["metadata"])
