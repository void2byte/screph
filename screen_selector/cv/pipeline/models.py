from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any, Dict, List, Optional
import uuid

from ..compat_policy import param_alias_policy
from ..app_mode import AppMode, parse_app_mode
from .spec_migration import (
    CVSpecDecodeResult,
    build_migration_report,
    reject_unknown_fields,
    require_supported_schema_version,
)
from .spec_identity import (
    CVSpecKind,
    CVSpecRevision,
    deterministic_legacy_spec_id,
    new_spec_id,
    parse_spec_kind,
    parse_spec_revision,
)


@dataclass
class StepSpec:
    id: str
    type: str
    enabled: bool = True
    params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PipelineSpec:
    version: int = 2
    cv_mode: AppMode = AppMode.GENERAL
    steps: List[StepSpec] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    spec_id: str = field(
        default_factory=lambda: new_spec_id(CVSpecKind.LINEAR_PIPELINE)
    )
    spec_kind: CVSpecKind | str = CVSpecKind.LINEAR_PIPELINE
    revision: CVSpecRevision | Dict[str, Any] = field(
        default_factory=CVSpecRevision
    )

    def __post_init__(self) -> None:
        if not isinstance(self.spec_id, str):
            raise ValueError("Pipeline spec_id must be a string.")
        self.spec_id = self.spec_id.strip()
        if not self.spec_id:
            raise ValueError("Pipeline spec_id must not be empty.")
        self.spec_kind = parse_spec_kind(
            self.spec_kind,
            expected=CVSpecKind.LINEAR_PIPELINE,
        )
        self.revision = parse_spec_revision(self.revision)


PIPELINE_SCHEMA_VERSION = "0.2.0"
PIPELINE_LEGACY_SCHEMA_VERSIONS = ("0.1.0",)
PIPELINE_LEGACY_FORMAT_VERSIONS = ("1", "2")
PRODUCER = "Screph"
PIPELINE_JSON_ROLE = "cv_linear_pipeline_spec"
_PIPELINE_ROOT_FIELDS = frozenset(
    {
        "json_role",
        "version",
        "schema_version_semver",
        "producer",
        "spec_id",
        "spec_kind",
        "revision",
        "cv_mode",
        "steps",
        "metadata",
    }
)
_PIPELINE_STEP_FIELDS = frozenset({"id", "type", "enabled", "params"})
_SPEC_REVISION_FIELDS = frozenset({"semantic", "layout"})


class PipelineSpecDecodeError(ValueError):
    """Raised by strict pipeline spec readers for malformed payloads."""


class PipelineSpecValidationError(ValueError):
    """Raised when a typed pipeline violates its mode-scoped contract."""


def _schema_version_from_payload(data: Any, fallback: str = "legacy") -> str:
    if isinstance(data, dict):
        for key in ("schema_version_semver", "schema_version", "version"):
            value = data.get(key)
            if value not in ("", None):
                return str(value)
    return fallback


def _ensure_migration_metadata(
    metadata: Dict[str, Any],
    *,
    schema_version_from: str = "",
) -> Dict[str, Any]:
    out = dict(metadata or {})
    out.setdefault("schema_version_from", str(schema_version_from or "legacy"))
    out.setdefault("schema_version_to", PIPELINE_SCHEMA_VERSION)
    out.setdefault("migration_warnings", [])
    out.setdefault("legacy_fields_removed", [])
    return out


def _append_migration_warning(
    metadata: Dict[str, Any],
    *,
    schema_version_from: str = "",
    message: str,
    **context: Any,
) -> Dict[str, Any]:
    out = _ensure_migration_metadata(
        metadata,
        schema_version_from=schema_version_from,
    )
    warning = {
        "message": str(message or ""),
        **{
            key: value
            for key, value in context.items()
            if value not in ("", None)
        },
    }
    out["migration_warnings"] = [
        *list(out.get("migration_warnings") or []),
        warning,
    ]
    return out


