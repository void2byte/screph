"""Canonical source-pixel binary mask for one instance-segmentation object."""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Iterable, Iterator, Sequence

from visual_authoring import GeometryBounds
from .image_draft import MAX_IMAGE_PIXELS

INSTANCE_MASK_FORMAT = "screph.binary-instance-mask.lsb-row-major.v1"
_MAGIC = b"SCMASK1\0"
_HEADER = struct.Struct(">8sII")
MAX_INSTANCE_MASK_PAYLOAD_BYTES = _HEADER.size + (MAX_IMAGE_PIXELS + 7) // 8


def require_mask_dimensions(width: int, height: int) -> None:
    for name, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
        if value > 0xFFFFFFFF:
            raise ValueError(f"{name} exceeds the mask format limit")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError(f"mask exceeds the {MAX_IMAGE_PIXELS} pixel limit")


@dataclass(frozen=True, slots=True)
class BinaryInstanceMask:
    """Lossless binary pixels; polygon/brush data is only authoring input."""

    width: int
    height: int
    packed_bits: bytes

    def __post_init__(self) -> None:
        require_mask_dimensions(self.width, self.height)
        if type(self.packed_bits) is not bytes:
            raise TypeError("packed_bits must be bytes")
        expected = (self.width * self.height + 7) // 8
        if len(self.packed_bits) != expected:
            raise ValueError("packed_bits length does not match mask dimensions")
        unused = expected * 8 - self.width * self.height
        if unused and self.packed_bits[-1] >> (8 - unused):
            raise ValueError("unused mask bits must be zero")
        if self.area == 0:
            raise ValueError("an instance mask cannot be empty")

    @classmethod
    def from_rows(
        cls,
        rows: Sequence[Sequence[object]],
    ) -> BinaryInstanceMask:
        if not rows:
            raise ValueError("rows must not be empty")
        width = len(rows[0])
        if width < 1 or any(len(row) != width for row in rows):
            raise ValueError("mask rows must be non-empty and rectangular")
        foreground = (
            index
            for index, value in enumerate(value for row in rows for value in row)
            if bool(value)
        )
        return cls.from_foreground_indices(
            width=width,
            height=len(rows),
            indices=foreground,
        )

    @classmethod
    def from_foreground_indices(
        cls,
        *,
        width: int,
        height: int,
        indices: Iterable[int],
    ) -> BinaryInstanceMask:
        require_mask_dimensions(width, height)
        pixel_count = width * height
        packed = bytearray((pixel_count + 7) // 8)
        for value in indices:
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("foreground indices must be integers")
            if not 0 <= value < pixel_count:
                raise ValueError("foreground index is outside the mask")
            packed[value // 8] |= 1 << (value % 8)
        return cls(width=width, height=height, packed_bits=bytes(packed))

    @classmethod
    def from_bytes(cls, payload: bytes) -> BinaryInstanceMask:
        if type(payload) is not bytes:
            raise TypeError("mask payload must be bytes")
        if len(payload) < _HEADER.size:
            raise ValueError("mask payload is truncated")
        magic, width, height = _HEADER.unpack_from(payload)
        if magic != _MAGIC:
            raise ValueError("unsupported instance-mask payload")
        return cls(
            width=width,
            height=height,
            packed_bits=payload[_HEADER.size :],
        )

    @property
    def area(self) -> int:
        return sum(value.bit_count() for value in self.packed_bits)

    @property
    def bounds(self) -> GeometryBounds:
        first_byte = next(index for index, value in enumerate(self.packed_bits) if value)
        last_byte = next(
            index for index in range(len(self.packed_bits) - 1, -1, -1)
            if self.packed_bits[index]
        )
        first_value = self.packed_bits[first_byte]
        min_y = (first_byte * 8 + (first_value & -first_value).bit_length() - 1) // self.width
        max_y = (last_byte * 8 + self.packed_bits[last_byte].bit_length() - 1) // self.width
        min_x, max_x = self.width, -1
        for offset in range(first_byte, last_byte + 1):
            value = self.packed_bits[offset]
            if not value:
                continue
            first_bit = (value & -value).bit_length() - 1
            last_bit = value.bit_length() - 1
            first_y, first_x = divmod(offset * 8 + first_bit, self.width)
            last_y, last_x = divmod(offset * 8 + last_bit, self.width)
            if first_y == last_y:
                min_x, max_x = min(min_x, first_x), max(max_x, last_x)
            else:
                # A packed byte may span rows when image width is not byte-aligned.
                while value:
                    lowest_bit = value & -value
                    x = (offset * 8 + lowest_bit.bit_length() - 1) % self.width
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    value ^= lowest_bit
            if min_x == 0 and max_x == self.width - 1:
                break
        return GeometryBounds(min_x, min_y, max_x + 1, max_y + 1)

    def contains_pixel(self, x: int, y: int) -> bool:
        if (
            isinstance(x, bool)
            or not isinstance(x, int)
            or isinstance(y, bool)
            or not isinstance(y, int)
        ):
            raise TypeError("mask coordinates must be integers")
        if not 0 <= x < self.width or not 0 <= y < self.height:
            return False
        index = y * self.width + x
        return bool(self.packed_bits[index // 8] & (1 << (index % 8)))

    def foreground_indices(self) -> tuple[int, ...]:
        return tuple(self.iter_foreground_indices())

    def iter_foreground_indices(self) -> Iterator[int]:
        """Read set pixels in order without expanding the mask into a tuple."""

        for offset, value in enumerate(self.packed_bits):
            while value:
                lowest_bit = value & -value
                yield offset * 8 + lowest_bit.bit_length() - 1
                value ^= lowest_bit

    def to_bytes(self) -> bytes:
        return _HEADER.pack(_MAGIC, self.width, self.height) + self.packed_bits


__all__ = ["INSTANCE_MASK_FORMAT", "BinaryInstanceMask"]
