"""State of the CV processing saved on Canvas objects, and the labels of its actions.

The project keeps one fact: the receipt of the last saved result, with what that
result was computed from. Whether it still describes the object follows from the
object itself. A run that waits, works, failed or was not saved is known only to
the window that started it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import QCoreApplication
from screen_selector.cv.deferred_binding import (
    FORMAT_V1 as BINDING_V1,
    PROPERTY_KEY as BINDING_KEY,
    binding_recipe_hash,
    element_binding,
    validate_binding,
)

PROPERTY_KEY = "cv_compute_result"
FORMAT = "screph.cv-compute-result.v1"
_V1_LIFECYCLE_KEY = "cv_compute_lifecycle"


class CanvasCVLifecycle(StrEnum):
    ASSIGNED = "assigned"
    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    STALE = "stale"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ComputeBasis:
    """What a result is computed from. While all of it is unchanged, the result is current."""

    recipe_hash: str
    geometry_revision: int
    source_identity: str


@dataclass(frozen=True, slots=True)
class CanvasCVState:
    element_id: str
    basis: ComputeBasis
    state: CanvasCVLifecycle = CanvasCVLifecycle.ASSIGNED
    context_key: str = ""  # the selection context of a run of this window
    result_saved: bool = False
    result_applied: bool = False
    message: str = ""
    result: dict | None = None

    @property
    def action_key(self) -> str:
        if self.state is CanvasCVLifecycle.ERROR:
            return "retry"
        if self.state is CanvasCVLifecycle.READY and not self.result_saved:
            return "save"
        if self.state is CanvasCVLifecycle.READY:
            return "recompute"
        return "compute"


def action_label(state: CanvasCVState | None) -> str:
    key = state.action_key if state is not None else "compute"
    return {
        "compute": QCoreApplication.translate("CanvasCVLifecycle", "Calculate CV"),
        "recompute": QCoreApplication.translate("CanvasCVLifecycle", "Recompute CV"),
        "retry": QCoreApplication.translate("CanvasCVLifecycle", "Retry CV"),
        "save": QCoreApplication.translate("CanvasCVLifecycle", "Save CV result"),
    }[key]


def compute_basis(element, binding: dict) -> ComputeBasis:
    properties = getattr(element, "properties", None) or {}
    return ComputeBasis(
        binding_recipe_hash(binding),
        int(getattr(element, "geometry_revision", 0) or 0),
        str(
            properties.get("geometry_source_sha256")
            or properties.get("geometry_source_revision")
            or properties.get("geometry_source_ref")
            or ""
        ).strip().removeprefix("sha256:"),
    )


def result_receipt(basis: ComputeBasis, *, run_id: str, artifact_ref: str = "",
                   artifact_sha256: str = "", applied: bool = False) -> dict:
    return validate_receipt({
        "format": FORMAT,
        "run_id": str(run_id),
        "artifact_ref": str(artifact_ref),
        "artifact_sha256": str(artifact_sha256),
        "recipe_hash": basis.recipe_hash,
        "geometry_revision": basis.geometry_revision,
        "source_identity": basis.source_identity,
        "applied": bool(applied),
    })


def validate_receipt(value: object) -> dict:
    if (
        not isinstance(value, dict)
        or value.get("format") != FORMAT
        or set(value) != {"format", "run_id", "artifact_ref", "artifact_sha256", "recipe_hash",
                          "geometry_revision", "source_identity", "applied"}
        or not all(isinstance(value[key], str)
                   for key in ("run_id", "artifact_ref", "artifact_sha256", "recipe_hash", "source_identity"))
        or not value["run_id"]
        or type(value["geometry_revision"]) is not int
        or type(value["applied"]) is not bool
    ):
        raise ValueError("Invalid receipt of a saved CV result")
    return dict(value)


def saved_state(element, binding: dict | None = None) -> CanvasCVState | None:
    """What the project alone says about the processing of ``element``."""
    if binding is None:
        binding = element_binding(element)
    if binding is None:
        return None
    basis = compute_basis(element, binding)
    raw = element.properties.get(PROPERTY_KEY)
    if raw is None:
        return CanvasCVState(str(element.id), basis)
    receipt = validate_receipt(raw)
    changed = next((reason for reason, same in (
        ("recipe_changed", receipt["recipe_hash"] == basis.recipe_hash),
        ("geometry_changed", receipt["geometry_revision"] == basis.geometry_revision),
        ("source_identity_changed", receipt["source_identity"] == basis.source_identity),
    ) if not same), "")
    return CanvasCVState(
        str(element.id), basis,
        CanvasCVLifecycle.STALE if changed else CanvasCVLifecycle.READY,
        result_saved=True, result_applied=receipt["applied"], message=changed,
        result={key: receipt[key] for key in ("run_id", "artifact_ref", "artifact_sha256")},
    )


def read_saved_processing(properties: dict) -> dict:
    """Properties of a loaded element with its CV processing in the current format.

    Earlier versions repeated the image in the binding and stored the state of
    the calculation. A saved result stays current when it was current then.
    """
    binding, lifecycle = properties.get(BINDING_KEY), properties.get(_V1_LIFECYCLE_KEY)
    v1 = isinstance(binding, dict) and binding.get("format") == BINDING_V1
    if not v1 and lifecycle is None:
        return properties
    properties = {key: value for key, value in properties.items() if key != _V1_LIFECYCLE_KEY}
    if binding is None:
        return properties
    properties[BINDING_KEY] = validate_binding(binding)
    try:
        intent, result = lifecycle["intent"], lifecycle["result"]
        recipe_hash = intent["binding_recipe_hash"]
        if (v1 and lifecycle["state"] == "ready" and recipe_hash == binding_recipe_hash(binding)
                and not binding["presentation_id"] and not binding["presentation_recipe_hash"]):
            recipe_hash = binding_recipe_hash(properties[BINDING_KEY])
        # Any other hash names a recipe the object no longer has, so the result reads as outdated.
        properties[PROPERTY_KEY] = result_receipt(
            ComputeBasis(recipe_hash, int(intent["selection_context"]["geometry_revision"]),
                         str(intent["source_identity"]).removeprefix("sha256:")),
            run_id=result["run_id"], artifact_ref=result["artifact_ref"],
            artifact_sha256=result["artifact_sha256"], applied=lifecycle["result_applied"])
    except (KeyError, TypeError, ValueError):
        pass  # no saved result: nothing is known beyond the recipe itself
    return properties


class CanvasCVStateStore:
    """The runs of this window, one per object."""

    def __init__(self) -> None:
        self._items: dict[str, CanvasCVState] = {}

    def get(self, element_id: str) -> CanvasCVState | None:
        return self._items.get(str(element_id))

    def put(self, state: CanvasCVState) -> CanvasCVState:
        self._items[state.element_id] = state
        return state

    def discard(self, element_id: str) -> None:
        self._items.pop(str(element_id), None)

    def element_for_context(self, context_key: str) -> str | None:
        return next((key for key, item in self._items.items()
                     if item.context_key == str(context_key)), None)
