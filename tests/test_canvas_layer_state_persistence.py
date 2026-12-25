from __future__ import annotations

import pytest

from screen_selector.selector.domain.canvas_layers import (
    CanvasLayerStack,
    default_canvas_layer_stack,
)


def _payload() -> dict[str, object]:
    return {
        "layers": [
            {"id": "base", "visible": True, "opacity": 1.0},
            {"id": "annotations", "visible": False, "opacity": 0.75},
            {"id": "features", "visible": True, "opacity": 0.5},
            {"id": "cv", "visible": True, "opacity": 0.25},
            {"id": "agent", "visible": True, "opacity": 1.0},
            {"id": "measurements", "visible": True, "opacity": 0.9},
        ]
    }


def test_canvas_layer_project_state_roundtrip_preserves_order_and_presentation():
    state = CanvasLayerStack.from_project_payload(_payload())

    assert state.layer_ids == (
        "base",
        "annotations",
        "features",
        "cv",
        "agent",
        "measurements",
    )
    assert state.state("annotations").visible is False
    assert state.state("features").opacity == 0.5
    assert state.state("features").locked is False
    assert state.to_project_payload() == _payload()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"layers": "invalid"},
        {"layers": _payload()["layers"][:-1]},
        {
            "layers": [
                *list(_payload()["layers"][:-1]),
                {"id": "cv", "visible": True, "opacity": 1.0},
            ]
        },
        {
            "layers": [
                *list(_payload()["layers"][:-1]),
                {"id": "unknown", "visible": True, "opacity": 1.0},
            ]
        },
        {
            "layers": [
                {**entry, "opacity": 1.5} if entry["id"] == "base" else entry
                for entry in _payload()["layers"]
            ]
        },
        {
            "layers": [
                {**entry, "locked": False} if entry["id"] == "base" else entry
                for entry in _payload()["layers"]
            ]
        },
    ],
)
def test_canvas_layer_project_state_rejects_malformed_payload(payload):
    with pytest.raises(ValueError):
        CanvasLayerStack.from_project_payload(payload)


def test_default_canvas_layer_project_state_has_no_runtime_locks():
    payload = default_canvas_layer_stack().to_project_payload()

    assert all("locked" not in entry for entry in payload["layers"])
