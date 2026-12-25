"""Exact validation helpers for accepted learning-foundation contracts.

This registry is separate from the current Selector 0.3 production reader. It
validates Change set A contract fixtures without introducing a dual runtime
project reader before the v1 cutover.
"""

from __future__ import annotations

from copy import deepcopy
import json
from functools import lru_cache
from importlib.resources import files
from typing import Any, Mapping

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource


CONTRACT_FORMAT_CHECKER = FormatChecker()


@CONTRACT_FORMAT_CHECKER.checks(
    "screph-artifact-ref-v1",
    raises=ValueError,
)
def _is_screph_artifact_ref(value: object) -> bool:
    # Lazy import avoids a package-initialization cycle: project_core contracts
    # depend on this registry, while the public parser itself belongs to core.
    from project_core.paths import validate_artifact_ref

    validate_artifact_ref(value)
    return True

CONTRACT_SCHEMA_RESOURCES = (
    "screph-contract-defs-1.0.0.schema.json",
    "screph-geometry-1.0.0.schema.json",
    "screph-project-1.0.0.schema.json",
    "screph-project-actor-1.0.0.schema.json",
    "screph-dataset-annotation-1.0.0.schema.json",
    "screph-dataset-annotation-head-1.0.0.schema.json",
    "screph-dataset-catalog-1.0.0.schema.json",
    "screph-dataset-version-1.0.0.schema.json",
    "screph-dataset-model-relation-1.0.0.schema.json",
    "screph-dataset-model-relation-index-1.0.0.schema.json",
    "screph-experiment-catalog-1.0.0.schema.json",
    "screph-experiment-spec-1.0.0.schema.json",
    "screph-experiment-run-command-1.0.0.schema.json",
    "screph-experiment-run-event-2.0.0.schema.json",
    "screph-model-application-profile-1.0.0.schema.json",
    "screph-promoted-model-registration-1.0.0.schema.json",
    "screph-image-model-deployment-1.0.0.schema.json",
    "screph-image-model-deployment-index-1.0.0.schema.json",
    "screph-image-model-delivery-index-1.0.0.schema.json",
    "screph-model-asset-ownership-1.0.0.schema.json",
    "screph-promoted-model-export-2.0.0.schema.json",
)


@lru_cache(maxsize=None)
def _load_contract_schema(resource_name: str) -> dict[str, Any]:
    normalized = str(resource_name or "").strip()
    if normalized not in CONTRACT_SCHEMA_RESOURCES:
        raise ValueError(f"Unsupported contract schema resource: {normalized!r}")
    payload = json.loads(
        files("schemas").joinpath(normalized).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(payload)
    return payload


def load_contract_schema(resource_name: str) -> dict[str, Any]:
    """Return an isolated schema value; callers cannot mutate registry authority."""

    return deepcopy(_load_contract_schema(resource_name))


@lru_cache(maxsize=1)
def contract_schema_registry() -> Registry:
    registry = Registry()
    for resource_name in CONTRACT_SCHEMA_RESOURCES:
        schema = _load_contract_schema(resource_name)
        registry = registry.with_resource(
            str(schema["$id"]),
            Resource.from_contents(schema),
        )
    return registry


@lru_cache(maxsize=None)
def contract_schema_validator(resource_name: str) -> Draft202012Validator:
    return Draft202012Validator(
        _load_contract_schema(resource_name),
        format_checker=CONTRACT_FORMAT_CHECKER,
        registry=contract_schema_registry(),
    )


def format_contract_schema_error(error: ValidationError) -> str:
    path = "$"
    for part in error.absolute_path:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return f"{path}: {str(error.message or error)}"


def contract_schema_errors(
    resource_name: str,
    payload: Mapping[str, Any],
    *,
    max_errors: int = 100,
) -> tuple[str, ...]:
    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    limit = max(1, int(max_errors))
    errors = sorted(
        contract_schema_validator(resource_name).iter_errors(payload),
        key=lambda error: (
            tuple(str(part) for part in error.absolute_path),
            str(error.message),
        ),
    )
    return tuple(
        format_contract_schema_error(error)[:2048] for error in errors[:limit]
    )


__all__ = [
    "CONTRACT_SCHEMA_RESOURCES",
    "CONTRACT_FORMAT_CHECKER",
    "contract_schema_errors",
    "contract_schema_registry",
    "contract_schema_validator",
    "format_contract_schema_error",
    "load_contract_schema",
]
