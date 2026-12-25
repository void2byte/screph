from __future__ import annotations

import struct
import base64
import random
import zlib

import pytest

from learning_data import (
    BinaryInstanceMask,
    INSTANCE_MASK_FORMAT,
    decode_instance_mask_transport,
    encode_instance_mask_transport,
    place_instance_mask_crop,
)


def test_instance_mask_round_trips_non_byte_aligned_pixels() -> None:
    mask = BinaryInstanceMask.from_rows(
        (
            (True, False, True),
            (False, True, False),
            (False, False, True),
        )
    )

    restored = BinaryInstanceMask.from_bytes(mask.to_bytes())

    assert INSTANCE_MASK_FORMAT == "screph.binary-instance-mask.lsb-row-major.v1"
    assert restored == mask
    assert restored.foreground_indices() == (0, 2, 4, 8)
    assert restored.area == 4
    assert restored.bounds.as_tuple() == (0.0, 0.0, 3.0, 3.0)
    assert restored.contains_pixel(2, 2)
    assert not restored.contains_pixel(1, 2)
    assert not restored.contains_pixel(-1, 0)
    assert not restored.contains_pixel(3, 0)


def test_instance_mask_bounds_use_source_pixel_edges() -> None:
    mask = BinaryInstanceMask.from_foreground_indices(
        width=8,
        height=6,
        indices=(10, 11, 18, 19),
    )

    assert mask.bounds.as_tuple() == (2.0, 1.0, 4.0, 3.0)


def test_mask_bounds_and_iteration_preserve_pixels_across_packed_row_boundaries():
    rng = random.Random(4921)
    for width in range(1, 24):
        for height in range(1, 11):
            indices = rng.sample(range(width * height), rng.randint(1, width * height))
            mask = BinaryInstanceMask.from_foreground_indices(
                width=width, height=height, indices=indices + indices[:2]
            )
            assert tuple(mask.iter_foreground_indices()) == tuple(sorted(indices))
            assert mask.bounds.as_tuple() == (
                min(index % width for index in indices),
                min(index // width for index in indices),
                max(index % width for index in indices) + 1,
                max(index // width for index in indices) + 1,
            )


def test_mask_size_limit_is_checked_before_foreground_allocation():
    with pytest.raises(ValueError, match="pixel limit"):
        BinaryInstanceMask.from_foreground_indices(width=10001, height=10000, indices=[0])


@pytest.mark.parametrize("origin", [True, 1.5, "2"])
def test_mask_transport_rejects_non_integer_origins(origin):
    mask = BinaryInstanceMask.from_rows(((True,),))
    with pytest.raises(TypeError, match="integers"):
        encode_instance_mask_transport(mask, origin_x=origin, origin_y=0)
    payload = encode_instance_mask_transport(mask, origin_x=0, origin_y=0)
    payload["origin_y"] = origin
    with pytest.raises(TypeError, match="integers"):
        decode_instance_mask_transport(payload)


@pytest.mark.parametrize("corruption", ["truncated", "trailing", "oversize"])
def test_mask_transport_rejects_invalid_compressed_streams(monkeypatch, corruption):
    from learning_data import mask_transport

    mask = BinaryInstanceMask.from_rows(((True,),))
    payload = encode_instance_mask_transport(mask, origin_x=0, origin_y=0)
    compressed = base64.b64decode(payload["data"])
    if corruption == "truncated":
        compressed = compressed[:-1]
    elif corruption == "trailing":
        compressed += zlib.compress(b"unexpected second stream")
    else:
        monkeypatch.setattr(mask_transport, "MAX_INSTANCE_MASK_PAYLOAD_BYTES", 1024)
        compressed = zlib.compress(b"a" * 10000)
    payload["data"] = base64.b64encode(compressed).decode("ascii")
    with pytest.raises(ValueError, match="compression|size limit"):
        decode_instance_mask_transport(payload)


def test_instance_mask_rejects_empty_and_invalid_pixels() -> None:
    with pytest.raises(ValueError, match="cannot be empty"):
        BinaryInstanceMask.from_rows(((False,),))
    with pytest.raises(ValueError, match="outside the mask"):
        BinaryInstanceMask.from_foreground_indices(
            width=2,
            height=2,
            indices=(4,),
        )
    with pytest.raises(TypeError, match="must be integers"):
        BinaryInstanceMask.from_foreground_indices(
            width=2,
            height=2,
            indices=(True,),
        )


def test_instance_mask_payload_rejects_corruption() -> None:
    valid = BinaryInstanceMask.from_rows(((True, False, False),)).to_bytes()

    with pytest.raises(ValueError, match="truncated"):
        BinaryInstanceMask.from_bytes(valid[:10])
    with pytest.raises(ValueError, match="unsupported"):
        BinaryInstanceMask.from_bytes(b"BADMASK!" + valid[8:])
    with pytest.raises(ValueError, match="unused mask bits"):
        BinaryInstanceMask.from_bytes(valid[:-1] + bytes((valid[-1] | 0b10000000,)))
    with pytest.raises(ValueError, match="length does not match"):
        BinaryInstanceMask.from_bytes(valid + b"\0")


def test_instance_mask_payload_carries_dimensions() -> None:
    first = BinaryInstanceMask.from_foreground_indices(
        width=2,
        height=3,
        indices=(0,),
    )
    second = BinaryInstanceMask.from_foreground_indices(
        width=3,
        height=2,
        indices=(0,),
    )

    assert first.packed_bits == second.packed_bits
    assert first.to_bytes() != second.to_bytes()
    assert struct.unpack(">8sII", first.to_bytes()[:16])[1:] == (2, 3)


def test_instance_mask_rows_must_be_rectangular() -> None:
    with pytest.raises(ValueError, match="rectangular"):
        BinaryInstanceMask.from_rows(((True, False), (True,)))


def test_instance_mask_transport_round_trips_a_positioned_crop() -> None:
    mask = BinaryInstanceMask.from_rows(
        (
            (True, True, False),
            (False, True, True),
        )
    )

    payload = encode_instance_mask_transport(mask, origin_x=17, origin_y=9)
    origin_x, origin_y, restored = decode_instance_mask_transport(payload)

    assert payload["format"] == INSTANCE_MASK_FORMAT
    assert payload["encoding"] == "zlib+base64"
    assert (origin_x, origin_y) == (17, 9)
    assert restored == mask


def test_positioned_mask_crop_restores_full_source_coordinates() -> None:
    crop = BinaryInstanceMask.from_rows(
        (
            (True, False, True),
            (False, True, True),
        )
    )

    restored = place_instance_mask_crop(
        crop,
        origin_x=4,
        origin_y=3,
        width=10,
        height=8,
    )

    assert restored.foreground_indices() == (34, 36, 45, 46)
    assert restored.bounds.as_tuple() == (4.0, 3.0, 7.0, 5.0)
    with pytest.raises(ValueError, match="outside"):
        place_instance_mask_crop(
            crop,
            origin_x=8,
            origin_y=7,
            width=10,
            height=8,
        )
