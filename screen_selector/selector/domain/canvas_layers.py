"""Fixed selector canvas render-layer contracts."""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class CanvasLayerState:
    layer_id: str
    visible: bool = True
    opacity: float = 1.0
    locked: bool = False

    def normalized(self) -> "CanvasLayerState":
        layer_id = str(self.layer_id or "").strip()
        if not layer_id:
            raise ValueError("Canvas layer id cannot be empty.")
        return replace(
            self,
            layer_id=layer_id,
            opacity=max(0.0, min(1.0, float(self.opacity))),
            locked=bool(self.locked),
        )


CANVAS_LAYER_ORDER = (
    "base",
    "cv",
    "annotations",
    "features",
    "agent",
    "measurements",
)


@dataclass(frozen=True)
class CanvasLayerStack:
    """Canonical canvas layer stack ordered from bottom to top."""

    layers: tuple[CanvasLayerState, ...]

    def normalized(self) -> "CanvasLayerStack":
        normalized = tuple(layer.normalized() for layer in self.layers)
        ids = tuple(layer.layer_id for layer in normalized)
        if len(ids) != len(set(ids)):
            raise ValueError("Canvas layer stack contains duplicate layer ids.")
        expected = set(CANVAS_LAYER_ORDER)
        actual = set(ids)
        if actual != expected:
            missing = sorted(expected - actual)
            unknown = sorted(actual - expected)
            raise ValueError(
                "Canvas layer stack must contain every known layer exactly once; "
                f"missing={missing}, unknown={unknown}."
            )
        return CanvasLayerStack(normalized)

    @property
    def layer_ids(self) -> tuple[str, ...]:
        return tuple(layer.layer_id for layer in self.layers)

    def state(self, layer_id: str) -> CanvasLayerState:
        normalized_id = str(layer_id or "").strip()
        for layer in self.layers:
            if layer.layer_id == normalized_id:
                return layer
        raise ValueError(f"Unknown selector canvas layer: {layer_id!r}")

    def replace_state(self, state: CanvasLayerState) -> "CanvasLayerStack":
        normalized = state.normalized()
        if normalized.layer_id not in self.layer_ids:
            raise ValueError(
                f"Unknown selector canvas layer: {normalized.layer_id!r}"
            )
        return CanvasLayerStack(
            tuple(
                normalized if layer.layer_id == normalized.layer_id else layer
                for layer in self.layers
            )
        ).normalized()

    def reordered(self, layer_ids: tuple[str, ...]) -> "CanvasLayerStack":
        requested = tuple(str(item or "").strip() for item in layer_ids)
        expected = set(self.layer_ids)
        actual = set(requested)
        if len(requested) != len(actual) or actual != expected:
            missing = sorted(expected - actual)
            unknown = sorted(actual - expected)
            raise ValueError(
                "Invalid canvas layer order; "
                f"missing={missing}, unknown={unknown}, order={requested}."
            )
        states = {layer.layer_id: layer for layer in self.layers}
        return CanvasLayerStack(
            tuple(states[layer_id] for layer_id in requested)
        ).normalized()

    def to_project_payload(self) -> dict[str, object]:
        return {
            "layers": [
                {
                    "id": layer.layer_id,
                    "visible": bool(layer.visible),
                    "opacity": float(layer.opacity),
                }
                for layer in self.layers
            ]
        }

    @classmethod
    def from_project_payload(cls, payload: object) -> "CanvasLayerStack":
        if not isinstance(payload, dict) or set(payload) != {"layers"}:
            raise ValueError("canvas_layer_state must contain only layers.")
        raw_layers = payload["layers"]
        if not isinstance(raw_layers, list):
            raise ValueError("canvas_layer_state.layers must be an array.")
        layers = []
        for index, raw in enumerate(raw_layers):
            if not isinstance(raw, dict) or set(raw) != {
                "id",
                "visible",
                "opacity",
            }:
                raise ValueError(
                    "canvas_layer_state.layers entries must contain exactly "
                    "id, visible, and opacity."
                )
            if not isinstance(raw["id"], str) or not raw["id"].strip():
                raise ValueError(f"Canvas layer id at index {index} is invalid.")
            if not isinstance(raw["visible"], bool):
                raise ValueError(
                    f"Canvas layer visible at index {index} must be boolean."
                )
            if isinstance(raw["opacity"], bool) or not isinstance(
                raw["opacity"], (int, float)
            ):
                raise ValueError(
                    f"Canvas layer opacity at index {index} must be numeric."
                )
            opacity = float(raw["opacity"])
            if not 0.0 <= opacity <= 1.0:
                raise ValueError(
                    f"Canvas layer opacity at index {index} is out of range."
                )
            layers.append(
                CanvasLayerState(
                    layer_id=raw["id"],
                    visible=raw["visible"],
                    opacity=opacity,
                    locked=False,
                )
            )
        return cls(tuple(layers)).normalized()


def default_canvas_layers() -> dict[str, CanvasLayerState]:
    return {
        layer_id: CanvasLayerState(layer_id)
        for layer_id in CANVAS_LAYER_ORDER
    }


def default_canvas_layer_stack() -> CanvasLayerStack:
    return CanvasLayerStack(tuple(default_canvas_layers().values())).normalized()
