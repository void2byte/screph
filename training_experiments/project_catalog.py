"""Closed experiments.catalog v1 validation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from project_core import CanonicalJsonError, canonical_json_bytes
from schemas.contract_validation import contract_schema_errors

EXPERIMENT_CATALOG_SCHEMA_RESOURCE = "screph-experiment-catalog-1.0.0.schema.json"
EXPERIMENT_CATALOG_SCHEMA_URI = (
    "https://screph.local/schemas/screph-experiment-catalog-1.0.0.schema.json"
)


class ExperimentCatalogError(ValueError):
    pass


def experiment_catalog_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    try:
        canonical_json_bytes(dict(payload))
    except (CanonicalJsonError, TypeError, ValueError) as error:
        return (f"$: not Screph Canonical JSON V1: {error}",)
    errors = list(contract_schema_errors(EXPERIMENT_CATALOG_SCHEMA_RESOURCE, payload))
    if errors:
        return tuple(errors)

    revision = int(payload["revision"])
    parent_ref = payload["parent_catalog_ref"]
    parent_digest = payload["parent_catalog_digest"]
    if (parent_ref is None) != (parent_digest is None):
        errors.append(
            "$.parent_catalog_ref/$.parent_catalog_digest: both must be null or set"
        )
    if revision == 1 and parent_ref is not None:
        errors.append("$.parent_catalog_ref: revision 1 must not have a parent")
    if revision > 1 and parent_ref is None:
        errors.append("$.parent_catalog_ref: revision >1 requires a parent")

    _require_sorted_unique(payload["runs"], "run_id", "$.runs", errors)
    _require_sorted_unique(
        payload["evaluations"],
        "evaluation_id",
        "$.evaluations",
        errors,
    )
    _require_sorted_unique(payload["models"], "model_id", "$.models", errors)
    active = tuple(payload["active_models"])
    tasks = tuple(str(item["task_ref"]) for item in active)
    if tasks != tuple(sorted(tasks)) or len(tasks) != len(set(tasks)):
        errors.append("$.active_models: task_ref values must be sorted and unique")
    models = {
        str(item["model_id"]): str(item["task_ref"]) for item in payload["models"]
    }
    for index, item in enumerate(active):
        if models.get(str(item["model_id"])) != str(item["task_ref"]):
            errors.append(
                f"$.active_models[{index}]: active model must exist for the same task"
            )
    for index, item in enumerate(payload["evaluations"]):
        if (item["result_ref"] is None) != (item["result_digest"] is None):
            errors.append(
                f"$.evaluations[{index}]: result ref and digest must be paired"
            )
        if item["state"] == "completed" and item["result_ref"] is None:
            errors.append(
                f"$.evaluations[{index}]: completed evaluation requires a result"
            )
        if item["state"] == "prepared" and item["result_ref"] is not None:
            errors.append(
                f"$.evaluations[{index}]: prepared evaluation cannot contain a result"
            )
    return tuple(errors)


def require_valid_experiment_catalog(payload: Mapping[str, Any]) -> None:
    errors = experiment_catalog_errors(payload)
    if errors:
        raise ExperimentCatalogError("; ".join(errors))


def _require_sorted_unique(
    items: object,
    field: str,
    path: str,
    errors: list[str],
) -> None:
    values = tuple(str(item[field]) for item in items)
    if values != tuple(sorted(values)) or len(values) != len(set(values)):
        errors.append(f"{path}: {field} values must be sorted and unique")


__all__ = [
    "EXPERIMENT_CATALOG_SCHEMA_RESOURCE",
    "EXPERIMENT_CATALOG_SCHEMA_URI",
    "ExperimentCatalogError",
    "experiment_catalog_errors",
    "require_valid_experiment_catalog",
]
