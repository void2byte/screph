"""Catalog provenance attached to existing native CV authoring specs."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBinding,
    CVCatalogBindingState,
    build_catalog_binding_identity,
    new_spec_id,
)

from .contracts import RecipeDefinition, TaskDefinition


def attach_catalog_provenance(
    spec: Any,
    *,
    task: TaskDefinition,
    recipe: RecipeDefinition,
    spec_semantic_digest: str,
    native_ref: Mapping[str, Any] | None = None,
    parameter_values: Mapping[str, Any] | None = None,
) -> Any:
    """Attach lineage only; the native spec remains the execution authority."""

    # Native registry IDs identify templates; every editable draft has its own
    # document identity. Step IDs are local to that document and stay stable.
    spec.spec_id = new_spec_id(spec.spec_kind)
    source_contract = [item.to_dict() for item in task.input_slots]
    task_digest = task.digest
    recipe_digest = recipe.digest
    binding = CVCatalogBinding(
        state=CVCatalogBindingState.RESOLVED,
        identity=build_catalog_binding_identity(
            task_id=task.task_id,
            task_version=task.task_version,
            recipe_id=recipe.recipe_id,
            recipe_version=recipe.recipe_version,
            recipe_digest=recipe_digest,
        ),
        issues=(),
    )
    metadata = dict(getattr(spec, "metadata", {}) or {})
    metadata.update(
        {
            "task_catalog": {
                "schema_version": task.schema_version,
                "task_id": task.task_id,
                "task_version": task.task_version,
                "task_digest": task_digest,
                "recipe_id": recipe.recipe_id,
                "recipe_version": recipe.recipe_version,
                "recipe_digest": recipe_digest,
                "parameter_values": dict(parameter_values or {}),
                "parameter_values_digest": _canonical_digest(dict(parameter_values or {})),
                "parameter_targets": {
                    control.key: [binding.to_dict() for binding in control.bindings]
                    for control in recipe.parameters
                },
                "catalog_entry_digest": _canonical_digest(
                    {
                        "task_digest": task_digest,
                        "recipe_digest": recipe_digest,
                    }
                ),
                "source_contract": source_contract,
                "source_contract_digest": _canonical_digest(
                    source_contract
                ),
                "output_contract_id": task.output_contract_id,
                "spec_kind": str(
                    getattr(
                        getattr(spec, "spec_kind", ""),
                        "value",
                        getattr(spec, "spec_kind", ""),
                    )
                    or ""
                ),
                "spec_semantic_digest": str(
                    spec_semantic_digest or ""
                ).strip(),
                "native_ref": dict(native_ref or {}),
            },
            "catalog_binding": binding.to_dict(),
        }
    )
    spec.metadata = metadata
    return spec


def _canonical_digest(value: Any) -> str:
    normalized = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


__all__ = ["attach_catalog_provenance"]
