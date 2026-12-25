"""Compact JSON transport for a canonical instance-mask crop."""

from __future__ import annotations

import base64
from collections.abc import Mapping
import zlib

from .instance_mask import (
    BinaryInstanceMask, INSTANCE_MASK_FORMAT, MAX_INSTANCE_MASK_PAYLOAD_BYTES,
)


MASK_TRANSPORT_ENCODING = "zlib+base64"


def _require_origin(origin_x: int, origin_y: int) -> None:
    for value in (origin_x, origin_y):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("mask origin must use integers")
        if value < 0:
            raise ValueError("mask origin must be non-negative")


def encode_instance_mask_transport(
    mask: BinaryInstanceMask,
    *,
    origin_x: int,
    origin_y: int,
) -> dict[str, object]:
    if not isinstance(mask, BinaryInstanceMask):
        raise TypeError("mask must be BinaryInstanceMask")
    _require_origin(origin_x, origin_y)
    compressed = zlib.compress(mask.to_bytes())
    return {
        "format": INSTANCE_MASK_FORMAT,
        "encoding": MASK_TRANSPORT_ENCODING,
        "origin_x": origin_x,
        "origin_y": origin_y,
        "data": base64.b64encode(compressed).decode("ascii"),
    }


def decode_instance_mask_transport(
    payload: Mapping[str, object],
) -> tuple[int, int, BinaryInstanceMask]:
    if not isinstance(payload, Mapping):
        raise TypeError("transported mask must be an object")
    if payload.get("format") != INSTANCE_MASK_FORMAT:
        raise ValueError("transported mask format is unsupported")
    if payload.get("encoding") != MASK_TRANSPORT_ENCODING:
        raise ValueError("transported mask encoding is unsupported")
    origin_x = payload["origin_x"]
    origin_y = payload["origin_y"]
    _require_origin(origin_x, origin_y)
    encoded = payload.get("data")
    if not isinstance(encoded, str):
        raise TypeError("transported mask data must be text")
    if len(encoded) > MAX_INSTANCE_MASK_PAYLOAD_BYTES * 2:
        raise ValueError("transported mask exceeds the size limit")
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(
            base64.b64decode(encoded, validate=True), MAX_INSTANCE_MASK_PAYLOAD_BYTES + 1
        )
    except zlib.error as exc:
        raise ValueError("transported mask compression is invalid") from exc
    if len(raw) > MAX_INSTANCE_MASK_PAYLOAD_BYTES or decoder.unconsumed_tail:
        raise ValueError("transported mask exceeds the size limit")
    if not decoder.eof or decoder.unused_data:
        raise ValueError("transported mask compression is incomplete or has trailing data")
    return origin_x, origin_y, BinaryInstanceMask.from_bytes(raw)


def place_instance_mask_crop(
    mask: BinaryInstanceMask,
    *,
    origin_x: int,
    origin_y: int,
    width: int,
    height: int,
) -> BinaryInstanceMask:
    """Place a transported crop back into canonical source-image coordinates."""

    if not isinstance(mask, BinaryInstanceMask):
        raise TypeError("mask must be BinaryInstanceMask")
    for name, value in (
        ("origin_x", origin_x),
        ("origin_y", origin_y),
        ("width", width),
        ("height", height),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
    if origin_x < 0 or origin_y < 0 or width < 1 or height < 1:
        raise ValueError("mask placement dimensions and origin are invalid")
    if origin_x + mask.width > width or origin_y + mask.height > height:
        raise ValueError("mask crop lies outside the source image")
    return BinaryInstanceMask.from_foreground_indices(
        width=width,
        height=height,
        indices=(
            (origin_y + crop_index // mask.width) * width
            + origin_x
            + crop_index % mask.width
            for crop_index in mask.iter_foreground_indices()
        ),
    )


__all__ = [
    "MASK_TRANSPORT_ENCODING",
    "decode_instance_mask_transport",
    "encode_instance_mask_transport",
    "place_instance_mask_crop",
]
