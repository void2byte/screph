"""Input and exported provenance metadata must not share caller-owned containers."""

from __future__ import annotations

from copy import deepcopy
import json

import numpy as np
import pytest

from screen_selector.cv.industrial.domain.inputs import (
    IndustrialFrameInput,
    IndustrialInputBundle,
)


def _metadata() -> dict:
    return {
        "capture": {"exposure_us": 100, "labels": [{"name": "sample-A"}]},
        "notes": ("raw", {"history": ["original"]}),
    }


def _frame(metadata: dict | None = None) -> IndustrialFrameInput:
    return IndustrialFrameInput("frame", np.zeros((4, 4), dtype=np.uint8), metadata)


def test_frame_input_detaches_nested_metadata_and_pixels_from_caller() -> None:
    metadata = _metadata()
    expected = deepcopy(metadata)
    image = np.arange(16, dtype=np.uint8).reshape(4, 4)
    expected_image = image.copy()
    frame = IndustrialFrameInput("frame", image, metadata)
    snapshot = frame.provenance()
    before = json.dumps(snapshot, sort_keys=True, allow_nan=False)

    metadata["capture"]["labels"][0]["name"] = "changed"
    metadata["notes"][1]["history"].append("later")
    image[:] = 255

    assert frame.metadata == expected
    assert json.dumps(snapshot, sort_keys=True, allow_nan=False) == before
    assert frame.provenance() == snapshot
    np.testing.assert_array_equal(frame.image, expected_image)
    assert not frame.image.flags.writeable
    assert not np.shares_memory(frame.image, image)


@pytest.mark.parametrize("factory", ["direct", "from_frames"])
def test_bundle_metadata_is_detached_in_both_directions(factory: str) -> None:
    metadata = _metadata()
    expected = deepcopy(metadata)
    if factory == "direct":
        bundle = IndustrialInputBundle((_frame(),), metadata)
    else:
        bundle = IndustrialInputBundle.from_frames(
            {"frame": np.zeros((4, 4), dtype=np.uint8)}, metadata=metadata,
        )

    metadata["capture"]["labels"][0]["name"] = "caller-edit"
    metadata["notes"][1]["history"].append("caller-edit")
    assert bundle.metadata == expected
    caller_after_edit = deepcopy(metadata)

    bundle.metadata["capture"]["labels"][0]["name"] = "bundle-edit"
    bundle.metadata["notes"][1]["history"].append("bundle-edit")
    assert metadata == caller_after_edit
    assert bundle.get("frame") is bundle.frames[0]


def test_provenance_edit_does_not_change_input_or_another_export() -> None:
    frame = _frame(_metadata())
    first = frame.provenance()
    second = frame.provenance()
    expected = deepcopy(second)

    first["metadata"]["capture"]["labels"][0]["name"] = "consumer-edit"
    first["metadata"]["notes"][1]["history"].append("consumer-edit")
    first["shape"][0] = 999

    assert second == expected
    assert frame.provenance() == expected
    assert frame.metadata == expected["metadata"]


def test_previously_exported_provenance_survives_input_metadata_edits() -> None:
    frame = _frame(_metadata())
    snapshot = frame.provenance()
    before = json.dumps(snapshot, sort_keys=True, allow_nan=False)
    content_hash = frame.content_hash

    # The public metadata dict remains mutable; an already issued snapshot must not.
    frame.metadata["capture"]["exposure_us"] = 200
    frame.metadata["notes"][1]["history"].append("input-edit")

    assert json.dumps(snapshot, sort_keys=True, allow_nan=False) == before
    assert snapshot["metadata"]["capture"]["exposure_us"] == 100
    assert frame.provenance()["metadata"]["capture"]["exposure_us"] == 200
    assert frame.content_hash == content_hash


def test_inputs_sharing_original_metadata_get_independent_snapshots() -> None:
    metadata = _metadata()
    first = IndustrialFrameInput("current", np.zeros((4, 4), np.uint8), metadata)
    second = IndustrialFrameInput("reference", np.zeros((4, 4), np.uint8), metadata)
    expected = deepcopy(metadata)

    first.metadata["capture"]["labels"][0]["name"] = "current-only"
    first.metadata["notes"][1]["history"].append("current-only")

    assert metadata == expected
    assert second.metadata == expected
    assert second.provenance()["source_ref"] == "reference"


def test_metadata_copy_preserves_existing_container_types_and_json_values() -> None:
    metadata = _metadata()
    metadata["optional"] = None
    metadata["enabled"] = True
    frame = _frame(metadata)
    bundle = IndustrialInputBundle((frame,), metadata)

    for copied in (frame.metadata, bundle.metadata, frame.provenance()["metadata"]):
        assert copied == metadata
        assert isinstance(copied["notes"], tuple)
        assert isinstance(copied["notes"][1]["history"], list)
        assert json.dumps(copied, allow_nan=False) == json.dumps(metadata, allow_nan=False)
    assert _frame().metadata == {}
    assert IndustrialInputBundle((frame,)).metadata == {}


@pytest.mark.parametrize("factory", ["frame", "bundle"])
@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), {1, 2}, object()])
def test_invalid_metadata_is_still_rejected(factory: str, invalid: object) -> None:
    metadata = {"nested": {"invalid": invalid}}
    with pytest.raises(ValueError, match="JSON-serializable"):
        if factory == "frame":
            _frame(metadata)
        else:
            IndustrialInputBundle((_frame(),), metadata)


@pytest.mark.parametrize("factory", ["frame", "bundle"])
def test_cyclic_metadata_is_still_rejected(factory: str) -> None:
    metadata: dict = {}
    metadata["cycle"] = metadata
    with pytest.raises(ValueError, match="JSON-serializable"):
        if factory == "frame":
            _frame(metadata)
        else:
            IndustrialInputBundle((_frame(),), metadata)
