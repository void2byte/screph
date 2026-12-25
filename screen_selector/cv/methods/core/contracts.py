from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Tuple

from screen_selector.cv.payload_contracts import (
    CV_PAYLOAD_ENVELOPE_MAX_BYTES,
    CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION,
    CV_PAYLOAD_MAX_DEPTH,
    CV_PAYLOAD_MAX_ITEMS,
    CV_PAYLOAD_MAX_ISSUES,
    CV_PAYLOAD_REF_PREFIX,
    CVPayloadEnvelope,
    CVPayloadIssue,
    CVPayloadState,
    CVPayloadStatus,
    is_payload_ref,
)


class CVContractEvaluationError(ValueError):
    """Raised when authored values cannot be evaluated by a typed contract."""


class CVSpatialCapability(str, Enum):
    """Generic spatial capabilities which an execution context may provide."""

    WORLD_SCALE = "world_scale"
    WORLD_TRANSFORM = "world_transform"


class CVSpatialEffect(str, Enum):
    """How a method affects the current-to-source coordinate mapping."""

    PRESERVE_MAPPING = "preserve_mapping"
    SCALE_PRESERVING_TRANSFORM = "scale_preserving_transform"
    GEOMETRY_TRANSFORM = "geometry_transform"


def _normalized_scalar(value: Any) -> Any:
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, str):
        return value.strip().lower()
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise TypeError(
        "CV contract parameter conditions support only scalar values."
    )


@dataclass(frozen=True)
class CVParameterCondition:
    """Serializable parameter predicate used by descriptor contracts."""

    key: str
    accepted_values: Tuple[Any, ...]
    default: Any = None

    def __post_init__(self) -> None:
        key = str(self.key or "").strip()
        if not key:
            raise ValueError("CV parameter condition key must not be empty.")
        values = tuple(_normalized_scalar(item) for item in self.accepted_values)
        if not values:
            raise ValueError(
                "CV parameter condition accepted_values must not be empty."
            )
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "accepted_values", values)
        object.__setattr__(self, "default", _normalized_scalar(self.default))

    def matches(self, params: Mapping[str, Any] | None) -> bool:
        values = params or {}
        raw_value = values.get(self.key, self.default)
        try:
            normalized = _normalized_scalar(raw_value)
        except TypeError as exc:
            raise CVContractEvaluationError(
                f"CV parameter {self.key!r} must be a scalar value."
            ) from exc
        return normalized in self.accepted_values

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "accepted_values": list(self.accepted_values),
            "default": self.default,
        }


@dataclass(frozen=True)
class CVSpatialInputRequirement:
    """A conditional set of alternative spatial capabilities."""

    key: str
    any_of: Tuple[CVSpatialCapability | str, ...]
    when: Tuple[CVParameterCondition, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        key = str(self.key or "").strip()
        if not key:
            raise ValueError("CV spatial requirement key must not be empty.")
        capabilities = tuple(
            CVSpatialCapability(
                str(getattr(item, "value", item) or "").strip()
            )
            for item in self.any_of
        )
        if not capabilities:
            raise ValueError(
                "CV spatial requirement any_of must not be empty."
            )
        conditions = tuple(self.when or ())
        if any(not isinstance(item, CVParameterCondition) for item in conditions):
            raise TypeError(
                "CV spatial requirement conditions must be "
                "CVParameterCondition values."
            )
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "any_of", capabilities)
        object.__setattr__(self, "when", conditions)
        object.__setattr__(self, "description", str(self.description or "").strip())

    def applies_to(self, params: Mapping[str, Any] | None) -> bool:
        return all(condition.matches(params) for condition in self.when)

    def is_satisfied_by(
        self,
        capabilities: Iterable[CVSpatialCapability | str],
    ) -> bool:
        available = {
            CVSpatialCapability(
                str(getattr(item, "value", item) or "").strip()
            )
            for item in capabilities
        }
        return any(item in available for item in self.any_of)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "any_of": [item.value for item in self.any_of],
            "when": [condition.to_dict() for condition in self.when],
            "description": self.description,
        }


@dataclass(frozen=True)
class CVSpatialBehavior:
    """Descriptor-owned spatial input and mapping-effect contract."""

    effect: CVSpatialEffect | str = CVSpatialEffect.PRESERVE_MAPPING
    requirements: Tuple[CVSpatialInputRequirement, ...] = field(
        default_factory=tuple
    )

    def __post_init__(self) -> None:
        effect = CVSpatialEffect(
            str(getattr(self.effect, "value", self.effect) or "").strip()
        )
        requirements = tuple(self.requirements or ())
        if any(
            not isinstance(item, CVSpatialInputRequirement)
            for item in requirements
        ):
            raise TypeError(
                "CV spatial behavior requirements must be "
                "CVSpatialInputRequirement values."
            )
        keys = [item.key for item in requirements]
        if len(keys) != len(set(keys)):
            raise ValueError(
                "CV spatial behavior requirement keys must be unique."
            )
        object.__setattr__(self, "effect", effect)
        object.__setattr__(self, "requirements", requirements)

    @property
    def changes_geometry(self) -> bool:
        return self.effect is not CVSpatialEffect.PRESERVE_MAPPING

    def output_capabilities(
        self,
        capabilities: Iterable[CVSpatialCapability | str],
    ) -> frozenset[CVSpatialCapability]:
        available = {
            CVSpatialCapability(
                str(getattr(item, "value", item) or "").strip()
            )
            for item in capabilities
        }
        if self.effect is CVSpatialEffect.GEOMETRY_TRANSFORM:
            # A scalar world scale is not proof after an arbitrary geometry
            # transform. A full world transform remains usable because runtime
            # composes it with the tracked current-to-source mapping.
            available.discard(CVSpatialCapability.WORLD_SCALE)
        return frozenset(available)

    def active_requirements(
        self,
        params: Mapping[str, Any] | None,
    ) -> Tuple[CVSpatialInputRequirement, ...]:
        return tuple(
            item for item in self.requirements if item.applies_to(params)
        )

    def missing_requirements(
        self,
        params: Mapping[str, Any] | None,
        capabilities: Iterable[CVSpatialCapability | str],
    ) -> Tuple[CVSpatialInputRequirement, ...]:
        available = tuple(capabilities or ())
        return tuple(
            item
            for item in self.active_requirements(params)
            if not item.is_satisfied_by(available)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect": self.effect.value,
            "requirements": [
                requirement.to_dict()
                for requirement in self.requirements
            ],
        }
