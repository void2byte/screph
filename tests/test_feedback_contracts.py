import copy
from dataclasses import FrozenInstanceError

import pytest

from ui_common.context_picker.contracts import (
    ContextEnvelope, Observation, Rect, TargetRef,
)


def observation(identifier="one", surface="canvas", target=None):
    return Observation(
        id=identifier,
        target=target or TargetRef("domain", "selector.element", "element-7", "rev-2", "project-1"),
        surface_id=surface,
        captured_at="2026-09-26T09:00:00Z",
        label="Button",
        rect=Rect(10, 20, 30, 40),
        properties_json='{"name":"Button"}',
    )


def test_round_trip_keeps_two_observations_of_one_subject():
    target = TargetRef("domain", "selector.element", "element-7")
    envelope = ContextEnvelope((observation("a", "canvas", target),
                                observation("b", "tree", target)))
    serialized = envelope.to_dict()
    restored = ContextEnvelope.from_dict(serialized)
    assert restored == envelope
    assert restored.observations[0].target == restored.observations[1].target
    serialized["observations"][0]["target"]["key"] = "changed"
    assert envelope.observations[0].target.key == "element-7"
    with pytest.raises(FrozenInstanceError):
        envelope.observations[0].label = "changed"


@pytest.mark.parametrize("change", [
    lambda payload: payload.update(schema="feedback-context.v2"),
    lambda payload: payload.update(extra=True),
    lambda payload: payload["observations"][0].update(extra=True),
    lambda payload: payload["observations"][0]["target"].update(kind="unknown"),
    lambda payload: payload["observations"][0]["rect"].update(width=-1),
    lambda payload: payload["observations"][0].update(properties_json="[]"),
])
def test_malformed_payload_rejected(change):
    payload = copy.deepcopy(ContextEnvelope((observation(),)).to_dict())
    change(payload)
    with pytest.raises(ValueError):
        ContextEnvelope.from_dict(payload)


def test_duplicate_ids_and_count_limit_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        ContextEnvelope((observation("same"), observation("same", "tree")))
    with pytest.raises(ValueError, match="Too many"):
        ContextEnvelope(tuple(observation(str(index)) for index in range(17)))


def test_transient_scope_is_explicit_owner_and_key():
    target = TargetRef("ui", "session:abc123", "widget:42")
    assert TargetRef.from_dict(target.to_dict()) == target
    with pytest.raises(ValueError):
        TargetRef("ui", "", "widget:42")


@pytest.mark.parametrize("coordinate", [10**400, -(10**400), 2**31, float("inf"), float("nan"), True])
def test_invalid_geometry_is_always_a_validation_error(coordinate):
    with pytest.raises(ValueError, match="rectangle"):
        Rect(coordinate, 0, 10, 10)


def test_negative_screen_coordinates_remain_valid():
    assert Rect(-3840, -1080, 1920, 1080).x == -3840
