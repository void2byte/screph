"""Strict data-only task catalog manifest loading and canonical export."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any, Mapping

from .contracts import (
    TASK_CATALOG_SCHEMA_VERSION,
    RecipeDefinition,
    TaskDefinition,
)
from .registry import TaskCatalogRegistry


CATALOG_DOCUMENT_ROLE = "screph_cv_task_catalog"
_MAX_CATALOG_BYTES = 4 * 1024 * 1024
_MAX_STRUCTURE_DEPTH = 64
_MAX_STRUCTURE_NODES = 100_000
_FORBIDDEN_EXECUTABLE_KEYS = {
    "callable",
    "class",
    "class_name",
    "command",
    "entrypoint",
    "executable",
    "import",
    "module",
    "module_path",
    "python",
    "script",
    "shell",
}
_DOCUMENT_FIELDS = {
    "json_role",
    "schema_version",
    "tasks",
    "recipes",
}
_TASK_FIELDS = {
    "schema_version",
    "task_id",
    "task_version",
    "title",
    "summary",
    "category",
    "cv_modes",
    "input_slots",
    "output_contract_id",
    "recipe_ids",
    "default_recipe_id",
    "maturity",
    "review_policy",
    "required_capability_ids",
    "optional_capability_ids",
    "data_egress_ceiling",
    "tags",
    "documentation_ref",
}
_INPUT_SLOT_FIELDS = {
    "slot_id",
    "source_kind",
    "required",
    "cardinality",
}
_RECIPE_FIELDS = {
    "schema_version",
    "recipe_id",
    "recipe_version",
    "title",
    "kind",
    "support_state",
    "cv_modes",
    "source_kinds",
    "output_contract_id",
    "steps",
    "parameters",
    "native_ref",
    "required_capability_ids",
    "optional_capability_ids",
    "data_egress",
    "side_effects",
    "review_policy",
    "tuning_support",
    "performance_evidence",
    "quality_evidence",
}
_STEP_FIELDS = {"step_id", "step_type", "enabled", "params"}
_NATIVE_REF_FIELDS = {
    "registry_id",
    "preset_id",
    "provider_id",
    "spec_digest",
    "spec_id",
    "spec_version",
    "embedded_spec",
}


class TaskCatalogManifestError(ValueError):
    pass


def load_catalog_file(
    path: str | Path,
    *,
    required_id_prefixes: tuple[str, ...] = (),
    max_bytes: int = _MAX_CATALOG_BYTES,
) -> TaskCatalogRegistry:
    target = Path(path)
    info = target.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > max(1, int(max_bytes))
    ):
        raise TaskCatalogManifestError(
            "Task catalog must be a bounded regular JSON file."
        )
    raw = target.read_bytes()
    if len(raw) != info.st_size:
        raise TaskCatalogManifestError(
            "Task catalog changed while it was being read."
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise TaskCatalogManifestError(
            "Task catalog is not valid UTF-8 JSON."
        ) from exc
    return load_catalog_document(
        payload,
        required_id_prefixes=required_id_prefixes,
    )


def load_catalog_document(
    payload: Mapping[str, Any] | Any,
    *,
    required_id_prefixes: tuple[str, ...] = (),
) -> TaskCatalogRegistry:
    if not isinstance(payload, Mapping):
        raise TaskCatalogManifestError(
            "Task catalog document must be an object."
        )
    _reject_unknown_fields(payload, _DOCUMENT_FIELDS, path="$")
    if payload.get("json_role") != CATALOG_DOCUMENT_ROLE:
        raise TaskCatalogManifestError(
            "Task catalog document role is invalid."
        )
    if payload.get("schema_version") != TASK_CATALOG_SCHEMA_VERSION:
        raise TaskCatalogManifestError(
            "Task catalog schema version is unsupported."
        )
    _validate_structure_limits(payload)
    _reject_executable_references(payload)
    raw_tasks = payload.get("tasks")
    raw_recipes = payload.get("recipes")
    if not isinstance(raw_tasks, list) or not isinstance(raw_recipes, list):
        raise TaskCatalogManifestError(
            "Task catalog tasks and recipes must be arrays."
        )

    tasks: list[TaskDefinition] = []
    for index, raw_task in enumerate(raw_tasks):
        if not isinstance(raw_task, Mapping):
            raise TaskCatalogManifestError(
                f"Task at index {index} must be an object."
            )
        _reject_unknown_fields(
            raw_task,
            _TASK_FIELDS,
            path=f"$.tasks[{index}]",
        )
        slots = raw_task.get("input_slots")
        if not isinstance(slots, list):
            raise TaskCatalogManifestError(
                f"Task input_slots at index {index} must be an array."
            )
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                raise TaskCatalogManifestError(
                    "Task input slot must be an object."
                )
            _reject_unknown_fields(
                slot,
                _INPUT_SLOT_FIELDS,
                path=f"$.tasks[{index}].input_slots[{slot_index}]",
            )
        tasks.append(TaskDefinition.from_dict(raw_task))

    recipes: list[RecipeDefinition] = []
    for index, raw_recipe in enumerate(raw_recipes):
        if not isinstance(raw_recipe, Mapping):
            raise TaskCatalogManifestError(
                f"Recipe at index {index} must be an object."
            )
        _reject_unknown_fields(
            raw_recipe,
            _RECIPE_FIELDS,
            path=f"$.recipes[{index}]",
        )
        steps = raw_recipe.get("steps", [])
        if not isinstance(steps, list):
            raise TaskCatalogManifestError(
                f"Recipe steps at index {index} must be an array."
            )
        for step_index, step in enumerate(steps):
            if not isinstance(step, Mapping):
                raise TaskCatalogManifestError(
                    "Recipe step must be an object."
                )
            _reject_unknown_fields(
                step,
                _STEP_FIELDS,
                path=f"$.recipes[{index}].steps[{step_index}]",
            )
        native_ref = raw_recipe.get("native_ref", {})
        if not isinstance(native_ref, Mapping):
            raise TaskCatalogManifestError(
                f"Recipe native_ref at index {index} must be an object."
            )
        _reject_unknown_fields(
            native_ref,
            _NATIVE_REF_FIELDS,
            path=f"$.recipes[{index}].native_ref",
        )
        recipes.append(RecipeDefinition.from_dict(raw_recipe))

    prefixes = tuple(
        str(item or "").strip()
        for item in required_id_prefixes
        if str(item or "").strip()
    )
    if prefixes:
        for identity in (
            *(task.task_id for task in tasks),
            *(recipe.recipe_id for recipe in recipes),
        ):
            if not identity.startswith(prefixes):
                raise TaskCatalogManifestError(
                    f"Catalog ID {identity!r} is outside allowed namespaces."
                )
    return TaskCatalogRegistry(
        tasks=tuple(tasks),
        recipes=tuple(recipes),
    )


def catalog_document(
    registry: TaskCatalogRegistry,
) -> dict[str, Any]:
    return {
        "json_role": CATALOG_DOCUMENT_ROLE,
        "schema_version": TASK_CATALOG_SCHEMA_VERSION,
        "tasks": [item.to_dict() for item in registry.tasks()],
        "recipes": [item.to_dict() for item in registry.recipes()],
    }


def catalog_digest(registry: TaskCatalogRegistry) -> str:
    encoded = json.dumps(
        catalog_document(registry),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _reject_unknown_fields(
    payload: Mapping[str, Any],
    allowed: set[str],
    *,
    path: str,
) -> None:
    unknown = sorted(str(key) for key in payload if str(key) not in allowed)
    if unknown:
        raise TaskCatalogManifestError(
            f"Unknown task catalog fields at {path}: {', '.join(unknown)}."
        )


def _reject_executable_references(value: Any, *, path: str = "$") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = str(key or "").strip().lower().replace("-", "_")
            if normalized in _FORBIDDEN_EXECUTABLE_KEYS:
                raise TaskCatalogManifestError(
                    f"Executable reference is forbidden at {path}.{key}."
                )
            _reject_executable_references(
                item,
                path=f"{path}.{key}",
            )
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_executable_references(
                item,
                path=f"{path}[{index}]",
            )


def _validate_structure_limits(value: Any) -> None:
    pending = [(value, 0)]
    visited = 0
    while pending:
        current, depth = pending.pop()
        visited += 1
        if visited > _MAX_STRUCTURE_NODES:
            raise TaskCatalogManifestError(
                "Task catalog exceeds the structural node limit."
            )
        if depth > _MAX_STRUCTURE_DEPTH:
            raise TaskCatalogManifestError(
                "Task catalog exceeds the nesting limit."
            )
        if isinstance(current, Mapping):
            pending.extend(
                (item, depth + 1)
                for item in current.values()
            )
        elif isinstance(current, (list, tuple)):
            pending.extend((item, depth + 1) for item in current)


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(flag and attributes & flag)


__all__ = [
    "CATALOG_DOCUMENT_ROLE",
    "TaskCatalogManifestError",
    "catalog_digest",
    "catalog_document",
    "load_catalog_document",
    "load_catalog_file",
]