def _append_removed_legacy_param(
    metadata: Dict[str, Any],
    *,
    schema_version_from: str = "",
    step_id: str,
    step_type: str,
    param_name: str,
) -> Dict[str, Any]:
    out = _ensure_migration_metadata(
        metadata,
        schema_version_from=schema_version_from,
    )
    out["legacy_fields_removed"] = [
        *list(out.get("legacy_fields_removed") or []),
        _with_alias_policy(
            {
                "step_id": str(step_id or ""),
                "step_type": str(step_type or ""),
                "field": f"params.{param_name}",
            },
            step_type=step_type,
            param_name=param_name,
        ),
    ]
    return out


def _with_alias_policy(
    payload: Dict[str, Any],
    *,
    step_type: str,
    param_name: str,
) -> Dict[str, Any]:
    policy = param_alias_policy(step_type, param_name)
    if policy:
        return {
            **payload,
            "compat_policy": policy,
        }
    return payload


def _prune_empty_migration_metadata(metadata: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(metadata or {})
    if not out.get("migration_warnings") and not out.get("legacy_fields_removed"):
        out.pop("schema_version_from", None)
        out.pop("schema_version_to", None)
        out.pop("migration_warnings", None)
        out.pop("legacy_fields_removed", None)
    return out


def _read_payload_metadata(
    data: Dict[str, Any],
    *,
    strict: bool,
    schema_version_from: str,
) -> Dict[str, Any]:
    raw_metadata = data.get("metadata")
    if raw_metadata in (None, ""):
        return {}
    if isinstance(raw_metadata, dict):
        return dict(raw_metadata)
    if strict:
        raise PipelineSpecDecodeError("Pipeline spec metadata must be an object.")
    return _append_migration_warning(
        {},
        schema_version_from=schema_version_from,
        message="metadata_not_object",
        metadata_type=type(raw_metadata).__name__,
    )


def _normalize_step_params_for_storage(
    step_type: str,
    params: Optional[Dict[str, Any]],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, Any]:
    raw = dict(params or {})
    if not step_type:
        return raw
    from .registry import normalize_step_params

    return normalize_step_params(step_type, raw, cv_mode=cv_mode)


_OPAQUE_PARAMS_MAX_DEPTH = 12


def _validate_opaque_step_params(params: Any) -> Any:
    """Validate preserved parameters for a disabled unknown step.

    Unknown disabled steps are authoring data rather than executable method
    inputs.  Keep their JSON shape intact, while rejecting values that cannot
    safely survive the pipeline spec contract (including non-finite floats).
    """

    def _walk(value: Any, path: str, depth: int = 0) -> Any:
        if depth > _OPAQUE_PARAMS_MAX_DEPTH:
            raise PipelineSpecValidationError(
                f"Opaque step params exceed the nesting limit at {path}."
            )
        if value is None or isinstance(value, (bool, int, str)):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise PipelineSpecValidationError(
                    f"Opaque step params contain a non-finite number at {path}."
                )
            return value
        if isinstance(value, Mapping):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise PipelineSpecValidationError(
                        f"Opaque step params require string keys at {path}."
                    )
            return {key: _walk(item, f"{path}.{key}", depth + 1) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [_walk(item, f"{path}[{index}]", depth + 1) for index, item in enumerate(value)]
        raise PipelineSpecValidationError(
            "Opaque step params must contain only JSON-compatible values; "
            f"got {type(value).__name__} at {path}."
        )

    return _walk(params, "params")


def canonicalize_pipeline_spec(spec: PipelineSpec) -> PipelineSpec:
    steps: List[StepSpec] = []
    used_step_ids: set[str] = set()
    cv_mode = parse_app_mode(getattr(spec, "cv_mode", AppMode.GENERAL))
    metadata = dict(getattr(spec, "metadata", {}) or {})
    schema_version_from = str(metadata.get("schema_version_from") or "")
    for index, item in enumerate((getattr(spec, "steps", None) or [])):
        step_type = str(getattr(item, "type", "") or "")
        if not step_type:
            continue
        from ..methods.core.registry import get_method_by_step_type

        method = get_method_by_step_type(step_type, cv_mode=cv_mode)
        if method is None and bool(getattr(item, "enabled", True)):
            raise PipelineSpecValidationError(
                f"Step {step_type!r} is not registered for "
                f"{cv_mode.value!r} mode."
            )
        step_id = _deterministic_spec_id(
            str(getattr(item, "id", "") or ""),
            prefix="step",
            index=index,
            used_ids=used_step_ids,
        )
        raw_params = dict(getattr(item, "params", {}) or {})
        if method is None:
            normalized_params = _validate_opaque_step_params(raw_params)
        else:
            normalized_params = _normalize_step_params_for_storage(
                step_type,
                raw_params,
                cv_mode=cv_mode,
            )
        for raw_key in (raw_params if method is not None else ()):
            key = str(raw_key or "").strip()
            if key and key not in normalized_params:
                metadata = _append_removed_legacy_param(
                    metadata,
                    schema_version_from=schema_version_from,
                    step_id=step_id,
                    step_type=step_type,
                    param_name=key,
                )
        steps.append(
            StepSpec(
                id=step_id,
                type=step_type,
                enabled=bool(getattr(item, "enabled", True)),
                params=normalized_params,
            )
        )

    version = getattr(spec, "version", 2)
    try:
        version_int = int(version)
    except Exception:
        version_int = 2

    return PipelineSpec(
        version=version_int or 2,
        cv_mode=cv_mode,
        steps=steps,
        metadata=_prune_empty_migration_metadata(metadata),
        spec_id=spec.spec_id,
        spec_kind=spec.spec_kind,
        revision=spec.revision,
    )


def new_step(step_type: str, params: Optional[Dict[str, Any]] = None) -> StepSpec:
    return StepSpec(
        id=str(uuid.uuid4()),
        type=str(step_type),
        enabled=True,
        params=dict(params or {}),
    )


def serialize_pipeline_spec(spec: PipelineSpec) -> Dict[str, Any]:
    canonical = canonicalize_pipeline_spec(spec)
    payload = {
        "json_role": PIPELINE_JSON_ROLE,
        "version": int(getattr(canonical, "version", 2) or 2),
        "schema_version_semver": PIPELINE_SCHEMA_VERSION,
        "producer": PRODUCER,
        "spec_id": canonical.spec_id,
        "spec_kind": canonical.spec_kind.value,
        "revision": canonical.revision.to_dict(),
        "cv_mode": canonical.cv_mode.value,
        "steps": [
            {
                "id": s.id,
                "type": s.type,
                "enabled": bool(getattr(s, "enabled", True)),
                "params": dict(getattr(s, "params", {}) or {}),
            }
            for s in (canonical.steps or [])
        ],
    }
    metadata = dict(getattr(canonical, "metadata", {}) or {})
    if metadata:
        payload["metadata"] = metadata
    return payload


def pipeline_spec_semantic_payload(spec: PipelineSpec) -> Dict[str, Any]:
    """Return authored execution semantics without identity or revisions."""

    return {
        "spec_kind": CVSpecKind.LINEAR_PIPELINE.value,
        "cv_mode": parse_app_mode(spec.cv_mode).value,
        "steps": [
            {
                "id": str(step.id or ""),
                "type": str(step.type or ""),
                "enabled": bool(step.enabled),
                "params": dict(step.params or {}),
            }
            for step in tuple(spec.steps or ())
        ],
    }


def pipeline_spec_semantic_digest(spec: PipelineSpec) -> str:
    payload = pipeline_spec_semantic_payload(spec)
    normalized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def advance_pipeline_spec_revision(
    before: PipelineSpec,
    after: PipelineSpec,
    *,
    base_revision: CVSpecRevision | None = None,
) -> bool:
    """Advance the semantic component for one authored transition."""

    changed = pipeline_spec_semantic_payload(before) != (
        pipeline_spec_semantic_payload(after)
    )
    requested = base_revision or before.revision
    base = CVSpecRevision(
        semantic=max(
            before.revision.semantic,
            after.revision.semantic,
            requested.semantic,
        ),
        layout=max(
            before.revision.layout,
            after.revision.layout,
            requested.layout,
        ),
    )
    after.revision = base.bump(semantic=changed)
    return changed


def deserialize_pipeline_spec(data: Any) -> PipelineSpec:
    return _deserialize_pipeline_spec(data, strict=False)


def deserialize_pipeline_spec_with_report(
    data: Any,
    *,
    strict: bool = False,
) -> CVSpecDecodeResult[PipelineSpec]:
    spec = _deserialize_pipeline_spec(data, strict=strict)
    source_version = (
        require_supported_schema_version(
            data,
            current_version=PIPELINE_SCHEMA_VERSION,
            strict=strict,
            error_type=PipelineSpecDecodeError,
            spec_label="Pipeline spec",
            supported_legacy_versions=PIPELINE_LEGACY_SCHEMA_VERSIONS,
            supported_legacy_format_versions=(
                PIPELINE_LEGACY_FORMAT_VERSIONS
            ),
        )
        if isinstance(data, dict)
        else "invalid"
    )
    return CVSpecDecodeResult(
        spec=spec,
        migration_report=build_migration_report(
            spec_kind="linear_pipeline",
            schema_version_from=source_version,
            schema_version_to=PIPELINE_SCHEMA_VERSION,
            metadata=spec.metadata,
        ),
    )


def deserialize_pipeline_spec_strict(data: Any) -> PipelineSpec:
    return _deserialize_pipeline_spec(data, strict=True)


def _deserialize_pipeline_spec(data: Any, *, strict: bool) -> PipelineSpec:
    if not isinstance(data, dict):
        raise PipelineSpecDecodeError(
            "Pipeline spec payload must be an object."
        )
    json_role = str(data.get("json_role") or "").strip()
    if json_role and json_role != PIPELINE_JSON_ROLE:
        raise PipelineSpecDecodeError(
            f"Pipeline spec json_role must be {PIPELINE_JSON_ROLE!r}."
        )
    producer = str(data.get("producer") or "").strip()
    if producer and producer != PRODUCER:
        raise PipelineSpecDecodeError(
            f"Pipeline spec producer must be {PRODUCER!r}."
        )
    source_version = require_supported_schema_version(
        data,
        current_version=PIPELINE_SCHEMA_VERSION,
        strict=strict,
        error_type=PipelineSpecDecodeError,
        spec_label="Pipeline spec",
        supported_legacy_versions=PIPELINE_LEGACY_SCHEMA_VERSIONS,
        supported_legacy_format_versions=(
            PIPELINE_LEGACY_FORMAT_VERSIONS
        ),
    )
    strict = strict or source_version == PIPELINE_SCHEMA_VERSION
    if strict and json_role != PIPELINE_JSON_ROLE:
        raise PipelineSpecDecodeError(
            f"Pipeline spec json_role must be {PIPELINE_JSON_ROLE!r}."
        )
    if strict and producer != PRODUCER:
        raise PipelineSpecDecodeError(
            f"Pipeline spec producer must be {PRODUCER!r}."
        )
    if strict:
        reject_unknown_fields(
            data,
            allowed_fields=_PIPELINE_ROOT_FIELDS,
            error_type=PipelineSpecDecodeError,
            path="Pipeline spec",
        )
    schema_version_from = source_version
    metadata = _read_payload_metadata(
        data,
        strict=strict,
        schema_version_from=schema_version_from,
    )
    spec_id, spec_kind, revision, metadata = _read_pipeline_identity(
        data,
        strict=strict,
        metadata=metadata,
        schema_version_from=schema_version_from,
    )
    raw_cv_mode = data.get("cv_mode")
    if raw_cv_mode in (None, ""):
        if strict:
            raise PipelineSpecDecodeError("Pipeline spec cv_mode is required.")
        cv_mode = AppMode.GENERAL
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_cv_mode",
            assumed_cv_mode=cv_mode.value,
        )
    else:
        try:
            cv_mode = parse_app_mode(raw_cv_mode)
        except ValueError as exc:
            raise PipelineSpecDecodeError(str(exc)) from exc
    if not strict:
        if not json_role:
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="missing_json_role",
            )
        elif json_role != PIPELINE_JSON_ROLE:
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="unexpected_json_role",
                json_role=json_role,
                expected_json_role=PIPELINE_JSON_ROLE,
            )
    raw_steps = data.get("steps", [])
    steps: List[StepSpec] = []
    used_step_ids: set[str] = set()
    if isinstance(raw_steps, list):
        for index, item in enumerate(raw_steps):
            if not isinstance(item, dict):
                if strict:
                    raise PipelineSpecDecodeError(
                        f"Pipeline step at index {index} must be an object."
                    )
                metadata = _append_migration_warning(
                    metadata,
                    schema_version_from=schema_version_from,
                    message="malformed_step",
                    index=index,
                    reason="step_not_object",
                )
                continue
            raw_step_id = str(item.get("id") or "").strip()
            if strict and not raw_step_id:
                raise PipelineSpecDecodeError(
                    f"Pipeline step at index {index} is missing id."
                )
            step_id = _deterministic_spec_id(
                raw_step_id,
                prefix="legacy-step",
                index=index,
                used_ids=used_step_ids,
            )
            if not raw_step_id:
                metadata = _append_migration_warning(
                    metadata,
                    schema_version_from=schema_version_from,
                    message="missing_step_id",
                    index=index,
                    assigned_id=step_id,
                )
            if strict:
                reject_unknown_fields(
                    item,
                    allowed_fields=_PIPELINE_STEP_FIELDS,
                    error_type=PipelineSpecDecodeError,
                    path=f"Pipeline step at index {index}",
                )
                missing_fields = [
                    field_name
                    for field_name in ("type", "enabled", "params")
                    if field_name not in item
                ]
                if missing_fields:
                    raise PipelineSpecDecodeError(
                        f"Pipeline step at index {index} is missing fields: "
                        + ", ".join(missing_fields)
                        + "."
                    )
                if not isinstance(item.get("enabled"), bool):
                    raise PipelineSpecDecodeError(
                        f"Pipeline step at index {index} enabled must be a boolean."
                    )
            if raw_step_id and step_id != raw_step_id:
                if strict:
                    raise PipelineSpecDecodeError(
                        f"Duplicate pipeline step id: {raw_step_id!r}."
                    )
                metadata = _append_migration_warning(
                    metadata,
                    schema_version_from=schema_version_from,
                    message="duplicate_step_id",
                    index=index,
                    original_id=raw_step_id,
                    assigned_id=step_id,
                )
            step_type = str(item.get("type") or "")
            if not step_type:
                if strict:
                    raise PipelineSpecDecodeError(
                        f"Pipeline step at index {index} is missing type."
                    )
                metadata = _append_migration_warning(
                    metadata,
                    schema_version_from=schema_version_from,
                    message="malformed_step",
                    index=index,
                    step_id=step_id,
                    reason="missing_type",
                )
                continue
            raw_params = item.get("params", {}) or {}
            if not isinstance(raw_params, dict):
                if strict:
                    raise PipelineSpecDecodeError(
                        f"Pipeline step at index {index} params must be an object."
                    )
                metadata = _append_migration_warning(
                    metadata,
                    schema_version_from=schema_version_from,
                    message="malformed_step_params",
                    index=index,
                    step_id=step_id,
                    step_type=step_type,
                    params_type=type(raw_params).__name__,
                )
                raw_params = {}
            if strict:
                from ..methods.core.registry import get_method_by_step_type

                method = get_method_by_step_type(
                    step_type,
                    cv_mode=cv_mode,
                )
                if method is None and not bool(item.get("enabled", True)):
                    try:
                        _validate_opaque_step_params(raw_params)
                    except PipelineSpecValidationError as exc:
                        raise PipelineSpecDecodeError(str(exc)) from exc
                else:
                    normalized_params = _normalize_step_params_for_storage(
                        step_type,
                        raw_params,
                        cv_mode=cv_mode,
                    )
                    removed_params = sorted(
                        str(key)
                        for key in raw_params
                        if str(key) not in normalized_params
                    )
                    if removed_params:
                        raise PipelineSpecDecodeError(
                            f"Pipeline step at index {index} contains unsupported "
                            "or legacy params: "
                            + ", ".join(removed_params)
                            + "."
                        )
            steps.append(
                StepSpec(
                    id=step_id,
                    type=step_type,
                    enabled=bool(item.get("enabled", True)),
                    params=dict(raw_params),
                )
            )
    elif strict:
        raise PipelineSpecDecodeError("Pipeline spec steps must be a list.")
    else:
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="steps_not_list",
            steps_type=type(raw_steps).__name__,
        )
    version = data.get("version", 2)
    try:
        version_int = int(version)
    except Exception as exc:
        if strict:
            raise PipelineSpecDecodeError("Pipeline spec version must be an integer.") from exc
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="invalid_version",
            version=str(version),
        )
        version_int = 2
    return canonicalize_pipeline_spec(
        PipelineSpec(
            version=version_int or 2,
            cv_mode=cv_mode,
            steps=steps,
            metadata=metadata,
            spec_id=spec_id,
            spec_kind=spec_kind,
            revision=revision,
        )
    )


