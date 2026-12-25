"""Qt-free, bounded snapshots for local context feedback."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Any

from .runtime_identity import RuntimeIdentity


SCHEMA = "feedback-context.v1"
RUNTIME_SCHEMA = "feedback-context.v2"
PROJECTED_SCHEMA = "feedback-context.v3"
MAX_OBSERVATIONS = 16
MAX_SELECTION = 200  # objects of one work selection, attached at once
MAX_CONTEXT_BYTES = 128 * 1024
# Text of a field, of a list or of another widget is data of the person, never a caption.
CAPTION_KINDS = frozenset({"button", "choice", "tab", "menu_action"})
MAX_CAPTION = 128


def _fields(value: object, names: set[str]) -> dict[str, Any]:
    if type(value) is not dict or set(value) != names:
        raise ValueError("Invalid feedback fields")
    return value


def _string(value: object, *, maximum: int = 4096, empty: bool = False) -> str:
    if type(value) is not str or len(value) > maximum or (not empty and not value):
        raise ValueError("Invalid feedback string")
    return value


def canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class TargetRef:
    kind: str
    owner: str
    key: str
    revision: str = ""
    project_id: str = ""

    def __post_init__(self) -> None:
        _string(self.kind, maximum=32)
        if self.kind not in {"ui", "domain", "code", "visual"}:
            raise ValueError("Unknown feedback target kind")
        _string(self.owner, maximum=256)
        _string(self.key, maximum=1024)
        _string(self.revision, maximum=256, empty=True)
        _string(self.project_id, maximum=256, empty=True)

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "owner": self.owner, "key": self.key,
                "revision": self.revision, "project_id": self.project_id}

    @classmethod
    def from_dict(cls, value: object) -> TargetRef:
        data = _fields(value, {"kind", "owner", "key", "revision", "project_id"})
        return cls(**data)


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def __post_init__(self) -> None:
        for value in (self.x, self.y, self.width, self.height):
            # Check the Qt coordinate range before converting integers to a
            # float: math.isfinite alone raises OverflowError for huge JSON ints.
            if (type(value) not in (int, float)
                    or not -(2**31) <= value <= 2**31 - 1
                    or not math.isfinite(value)):
                raise ValueError("Invalid feedback rectangle")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Invalid feedback rectangle size")

    def to_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "width": self.width,
                "height": self.height}

    @classmethod
    def from_dict(cls, value: object) -> Rect:
        return cls(**_fields(value, {"x", "y", "width", "height"}))


@dataclass(frozen=True)
class Observation:
    id: str
    target: TargetRef
    surface_id: str
    captured_at: str
    label: str
    rect: Rect
    properties_json: str = "{}"
    level: str = "ui"
    status: str = "ready"

    def __post_init__(self) -> None:
        _string(self.id, maximum=128)
        if not isinstance(self.target, TargetRef) or not isinstance(self.rect, Rect):
            raise ValueError("Invalid feedback target or rectangle")
        _string(self.surface_id, maximum=256)
        _string(self.captured_at, maximum=64)
        _string(self.label, maximum=1024)
        _string(self.properties_json, maximum=32768)
        _string(self.level, maximum=32)
        _string(self.status, maximum=32)
        if self.level not in {"ui", "domain", "code", "visual"}:
            raise ValueError("Unknown observation level")
        if self.status not in {"ready", "unavailable", "pending"}:
            raise ValueError("Unknown observation status")
        try:
            properties = json.loads(self.properties_json)
            if type(properties) is not dict:
                raise ValueError("Properties must be an object")
            canonical = canonical_bytes(properties).decode("utf-8")
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("Invalid observation properties") from exc
        if len(canonical.encode("utf-8")) > 32768:
            raise ValueError("Observation properties too large")
        object.__setattr__(self, "properties_json", canonical)

    def to_dict(self) -> dict[str, object]:
        return {"id": self.id, "target": self.target.to_dict(),
                "surface_id": self.surface_id, "captured_at": self.captured_at,
                "label": self.label, "rect": self.rect.to_dict(),
                "properties_json": self.properties_json, "level": self.level,
                "status": self.status}

    @classmethod
    def from_dict(cls, value: object) -> Observation:
        data = _fields(value, {"id", "target", "surface_id", "captured_at",
                               "label", "rect", "properties_json", "level", "status"})
        return cls(**{**data, "target": TargetRef.from_dict(data["target"]),
                      "rect": Rect.from_dict(data["rect"])})


@dataclass(frozen=True)
class ProjectedUIObservation:
    """Closed delivery snapshot; unselected geometry is absent from the wire."""

    id: str
    target: TargetRef
    surface_id: str
    captured_at: str
    label: str
    properties_json: str
    size: tuple[float, float] | None = None
    position: tuple[float, float] | None = None
    level: str = "ui"
    status: str = "ready"

    def __post_init__(self) -> None:
        for value, maximum in ((self.id, 128), (self.surface_id, 256),
                               (self.captured_at, 64), (self.label, 1024),
                               (self.properties_json, 32768)):
            _string(value, maximum=maximum)
        if (not isinstance(self.target, TargetRef) or self.target.kind != "ui"
                or self.target.owner != self.surface_id or self.level != "ui"
                or self.status != "ready"):
            raise ValueError("Invalid projected UI identity")
        for pair, positive in ((self.size, True), (self.position, False)):
            if pair is None:
                continue
            if type(pair) is not tuple or len(pair) != 2:
                raise ValueError("Invalid projected UI geometry")
            for number in pair:
                if (type(number) not in (int, float) or not -(2**31) <= number <= 2**31 - 1
                        or not math.isfinite(number) or (positive and number <= 0)):
                    raise ValueError("Invalid projected UI geometry")
        try:
            properties = json.loads(self.properties_json)
            if type(properties) is not dict:
                raise ValueError("Invalid UI properties")
            canonical = canonical_bytes(properties).decode("utf-8")
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("Invalid projected UI properties") from exc
        if canonical != self.properties_json or len(canonical.encode("utf-8")) > 32768:
            raise ValueError("Noncanonical projected UI properties")

    def to_dict(self) -> dict[str, object]:
        result = {"id": self.id, "target": self.target.to_dict(),
                  "surface_id": self.surface_id, "captured_at": self.captured_at,
                  "label": self.label, "properties_json": self.properties_json,
                  "level": self.level, "status": self.status}
        if self.size is not None:
            result["size"] = {"width": self.size[0], "height": self.size[1]}
        if self.position is not None:
            result["position"] = {"x": self.position[0], "y": self.position[1]}
        return result

    @classmethod
    def from_dict(cls, value: object) -> ProjectedUIObservation:
        required = {"id", "target", "surface_id", "captured_at", "label",
                    "properties_json", "level", "status"}
        if type(value) is not dict or not required <= set(value) or set(value) - required - {"size", "position"}:
            raise ValueError("Invalid projected UI fields")
        size = _fields(value["size"], {"width", "height"}) if "size" in value else None
        position = _fields(value["position"], {"x", "y"}) if "position" in value else None
        return cls(value["id"], TargetRef.from_dict(value["target"]), value["surface_id"],
                   value["captured_at"], value["label"], value["properties_json"],
                   (size["width"], size["height"]) if size is not None else None,
                   (position["x"], position["y"]) if position is not None else None,
                   value["level"], value["status"])


@dataclass(frozen=True)
class ContextEnvelope:
    observations: tuple[Observation | ProjectedUIObservation, ...] = ()
    runtime: RuntimeIdentity | None = None

    def __post_init__(self) -> None:
        if self.runtime is not None and not isinstance(self.runtime, RuntimeIdentity):
            raise ValueError("Invalid feedback runtime identity")
        if type(self.observations) is not tuple or len(self.observations) > MAX_OBSERVATIONS:
            raise ValueError("Too many feedback observations")
        if any(not isinstance(item, (Observation, ProjectedUIObservation)) for item in self.observations):
            raise ValueError("Invalid feedback observation")
        if any(isinstance(item, Observation) and item.target.kind == "ui" for item in self.observations) and any(
                isinstance(item, ProjectedUIObservation) for item in self.observations):
            raise ValueError("Mixed raw and projected UI observations")
        ids = [item.id for item in self.observations]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate observation ID")
        if len(canonical_bytes(self.to_dict())) > MAX_CONTEXT_BYTES:
            raise ValueError("Feedback context exceeds byte limit")

    def to_dict(self) -> dict[str, object]:
        projected = any(isinstance(item, ProjectedUIObservation) for item in self.observations)
        result = {"schema": PROJECTED_SCHEMA if projected else RUNTIME_SCHEMA if self.runtime is not None else SCHEMA,
                  "observations": [item.to_dict() for item in self.observations]}
        if self.runtime is not None:
            result["runtime"] = self.runtime.to_dict()
        return result

    @classmethod
    def from_dict(cls, value: object) -> ContextEnvelope:
        projected = type(value) is dict and value.get("schema") == PROJECTED_SCHEMA
        with_runtime = type(value) is dict and (value.get("schema") == RUNTIME_SCHEMA or
                                                  projected and "runtime" in value)
        data = _fields(value, {"schema", "observations", "runtime"} if with_runtime else {"schema", "observations"})
        if data["schema"] not in (SCHEMA, RUNTIME_SCHEMA, PROJECTED_SCHEMA) or type(data["observations"]) is not list:
            raise ValueError("Unsupported feedback context schema")
        if len(data["observations"]) > MAX_OBSERVATIONS:
            raise ValueError("Too many feedback observations")
        if projected and not any(type(item) is dict and type(item.get("target")) is dict and
                                 item["target"].get("kind") == "ui" for item in data["observations"]):
            raise ValueError("Projected context requires UI observation")
        observations = tuple(ProjectedUIObservation.from_dict(item) if projected and
                             type(item) is dict and type(item.get("target")) is dict and
                             item["target"].get("kind") == "ui" else Observation.from_dict(item)
                             for item in data["observations"])
        if projected != any(isinstance(item, ProjectedUIObservation) for item in observations):
            raise ValueError("Projected UI requires context v3")
        return cls(observations, RuntimeIdentity.from_dict(data["runtime"]) if with_runtime else None)
