"""Typed provider capabilities for the shared temporal execution path."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from .contracts import TemporalExecutionCapability
from .output_schema import TemporalOutputSchema


class TemporalSeedKind(str, Enum):
    BBOX = "bbox"
    MASK = "mask"
    KEYFRAME = "keyframe"


class TemporalResetSemantics(str, Enum):
    STATELESS = "stateless"
    RESET_STATE = "reset_state"
    FAIL_ON_GAP = "fail_on_gap"


class TemporalProviderCapabilityUnavailable(ValueError):
    def __init__(self, issue_code: str, message: str) -> None:
        issue_code = str(issue_code or "").strip()
        if not issue_code:
            raise ValueError("Provider capability issue_code is required.")
        super().__init__(str(message or "").strip())
        self.issue_code = issue_code


@dataclass(frozen=True, slots=True)
class TemporalProviderCapabilityContract:
    method_id: str
    execution_capability: TemporalExecutionCapability
    reset_semantics: TemporalResetSemantics
    supported_gap_policies: tuple[str, ...]
    supported_directions: tuple[str, ...]
    supported_scopes: tuple[str, ...]
    output_schemas: tuple[TemporalOutputSchema, ...]
    required_seed_kinds: tuple[TemporalSeedKind, ...] = ()
    ready: bool = True
    issue_code: str = ""
    message: str = ""
    repair_action: str = ""
    graph_outputs: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def __post_init__(self) -> None:
        method_id = str(self.method_id or "").strip()
        if not method_id:
            raise ValueError("Temporal provider capability method_id is required.")
        if not isinstance(self.execution_capability, TemporalExecutionCapability):
            raise TypeError("execution_capability has an invalid type.")
        if not isinstance(self.reset_semantics, TemporalResetSemantics):
            raise TypeError("reset_semantics has an invalid type.")
        seeds = tuple(self.required_seed_kinds or ())
        if any(not isinstance(item, TemporalSeedKind) for item in seeds):
            raise TypeError("required_seed_kinds contains an invalid value.")
        if len(set(seeds)) != len(seeds):
            raise ValueError("required_seed_kinds must be unique.")
        gaps = _normalized_values(self.supported_gap_policies)
        directions = _normalized_values(self.supported_directions)
        scopes = _normalized_values(self.supported_scopes)
        if not gaps or any(item not in {"explicit_gap", "reset", "fail"} for item in gaps):
            raise ValueError("supported_gap_policies is invalid.")
        if not directions or any(item not in {"forward", "backward"} for item in directions):
            raise ValueError("supported_directions is invalid.")
        if not scopes or any(
            item not in {
                "offline_range",
                "offline_clip",
                "offline_timeline",
                "window_preview",
                "live",
            }
            for item in scopes
        ):
            raise ValueError("supported_scopes is invalid.")
        schemas = tuple(self.output_schemas or ())
        if (self.ready and not schemas) or any(
            not isinstance(item, TemporalOutputSchema) for item in schemas
        ):
            raise TypeError("output_schemas requires typed schemas.")
        if len({item.output_kind for item in schemas}) != len(schemas):
            raise ValueError("output_schemas must have unique output kinds.")
        outputs = {item.output_kind for item in schemas}
        seen = set()
        projections = tuple((role, tuple(kinds)) for role, kinds in self.graph_outputs)
        for role, kinds in projections:
            if (not isinstance(role, str) or not role.strip() or role in seen or not kinds
                    or len(set(kinds)) != len(kinds) or not set(kinds) <= outputs):
                raise ValueError("Graph roles must be unique and project declared output kinds.")
            seen.add(role)
        issue_code = str(self.issue_code or "").strip()
        message = str(self.message or "").strip()
        repair_action = str(self.repair_action or "").strip()
        if self.ready and (issue_code or message or repair_action):
            raise ValueError("A ready provider cannot expose a readiness blocker.")
        if not self.ready and (not issue_code or not message):
            raise ValueError(
                "An unavailable provider requires issue_code and message."
            )
        if (
            self.reset_semantics is TemporalResetSemantics.FAIL_ON_GAP
            and "reset" in gaps
        ):
            raise ValueError("A fail-on-gap provider cannot advertise reset.")
        if (
            self.execution_capability
            is TemporalExecutionCapability.STATELESS_FRAME
            and self.reset_semantics is not TemporalResetSemantics.STATELESS
        ):
            raise ValueError("Stateless execution requires stateless reset semantics.")
        object.__setattr__(self, "method_id", method_id)
        object.__setattr__(self, "required_seed_kinds", seeds)
        object.__setattr__(self, "supported_gap_policies", gaps)
        object.__setattr__(self, "supported_directions", directions)
        object.__setattr__(self, "supported_scopes", scopes)
        object.__setattr__(self, "output_schemas", schemas)
        object.__setattr__(self, "graph_outputs", projections)
        object.__setattr__(self, "issue_code", issue_code)
        object.__setattr__(self, "message", message)
        object.__setattr__(self, "repair_action", repair_action)

    @property
    def output_kinds(self) -> tuple[str, ...]:
        return tuple(item.output_kind for item in self.output_schemas)

    @property
    def requires_seed_bbox(self) -> bool:
        return TemporalSeedKind.BBOX in self.required_seed_kinds

    @property
    def default_gap_policy(self) -> str:
        return self.supported_gap_policies[0]

    def validate_request(
        self,
        *,
        params: Mapping[str, Any],
        gap_policy: str,
        direction: str,
        scope: str,
    ) -> None:
        if not self.ready:
            raise TemporalProviderCapabilityUnavailable(
                self.issue_code,
                self.message,
            )
        required_params = {
            TemporalSeedKind.BBOX: "seed_bbox",
            TemporalSeedKind.MASK: "seed_mask_ref",
            TemporalSeedKind.KEYFRAME: "seed_keyframe",
        }
        missing = tuple(
            kind.value
            for kind in self.required_seed_kinds
            if required_params[kind] not in params
        )
        if missing:
            raise TemporalProviderCapabilityUnavailable(
                "temporal_provider_seed_required",
                "Temporal provider requires seed inputs: "
                + ", ".join(missing),
            )
        if gap_policy not in self.supported_gap_policies:
            raise TemporalProviderCapabilityUnavailable(
                "temporal_provider_gap_policy_unsupported",
                f"Temporal provider does not support gap policy {gap_policy!r}.",
            )
        if direction not in self.supported_directions:
            raise TemporalProviderCapabilityUnavailable(
                "temporal_provider_direction_unsupported",
                f"Temporal provider does not support direction {direction!r}.",
            )
        if scope not in self.supported_scopes:
            raise TemporalProviderCapabilityUnavailable(
                "temporal_provider_scope_unsupported",
                f"Temporal provider does not support scope {scope!r}.",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "execution_capability": self.execution_capability.value,
            "reset_semantics": self.reset_semantics.value,
            "supported_gap_policies": list(self.supported_gap_policies),
            "supported_directions": list(self.supported_directions),
            "supported_scopes": list(self.supported_scopes),
            "required_seed_kinds": [item.value for item in self.required_seed_kinds],
            "output_schemas": [item.to_dict() for item in self.output_schemas],
            "graph_outputs": {role: list(kinds) for role, kinds in self.graph_outputs},
            "ready": self.ready,
            "issue_code": self.issue_code,
            "message": self.message,
            "repair_action": self.repair_action,
        }


def _normalized_values(values) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            str(item or "").strip()
            for item in tuple(values or ())
            if str(item or "").strip()
        )
    )


__all__ = [
    "TemporalProviderCapabilityContract",
    "TemporalProviderCapabilityUnavailable",
    "TemporalResetSemantics",
    "TemporalSeedKind",
]