def _read_pipeline_identity(
    data: Dict[str, Any],
    *,
    strict: bool,
    metadata: Dict[str, Any],
    schema_version_from: str,
) -> tuple[str, CVSpecKind, CVSpecRevision, Dict[str, Any]]:
    raw_spec_id = data.get("spec_id")
    if isinstance(raw_spec_id, str) and raw_spec_id.strip():
        spec_id = raw_spec_id.strip()
    elif strict:
        raise PipelineSpecDecodeError(
            "Pipeline spec spec_id must be a non-empty string."
        )
    else:
        spec_id = deterministic_legacy_spec_id(
            data,
            kind=CVSpecKind.LINEAR_PIPELINE,
        )
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message=(
                "missing_spec_id"
                if raw_spec_id in (None, "")
                else "invalid_spec_id"
            ),
            assigned_spec_id=spec_id,
        )

    raw_spec_kind = data.get("spec_kind")
    if raw_spec_kind in (None, ""):
        if strict:
            raise PipelineSpecDecodeError("Pipeline spec spec_kind is required.")
        spec_kind = CVSpecKind.LINEAR_PIPELINE
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_spec_kind",
            assumed_spec_kind=spec_kind.value,
        )
    else:
        try:
            spec_kind = parse_spec_kind(
                raw_spec_kind,
                expected=CVSpecKind.LINEAR_PIPELINE,
            )
        except ValueError as exc:
            raise PipelineSpecDecodeError(str(exc)) from exc

    raw_revision = data.get("revision")
    if raw_revision is None:
        if strict:
            raise PipelineSpecDecodeError("Pipeline spec revision is required.")
        revision = CVSpecRevision()
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_revision",
            assumed_semantic_revision=0,
            assumed_layout_revision=0,
        )
    else:
        if strict:
            if not isinstance(raw_revision, dict):
                raise PipelineSpecDecodeError(
                    "Pipeline spec revision must be an object."
                )
            reject_unknown_fields(
                raw_revision,
                allowed_fields=_SPEC_REVISION_FIELDS,
                error_type=PipelineSpecDecodeError,
                path="Pipeline spec revision",
            )
            missing_revision_fields = sorted(
                _SPEC_REVISION_FIELDS.difference(raw_revision)
            )
            if missing_revision_fields:
                raise PipelineSpecDecodeError(
                    "Pipeline spec revision is missing fields: "
                    + ", ".join(missing_revision_fields)
                    + "."
                )
        try:
            revision = parse_spec_revision(raw_revision)
        except ValueError as exc:
            raise PipelineSpecDecodeError(str(exc)) from exc
    return spec_id, spec_kind, revision, metadata


def _deterministic_spec_id(
    value: str,
    *,
    prefix: str,
    index: int,
    used_ids: set[str],
) -> str:
    candidate = str(value or "").strip() or f"{prefix}-{int(index) + 1}"
    base = candidate
    suffix = 2
    while candidate in used_ids:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate
