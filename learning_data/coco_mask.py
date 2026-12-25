"""Lossless COCO RLE interchange for canonical instance masks.

The compressed-count codec is a Python adaptation of the reference COCO
``rleToString``/``rleFrString`` algorithm.  The reference implementation is
BSD-2-Clause licensed:
https://github.com/cocodataset/cocoapi/blob/master/common/maskApi.c
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .instance_mask import BinaryInstanceMask, require_mask_dimensions


class CocoMaskError(ValueError):
    pass


def binary_mask_to_coco_counts(mask: BinaryInstanceMask) -> tuple[int, ...]:
    """Return COCO runs in Fortran order, starting with background."""

    if not isinstance(mask, BinaryInstanceMask):
        raise TypeError("mask must be BinaryInstanceMask")
    counts: list[int] = []
    current = False
    run = 0
    for x in range(mask.width):
        for y in range(mask.height):
            value = mask.contains_pixel(x, y)
            if value == current:
                run += 1
            else:
                counts.append(run)
                current = value
                run = 1
    counts.append(run)
    return tuple(counts)


def compress_coco_counts(counts: Sequence[int]) -> str:
    """Encode run lengths using the official COCO ASCII representation."""

    values = _validate_counts(counts)
    encoded: list[str] = []
    for index, count in enumerate(values):
        value = count
        if index > 2:
            value -= values[index - 2]
        more = True
        while more:
            character = value & 0x1F
            value >>= 5
            more = value != (-1 if character & 0x10 else 0)
            if more:
                character |= 0x20
            encoded.append(chr(character + 48))
    return "".join(encoded)


def decompress_coco_counts(value: str | bytes) -> tuple[int, ...]:
    """Decode official compressed COCO counts into absolute run lengths."""

    if isinstance(value, bytes):
        try:
            value = value.decode("ascii")
        except UnicodeDecodeError as exc:
            raise CocoMaskError("compressed COCO counts must be ASCII") from exc
    if not isinstance(value, str):
        raise TypeError("compressed COCO counts must be str or bytes")
    if not value:
        raise CocoMaskError("compressed COCO counts must not be empty")

    counts: list[int] = []
    position = 0
    while position < len(value):
        decoded = 0
        shift = 0
        more = True
        while more:
            if position >= len(value):
                raise CocoMaskError("compressed COCO count is truncated")
            character = ord(value[position]) - 48
            position += 1
            if not 0 <= character <= 0x3F:
                raise CocoMaskError("compressed COCO counts contain invalid ASCII")
            decoded |= (character & 0x1F) << shift
            more = bool(character & 0x20)
            shift += 5
            if not more and character & 0x10:
                decoded |= -1 << shift
        if len(counts) > 2:
            decoded += counts[-2]
        if decoded < 0:
            raise CocoMaskError("compressed COCO counts decode to a negative run")
        counts.append(decoded)
    return tuple(counts)


def binary_mask_to_coco_rle(
    mask: BinaryInstanceMask,
    *,
    compressed: bool = True,
) -> dict[str, object]:
    counts = binary_mask_to_coco_counts(mask)
    return {
        "size": [mask.height, mask.width],
        "counts": compress_coco_counts(counts) if compressed else list(counts),
    }


def binary_mask_from_coco_rle(payload: Mapping[str, object]) -> BinaryInstanceMask:
    if not isinstance(payload, Mapping):
        raise TypeError("COCO RLE must be an object")
    size = payload.get("size")
    if (
        not isinstance(size, Sequence)
        or isinstance(size, (str, bytes))
        or len(size) != 2
    ):
        raise CocoMaskError("COCO RLE size must be [height, width]")
    height, width = size
    try:
        require_mask_dimensions(width, height)
    except ValueError as exc:
        raise CocoMaskError(f"COCO RLE {exc}") from exc

    raw_counts = payload.get("counts")
    if isinstance(raw_counts, (str, bytes)):
        counts = decompress_coco_counts(raw_counts)
    elif isinstance(raw_counts, Sequence):
        counts = _validate_counts(raw_counts)
    else:
        raise CocoMaskError("COCO RLE counts must be an array or compressed string")
    pixel_count = width * height
    if sum(counts) != pixel_count:
        raise CocoMaskError("COCO RLE runs do not cover the declared mask size")

    def foreground_indices():
        offset = 0
        for run_index, count in enumerate(counts):
            if run_index % 2:
                for flat_index in range(offset, offset + count):
                    x, y = divmod(flat_index, height)
                    yield y * width + x
            offset += count
    try:
        return BinaryInstanceMask.from_foreground_indices(
            width=width,
            height=height,
            indices=foreground_indices(),
        )
    except (TypeError, ValueError) as exc:
        raise CocoMaskError(f"invalid COCO instance mask: {exc}") from exc


def _validate_counts(counts: Sequence[int]) -> tuple[int, ...]:
    if isinstance(counts, (str, bytes)) or not isinstance(counts, Sequence):
        raise TypeError("COCO counts must be a sequence of integers")
    values = tuple(counts)
    if not values:
        raise CocoMaskError("COCO counts must not be empty")
    if any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in values):
        raise CocoMaskError("COCO counts must be non-negative integers")
    return values


__all__ = [
    "CocoMaskError",
    "binary_mask_from_coco_rle",
    "binary_mask_to_coco_counts",
    "binary_mask_to_coco_rle",
    "compress_coco_counts",
    "decompress_coco_counts",
]
