"""Shared validation entry point for the canonical Screph project schema."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any, Mapping

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource

CANONICAL_PROJECT_JSON_ROLE = "canonical_project"
CANONICAL_PROJECT_SCHEMA_VERSION = "0.3.0"
CANONICAL_PROJECT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-project-0.3.0.schema.json"
)
CANONICAL_PROJECT_SCHEMA_RESOURCE = "screph-project-0.3.0.schema.json"
SUPPORTED_CANONICAL_PROJECT_SCHEMAS = {
    "0.3.0": "screph-project-0.3.0.schema.json",
}
_PROJECT_SCHEMA_RESOURCES = (
    "screph-project-0.2.0.schema.json",
    "screph-project-0.3.0.schema.json",
    "screph-dataset-model-relation-1.0.0.schema.json",
    "screph-cv-compute-binding-1.0.0.schema.json",
    "screph-cv-compute-binding-2.0.0.schema.json",
    "screph-cv-compute-result-1.0.0.schema.json",
    "screph-cv-compute-lifecycle-1.0.0.schema.json",
    "screph-canvas-dataset-receipt-1.0.0.schema.json",
)


@lru_cache(maxsize=None)
def canonical_project_schema_validator(
    schema_version: str = CANONICAL_PROJECT_SCHEMA_VERSION,
) -> Draft202012Validator:
    version = str(schema_version or "").strip()
    resource_name = SUPPORTED_CANONICAL_PROJECT_SCHEMAS.get(version)
    if resource_name is None:
        raise ValueError(f"Unsupported canonical project schema_version: {version!r}.")
    schema_resource = files("schemas").joinpath(resource_name)
    schema = json.loads(schema_resource.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    registry = Registry()
    for supported_resource in _PROJECT_SCHEMA_RESOURCES:
        supported_schema = json.loads(
            files("schemas").joinpath(supported_resource).read_text(encoding="utf-8")
        )
        registry = registry.with_resource(
            str(supported_schema["$id"]),
            Resource.from_contents(supported_schema),
        )
    return Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
        registry=registry,
    )


def format_project_schema_error(error: ValidationError) -> str:
    path = "$"
    for part in error.absolute_path:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{part}"
    return f"{path}: {str(error.message or error)}"


def validate_canonical_project_schema(
    payload: Mapping[str, Any],
    *,
    max_errors: int = 100,
) -> tuple[str, ...]:
    """Return deterministic, bounded schema errors without mutating payload."""

    limit = max(1, int(max_errors))
    version = str(payload.get("schema_version") or "").strip()
    if version not in SUPPORTED_CANONICAL_PROJECT_SCHEMAS:
        return (f"$.schema_version: unsupported canonical project schema {version!r}",)
    errors = sorted(
        canonical_project_schema_validator(version).iter_errors(payload),
        key=lambda error: (
            tuple(str(part) for part in error.absolute_path),
            str(error.message),
        ),
    )
    messages = [format_project_schema_error(error)[:2048] for error in errors[:limit]]
    if "camera_calibration_library" in payload and len(messages) < limit:
        from camera_calibration.application.library import CalibrationLibrary
        try:
            CalibrationLibrary.from_dict(payload["camera_calibration_library"])
        except (TypeError, ValueError, KeyError) as exc:
            messages.append(f"$.camera_calibration_library: {str(exc)[:1800]}")
    # CV delivery is an independently versioned optional project extension.
    # Validate it at the shared reader boundary, before any consumer mutates state.
    if "cv_delivery" in payload:
        validator = _cv_delivery_profile_validator()
        messages.extend(
            ("$.cv_delivery" + format_project_schema_error(error)[1:])[:2048]
            for error in validator.iter_errors(payload["cv_delivery"])
        )
    if "platform_target" in payload and len(messages) < limit:
        validator = _platform_target_validator()
        messages.extend(
            ("$.platform_target" + format_project_schema_error(error)[1:])[:2048]
            for error in validator.iter_errors(payload["platform_target"])
        )
        from mode_plugins.project_target import validate_target_state
        try:
            validate_target_state(payload["platform_target"])
        except (TypeError, ValueError, KeyError) as exc:
            messages.append(f"$.platform_target: {str(exc)[:1800]}")
    return tuple(messages[:limit])


@lru_cache(maxsize=1)
def _platform_target_validator() -> Draft202012Validator:
    schema = json.loads(files("schemas").joinpath(
        "screph-platform-target-1.0.0.schema.json"
    ).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@lru_cache(maxsize=1)
def _cv_delivery_profile_validator() -> Draft202012Validator:
    schema = json.loads(files("schemas").joinpath(
        "screph-cv-delivery-profile-1.0.0.schema.json"
    ).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


__all__ = [
    "CANONICAL_PROJECT_JSON_ROLE",
    "CANONICAL_PROJECT_SCHEMA_RESOURCE",
    "CANONICAL_PROJECT_SCHEMA_URI",
    "CANONICAL_PROJECT_SCHEMA_VERSION",
    "SUPPORTED_CANONICAL_PROJECT_SCHEMAS",
    "canonical_project_schema_validator",
    "format_project_schema_error",
    "validate_canonical_project_schema",
]
