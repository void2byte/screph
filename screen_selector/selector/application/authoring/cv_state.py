"""Projection of authored Canvas CV computation lifecycle and action labels.

The projection deliberately keeps result availability separate from persistence
and candidate application.  Canonical markup/result ownership stays with their
existing services; this is only the small state needed to label Canvas actions.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
import json

from PySide6.QtCore import QCoreApplication
from screen_selector.cv.deferred_binding import binding_recipe_hash

PROPERTY_KEY = "cv_compute_lifecycle"
FORMAT = "screph.cv-compute-lifecycle.v1"


class CanvasCVLifecycle(StrEnum):
    ASSIGNED = "assigned"
    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    STALE = "stale"
    ERROR = "error"


_DURABLE_STATES = {
    CanvasCVLifecycle.ASSIGNED,
    CanvasCVLifecycle.PENDING,
    CanvasCVLifecycle.READY,
    CanvasCVLifecycle.STALE,
    CanvasCVLifecycle.ERROR,
}


@dataclass(frozen=True, slots=True)
class CanvasCVState:
    element_id: str
    context_key: str
    state: CanvasCVLifecycle = CanvasCVLifecycle.ASSIGNED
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

    def to_dict(self) -> dict:
        return {
            "element_id": self.element_id,
            "context_key": self.context_key,
            "state": self.state.value,
            "result_saved": self.result_saved,
            "result_applied": self.result_applied,
            "message": self.message,
            "result": dict(self.result) if self.result else None,
        }


def action_label(state: CanvasCVState | None) -> str:
    key = state.action_key if state is not None else "compute"
    return {
        "compute": QCoreApplication.translate("CanvasCVLifecycle", "Calculate CV"),
        "recompute": QCoreApplication.translate("CanvasCVLifecycle", "Recompute CV"),
        "retry": QCoreApplication.translate("CanvasCVLifecycle", "Retry CV"),
        "save": QCoreApplication.translate("CanvasCVLifecycle", "Save CV result"),
    }[key]


class CanvasCVStateStore:
    """In-memory projection with exact source/geometry context guards."""

    def __init__(self) -> None:
        self._items: dict[str, CanvasCVState] = {}

    def assigned(self, element_id: str, context_key: str) -> CanvasCVState:
        item = CanvasCVState(str(element_id), str(context_key))
        self._items[item.element_id] = item
        return item

    def get(self, element_id: str, *, context_key: str = "") -> CanvasCVState | None:
        item = self._items.get(str(element_id))
        if item is None:
            return None
        if context_key and item.context_key and item.context_key != context_key:
            return replace(
                item,
                state=CanvasCVLifecycle.STALE,
                message="Source or geometry changed after CV was assigned.",
            )
        return item

    def transition(
        self,
        element_id: str,
        state: CanvasCVLifecycle,
        *,
        context_key: str = "",
        result_saved: bool | None = None,
        result_applied: bool | None = None,
        message: str = "",
        result: dict | None = None,
    ) -> CanvasCVState:
        current = self._items.get(str(element_id))
        if current is None:
            current = CanvasCVState(str(element_id), str(context_key))
        item = replace(
            current,
            context_key=str(context_key or current.context_key),
            state=CanvasCVLifecycle(state),
            result_saved=(
                current.result_saved if result_saved is None else bool(result_saved)
            ),
            result_applied=(
                current.result_applied
                if result_applied is None
                else bool(result_applied)
            ),
            message=str(message),
            result=(dict(result) if result is not None else current.result),
        )
        self._items[item.element_id] = item
        return item

    def put_back(self, element_id: str, item: CanvasCVState | None) -> None:
        """Forget a run without an outcome; ``None`` means nothing was known before it."""
        if item is None:
            self._items.pop(str(element_id), None)
        else:
            self._items[str(element_id)] = item

    def snapshots(
        self, *, context_for=None, states: set[CanvasCVLifecycle] | None = None
    ):
        values = []
        for element_id in sorted(self._items):
            key = context_for(element_id) if callable(context_for) else ""
            item = self.get(element_id, context_key=str(key or ""))
            if item is not None and (states is None or item.state in states):
                values.append(item)
        return tuple(values)

    def element_for_context(self, context_key: str) -> str | None:
        for element_id, item in self._items.items():
            if item.context_key == str(context_key):
                return element_id
        return None


def validate_lifecycle(value: object) -> dict:
    if not isinstance(value, dict) or set(value) != {
        "format",
        "intent",
        "state",
        "result_saved",
        "result_applied",
        "message",
        "result",
    }:
        raise ValueError("Invalid CV compute lifecycle format")
    if value.get("format") != FORMAT or not isinstance(value["intent"], dict):
        raise ValueError("Invalid CV compute lifecycle identity")
    intent = value["intent"]
    if set(intent) != {"binding_recipe_hash", "selection_context", "source_identity"}:
        raise ValueError("Invalid CV compute lifecycle intent")
    if (
        not isinstance(intent["binding_recipe_hash"], str)
        or len(intent["binding_recipe_hash"]) != 64
    ):
        raise ValueError("Invalid CV compute lifecycle recipe hash")
    if not isinstance(intent["selection_context"], dict):
        raise ValueError("Invalid CV compute lifecycle selection context")
    if (
        not isinstance(intent["source_identity"], str)
        or not intent["source_identity"].strip()
    ):
        raise ValueError("Invalid CV compute lifecycle source identity")
    state = CanvasCVLifecycle(value["state"])
    if state not in _DURABLE_STATES:
        raise ValueError("Running CV lifecycle is transient")
    if (
        type(value["result_saved"]) is not bool
        or type(value["result_applied"]) is not bool
    ):
        raise ValueError("Invalid CV compute lifecycle flags")
    if not isinstance(value["message"], str):
        raise ValueError("Invalid CV compute lifecycle message")
    result = value["result"]
    if result is not None and (
        not isinstance(result, dict)
        or set(result) != {"run_id", "artifact_ref", "artifact_sha256"}
        or not all(isinstance(result[key], str) for key in result)
    ):
        raise ValueError("Invalid CV compute lifecycle result identity")
    if state is CanvasCVLifecycle.READY and (
        not value["result_saved"]
        or result is None
        or not result["run_id"]
    ):
        raise ValueError("Ready CV lifecycle requires a persisted result receipt")
    return json.loads(json.dumps(value))


def lifecycle_from_state(
    state: CanvasCVState,
    binding: dict,
    selection_context: dict,
    *,
    source_identity: str = "",
) -> dict:
    durable_state = state.state
    if durable_state is CanvasCVLifecycle.RUNNING:
        durable_state = CanvasCVLifecycle.PENDING
    result = dict(state.result) if state.result else None
    payload = {
        "format": FORMAT,
        "intent": {
            "binding_recipe_hash": binding_recipe_hash(binding),
            "selection_context": dict(selection_context),
            "source_identity": str(
                source_identity
                or binding.get("source_sha256")
                or binding.get("source_ref")
                or ""
            ),
        },
        "state": durable_state.value,
        "result_saved": bool(state.result_saved),
        "result_applied": bool(state.result_applied),
        "message": str(state.message),
        "result": result,
    }
    return validate_lifecycle(payload)


def lifecycle_source_identity(value: object) -> str:
    """Return the durable source identity after validating a lifecycle record."""
    return str(validate_lifecycle(value)["intent"]["source_identity"])


def state_from_lifecycle(
    element_id: str, value: object, binding: dict
) -> CanvasCVState:
    payload = validate_lifecycle(value)
    if payload["intent"]["binding_recipe_hash"] != binding_recipe_hash(binding):
        return CanvasCVState(
            str(element_id), "", CanvasCVLifecycle.STALE, message="recipe_changed"
        )
    context = payload["intent"]["selection_context"]
    key = "|".join(
        str(context.get(name, ""))
        for name in (
            "project_ref",
            "element_id",
            "geometry_revision",
            "source_revision",
            "source_ref",
            "frame_ref",
            "timeline_id",
            "timeline_revision",
            "frame_index",
        )
    )
    return CanvasCVState(
        str(element_id),
        key,
        CanvasCVLifecycle(payload["state"]),
        bool(payload["result_saved"]),
        bool(payload["result_applied"]),
        str(payload["message"]),
        dict(payload["result"]) if payload["result"] else None,
    )
