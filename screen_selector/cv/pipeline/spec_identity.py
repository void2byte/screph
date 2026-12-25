from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
from typing import Any, Mapping
from uuid import uuid4


class CVSpecKind(str, Enum):
    LINEAR_PIPELINE = "linear_pipeline"
    METHOD_GRAPH = "method_graph"


class CVCatalogBindingState(str, Enum):
    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"


@dataclass(frozen=True)
class CVCatalogBinding:
    """Typed catalog provenance carried by compiled/runtime artifacts."""

    state: CVCatalogBindingState = CVCatalogBindingState.UNRESOLVED
    identity: str = ""
    issues: tuple[str, ...] = ("catalog_identity_unresolved",)

    def __post_init__(self) -> None:
        state = (
            self.state
            if isinstance(self.state, CVCatalogBindingState)
            else CVCatalogBindingState(str(self.state or "").strip())
        )
        identity = str(self.identity or "").strip()
        issues = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in tuple(self.issues or ())
                if str(item or "").strip()
            )
        )
        if state is CVCatalogBindingState.RESOLVED and not identity:
            raise ValueError("Resolved CV catalog binding requires identity.")
        if state is CVCatalogBindingState.UNRESOLVED:
            identity = ""
            if "catalog_identity_unresolved" not in issues:
                issues = (*issues, "catalog_identity_unresolved")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "identity", identity)
        object.__setattr__(self, "issues", issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "identity": self.identity,
            "issues": list(self.issues),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVCatalogBinding":
        if not isinstance(payload, Mapping):
            raise ValueError("CV catalog binding must be an object.")
        allowed = {"state", "identity", "issues"}
        unknown = sorted(str(key) for key in payload if str(key) not in allowed)
        if unknown:
            raise ValueError(
                "CV catalog binding contains unknown fields: "
                + ", ".join(unknown)
                + "."
            )
        raw_issues = payload.get("issues", ())
        if not isinstance(raw_issues, (list, tuple)):
            raise ValueError("CV catalog binding issues must be an array.")
        return cls(
            state=CVCatalogBindingState(
                str(payload.get("state") or "").strip()
            ),
            identity=str(payload.get("identity") or "").strip(),
            issues=tuple(str(item or "").strip() for item in raw_issues),
        )

    def to_reproducibility(self) -> dict[str, Any]:
        return {
            "status": (
                "reproducible"
                if self.state is CVCatalogBindingState.RESOLVED
                else "non_reproducible"
            ),
            "settings_scope": "descriptor_declared",
            "catalog_identity": self.identity or "unresolved",
            "catalog_binding": self.to_dict(),
            "issues": list(self.issues),
        }


def build_catalog_binding_identity(
    *,
    task_id: str,
    task_version: str,
    recipe_id: str,
    recipe_version: str,
    recipe_digest: str,
) -> str:
    task_id = _required_catalog_text(task_id, "task_id")
    task_version = _required_catalog_text(task_version, "task_version")
    recipe_id = _required_catalog_text(recipe_id, "recipe_id")
    recipe_version = _required_catalog_text(
        recipe_version,
        "recipe_version",
    )
    digest = _normalized_sha256(recipe_digest, "recipe_digest")
    return (
        f"{task_id}@{task_version}|"
        f"{recipe_id}@{recipe_version}|"
        f"sha256:{digest}"
    )


def catalog_provenance_from_metadata(
    metadata: Mapping[str, Any],
    *,
    authored_semantic_digest: str = "",
    authored_steps: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read the fixed, portable catalog provenance subset from spec metadata."""

    if not isinstance(metadata, Mapping):
        raise ValueError("catalog_metadata_invalid")
    raw = metadata.get("task_catalog")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("catalog_metadata_invalid")

    task_id = _required_catalog_text(raw.get("task_id"), "task_id")
    task_version = _required_catalog_text(
        raw.get("task_version"),
        "task_version",
    )
    recipe_id = _required_catalog_text(raw.get("recipe_id"), "recipe_id")
    recipe_version = _required_catalog_text(
        raw.get("recipe_version"),
        "recipe_version",
    )
    recipe_digest = _normalized_sha256(
        raw.get("recipe_digest"),
        "recipe_digest",
    )
    raw_spec_digest = raw.get("spec_semantic_digest")
    raw_pipeline_digest = raw.get("pipeline_semantic_digest")
    if raw_spec_digest in (None, ""):
        raw_spec_digest = raw_pipeline_digest
    spec_digest = _normalized_sha256(
        raw_spec_digest,
        "spec_semantic_digest",
    )
    if raw_pipeline_digest not in (None, "") and (
        _normalized_sha256(
            raw_pipeline_digest,
            "pipeline_semantic_digest",
        )
        != spec_digest
    ):
        raise ValueError("catalog_metadata_invalid")
    if authored_semantic_digest:
        current_digest = _normalized_sha256(
            authored_semantic_digest,
            "authored_semantic_digest",
        )
        if current_digest != spec_digest:
            raise ValueError("catalog_authored_spec_changed")

    raw_native_ref = raw.get("native_ref", {})
    if not isinstance(raw_native_ref, Mapping):
        raise ValueError("catalog_metadata_invalid")
    native_ref: dict[str, str] = {}
    for key in (
        "registry_id",
        "preset_id",
        "provider_id",
        "spec_digest",
        "spec_id",
        "spec_version",
    ):
        if key not in raw_native_ref:
            continue
        value = raw_native_ref.get(key)
        if not isinstance(value, str):
            raise ValueError("catalog_metadata_invalid")
        normalized = value.strip()
        if normalized:
            native_ref[key] = normalized

    provenance: dict[str, Any] = {
        "schema_version": str(raw.get("schema_version") or "").strip(),
        "task_id": task_id,
        "task_version": task_version,
        "recipe_id": recipe_id,
        "recipe_version": recipe_version,
        "recipe_digest": recipe_digest,
        "spec_kind": str(raw.get("spec_kind") or "").strip(),
        "spec_semantic_digest": spec_digest,
        "catalog_identity": build_catalog_binding_identity(
            task_id=task_id,
            task_version=task_version,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            recipe_digest=recipe_digest,
        ),
        "output_contract_id": str(
            raw.get("output_contract_id") or ""
        ).strip(),
    }
    for key in ("task_digest", "catalog_entry_digest"):
        value = raw.get(key)
        if value not in (None, ""):
            provenance[key] = _normalized_sha256(value, key)
    source_contract_digest = raw.get("source_contract_digest")
    if source_contract_digest not in (None, ""):
        source_contract = raw.get("source_contract")
        if not isinstance(source_contract, list):
            raise ValueError("catalog_metadata_invalid")
        normalized_contract_digest = _normalized_sha256(
            source_contract_digest,
            "source_contract_digest",
        )
        if normalized_contract_digest != _canonical_sha256(source_contract):
            raise ValueError("catalog_metadata_invalid")
        provenance["source_contract_digest"] = normalized_contract_digest
    if native_ref:
        provenance["native_ref"] = native_ref
    if "parameter_values" in raw:
        values = raw["parameter_values"]
        if not isinstance(values, dict) or len(values) > 32:
            raise ValueError("catalog_metadata_invalid")
        for key, value in values.items():
            if (not isinstance(key, str) or type(value) not in (str, bool, int, float)
                    or (type(value) is float and not math.isfinite(value))):
                raise ValueError("catalog_metadata_invalid")
        digest = _normalized_sha256(raw.get("parameter_values_digest"), "parameter_values_digest")
        if digest != _canonical_sha256(values):
            raise ValueError("catalog_metadata_invalid")
        targets = raw.get("parameter_targets")
        if not isinstance(targets, dict) or set(targets) != set(values):
            raise ValueError("catalog_metadata_invalid")
        seen_targets = set()
        for key, bindings in targets.items():
            if not isinstance(bindings, list) or not 1 <= len(bindings) <= 32:
                raise ValueError("catalog_metadata_invalid")
            for target in bindings:
                if (not isinstance(target, dict) or set(target) != {"step_id", "parameter"}
                        or any(not isinstance(value, str) or not value for value in target.values())):
                    raise ValueError("catalog_metadata_invalid")
                address = (target["step_id"], target["parameter"])
                if address in seen_targets:
                    raise ValueError("catalog_metadata_invalid")
                seen_targets.add(address)
                step_params = (authored_steps or {}).get(address[0], {})
                actual, expected = step_params.get(address[1]), values[key]
                if address[1] not in step_params or type(actual) is not type(expected) or actual != expected:
                    raise ValueError("catalog_parameter_values_mismatch")
        provenance["parameter_values"] = dict(values)
        provenance["parameter_values_digest"] = digest
    return provenance


def catalog_binding_from_metadata(
    metadata: Mapping[str, Any],
    *,
    authored_semantic_digest: str,
    authored_steps: Mapping[str, Mapping[str, Any]] | None = None,
) -> CVCatalogBinding:
    """Resolve catalog identity only when the authored spec still matches it."""

    if not isinstance(metadata, Mapping):
        return CVCatalogBinding(issues=("catalog_metadata_invalid",))
    has_catalog = "task_catalog" in metadata
    has_binding = "catalog_binding" in metadata
    if not has_catalog and not has_binding:
        return CVCatalogBinding()
    if not has_catalog or not has_binding:
        return CVCatalogBinding(issues=("catalog_metadata_incomplete",))

    try:
        provenance = catalog_provenance_from_metadata(
            metadata,
            authored_semantic_digest=authored_semantic_digest,
            authored_steps=authored_steps,
        )
    except (TypeError, ValueError) as exc:
        issue = str(exc or "").strip()
        if issue not in {
            "catalog_authored_spec_changed",
            "catalog_metadata_invalid",
            "catalog_parameter_values_mismatch",
        }:
            issue = "catalog_metadata_invalid"
        return CVCatalogBinding(issues=(issue,))
    if not provenance:
        return CVCatalogBinding(issues=("catalog_metadata_incomplete",))

    try:
        binding = CVCatalogBinding.from_dict(metadata["catalog_binding"])
    except (KeyError, TypeError, ValueError):
        return CVCatalogBinding(issues=("catalog_metadata_invalid",))
    if binding.state is not CVCatalogBindingState.RESOLVED:
        return CVCatalogBinding(issues=("catalog_binding_unresolved",))
    if binding.identity != provenance["catalog_identity"]:
        return CVCatalogBinding(issues=("catalog_binding_mismatch",))
    if binding.issues:
        return CVCatalogBinding(issues=("catalog_binding_invalid",))
    return CVCatalogBinding(
        state=CVCatalogBindingState.RESOLVED,
        identity=binding.identity,
        issues=(),
    )


def _required_catalog_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"catalog_{field_name}_invalid")
    return value.strip()


def _normalized_sha256(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"catalog_{field_name}_invalid")
    normalized = value.strip().lower()
    if normalized.startswith("sha256:"):
        normalized = normalized[7:]
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef"
        for character in normalized
    ):
        raise ValueError(f"catalog_{field_name}_invalid")
    return normalized


def _canonical_sha256(value: Any) -> str:
    normalized = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CVSpecRevision:
    semantic: int = 0
    layout: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.semantic, int) or isinstance(self.semantic, bool):
            raise ValueError("CV semantic revision must be an integer.")
        if not isinstance(self.layout, int) or isinstance(self.layout, bool):
            raise ValueError("CV layout revision must be an integer.")
        semantic = self.semantic
        layout = self.layout
        if semantic < 0 or layout < 0:
            raise ValueError("CV spec revisions must be non-negative.")

    def bump(
        self,
        *,
        semantic: bool = False,
        layout: bool = False,
    ) -> "CVSpecRevision":
        return CVSpecRevision(
            semantic=self.semantic + int(bool(semantic)),
            layout=self.layout + int(bool(layout)),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "semantic": self.semantic,
            "layout": self.layout,
        }


def new_spec_id(kind: CVSpecKind | str) -> str:
    resolved = parse_spec_kind(kind)
    prefix = "pipeline" if resolved is CVSpecKind.LINEAR_PIPELINE else "graph"
    return f"{prefix}-{uuid4().hex}"


def deterministic_legacy_spec_id(
    payload: Any,
    *,
    kind: CVSpecKind | str,
) -> str:
    resolved = parse_spec_kind(kind)
    prefix = (
        "legacy-pipeline"
        if resolved is CVSpecKind.LINEAR_PIPELINE
        else "legacy-graph"
    )
    normalized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:24]}"


def parse_spec_kind(
    value: CVSpecKind | str,
    *,
    expected: CVSpecKind | str | None = None,
) -> CVSpecKind:
    try:
        resolved = (
            value
            if isinstance(value, CVSpecKind)
            else CVSpecKind(str(value or "").strip())
        )
    except ValueError as exc:
        raise ValueError(f"Unknown CV spec kind {value!r}.") from exc
    if expected is not None:
        expected_kind = parse_spec_kind(expected)
        if resolved is not expected_kind:
            raise ValueError(
                f"CV spec kind must be {expected_kind.value!r}, "
                f"got {resolved.value!r}."
            )
    return resolved


def parse_spec_revision(value: Any) -> CVSpecRevision:
    if isinstance(value, CVSpecRevision):
        return CVSpecRevision(value.semantic, value.layout)
    if not isinstance(value, Mapping):
        raise ValueError("CV spec revision must be an object.")
    unknown_fields = sorted(
        str(key)
        for key in value
        if str(key) not in {"semantic", "layout"}
    )
    if unknown_fields:
        raise ValueError(
            "CV spec revision contains unknown fields: "
            + ", ".join(unknown_fields)
            + "."
        )
    return CVSpecRevision(
        semantic=value.get("semantic", 0),
        layout=value.get("layout", 0),
    )


__all__ = [
    "CVCatalogBinding",
    "CVCatalogBindingState",
    "CVSpecKind",
    "CVSpecRevision",
    "build_catalog_binding_identity",
    "catalog_binding_from_metadata",
    "catalog_provenance_from_metadata",
    "deterministic_legacy_spec_id",
    "new_spec_id",
    "parse_spec_kind",
    "parse_spec_revision",
]
