"""Immutable-by-convention task and recipe registry with strict references."""

from __future__ import annotations

from .contracts import (
    DataEgress,
    RecipeDefinition,
    TaskDefinition,
)


class TaskCatalogValidationError(ValueError):
    pass


_EGRESS_RANK = {
    DataEgress.LOCAL_ONLY: 0,
    DataEgress.OPTIONAL_NETWORK: 1,
    DataEgress.REQUIRED_NETWORK: 2,
}


class TaskCatalogRegistry:
    def __init__(
        self,
        *,
        tasks: tuple[TaskDefinition, ...] = (),
        recipes: tuple[RecipeDefinition, ...] = (),
    ) -> None:
        self._tasks = _unique_by_id(tasks, "task_id", label="task")
        self._recipes = _unique_by_id(recipes, "recipe_id", label="recipe")
        self.validate()

    def tasks(self) -> tuple[TaskDefinition, ...]:
        return tuple(self._tasks[key] for key in sorted(self._tasks))

    def recipes(self) -> tuple[RecipeDefinition, ...]:
        return tuple(self._recipes[key] for key in sorted(self._recipes))

    def task(self, task_id: str) -> TaskDefinition:
        try:
            return self._tasks[str(task_id or "").strip()]
        except KeyError as exc:
            raise KeyError(f"Unknown CV catalog task: {task_id!r}.") from exc

    def recipe(self, recipe_id: str) -> RecipeDefinition:
        try:
            return self._recipes[str(recipe_id or "").strip()]
        except KeyError as exc:
            raise KeyError(f"Unknown CV catalog recipe: {recipe_id!r}.") from exc

    def recipes_for_task(self, task_id: str) -> tuple[RecipeDefinition, ...]:
        task = self.task(task_id)
        return tuple(self._recipes[recipe_id] for recipe_id in task.recipe_ids)

    def validate(self) -> None:
        issues: list[str] = []
        for task in self._tasks.values():
            missing = [
                recipe_id
                for recipe_id in task.recipe_ids
                if recipe_id not in self._recipes
            ]
            if missing:
                issues.append(
                    f"{task.task_id}: missing recipes {', '.join(missing)}"
                )
                continue
            for recipe_id in task.recipe_ids:
                recipe = self._recipes[recipe_id]
                if not set(task.cv_modes).intersection(recipe.cv_modes):
                    issues.append(
                        f"{task.task_id}/{recipe_id}: no common CV mode"
                    )
                if recipe.output_contract_id != task.output_contract_id:
                    issues.append(
                        f"{task.task_id}/{recipe_id}: output contract mismatch"
                    )
                if (
                    _EGRESS_RANK[recipe.data_egress]
                    > _EGRESS_RANK[task.data_egress_ceiling]
                ):
                    issues.append(
                        f"{task.task_id}/{recipe_id}: data egress exceeds task ceiling"
                    )
                input_kinds = {
                    item.source_kind
                    for item in task.input_slots
                    if item.required
                }
                if not input_kinds.intersection(recipe.source_kinds):
                    issues.append(
                        f"{task.task_id}/{recipe_id}: source contract mismatch"
                    )
        if issues:
            raise TaskCatalogValidationError(
                "Invalid CV task catalog: " + "; ".join(issues)
            )


def _unique_by_id(items, attr_name: str, *, label: str):
    output = {}
    for item in tuple(items):
        identity = str(getattr(item, attr_name, "") or "").strip()
        if identity in output:
            raise TaskCatalogValidationError(
                f"Duplicate {label} ID: {identity!r}."
            )
        output[identity] = item
    return output
