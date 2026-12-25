"""Application service for browsing, readiness, and native draft creation."""

from __future__ import annotations
from typing import Any, Mapping

from .contracts import RecipeKind
from .native_adapters import (
    compile_native_recipe,
    create_native_draft as create_native_recipe_draft,
)
from .readiness import (
    CapabilitySnapshotReader,
    CatalogReadiness,
    evaluate_readiness,
)
from .registry import TaskCatalogRegistry


class TaskCatalogService:
    def __init__(
        self,
        registry: TaskCatalogRegistry,
        *,
        capability_reader: CapabilitySnapshotReader | None = None,
        base_registry: TaskCatalogRegistry | None = None,
        user_store=None,
        installed_user_catalogs=(),
        catalog_warnings=(),
    ) -> None:
        self.registry = registry
        self.capability_reader = capability_reader
        self.base_registry = base_registry or registry
        self.user_store = user_store
        self.installed_user_catalogs = tuple(installed_user_catalogs)
        self.catalog_warnings = tuple(catalog_warnings)

    def tasks(self):
        return self.registry.tasks()

    def recipes_for_task(self, task_id: str):
        return self.registry.recipes_for_task(task_id)

    def parameters_for_draft(self, draft) -> dict:
        """Restore common settings only if they still reproduce the native spec."""
        from screen_selector.cv.pipeline.models import PipelineSpec, pipeline_spec_semantic_digest
        from screen_selector.cv.pipeline.method_graph_ui.models import graph_spec_semantic_digest
        from screen_selector.cv.pipeline.spec_identity import catalog_provenance_from_metadata
        metadata = dict(getattr(draft, "metadata", {}) or {}).get("task_catalog", {})
        if not isinstance(metadata, dict):
            raise ValueError("Invalid task recipe metadata.")
        task_id, recipe_id = metadata.get("task_id"), metadata.get("recipe_id")
        task = self.registry.task(task_id)
        recipe = self.registry.recipe(recipe_id)
        if (metadata.get("recipe_digest") != recipe.digest
                or metadata.get("task_digest") != task.digest
                or metadata.get("recipe_version") != recipe.recipe_version
                or metadata.get("task_version") != task.task_version):
            raise ValueError("The task recipe definition has changed.")
        expected = self.create_native_draft(
            task_id, recipe_id=recipe_id, cv_mode=draft.cv_mode,
            parameter_values=metadata.get("parameter_values", {}),
        )
        if type(expected) is not type(draft):
            raise ValueError("The task recipe kind has changed.")
        digest = pipeline_spec_semantic_digest if isinstance(draft, PipelineSpec) else graph_spec_semantic_digest
        if digest(expected) != digest(draft):
            raise ValueError("The steps were edited independently of the common settings.")
        steps = draft.steps if isinstance(draft, PipelineSpec) else draft.nodes
        catalog_provenance_from_metadata(
            draft.metadata, authored_semantic_digest=digest(draft),
            authored_steps={step.id: step.params for step in steps if step.enabled},
        )
        return dict(expected.metadata["task_catalog"]["parameter_values"])

    def install_user_catalog(self, path):
        if self.user_store is None:
            raise RuntimeError("User task catalog storage is not configured.")
        installed = self.user_store.install(path)
        self.reload_user_catalogs()
        return installed

    def remove_user_catalog(self, digest: str) -> bool:
        if self.user_store is None:
            raise RuntimeError("User task catalog storage is not configured.")
        removed = self.user_store.remove(digest)
        self.reload_user_catalogs()
        return removed

    def reload_user_catalogs(self) -> None:
        if self.user_store is None:
            return
        snapshot = self.user_store.load_merged(self.base_registry)
        self.registry = snapshot.registry
        self.installed_user_catalogs = snapshot.installed
        self.catalog_warnings = snapshot.warnings

    def user_catalog_digest_for_task(self, task_id: str) -> str:
        normalized = str(task_id or "").strip()
        for catalog in self.installed_user_catalogs:
            if normalized in catalog.task_ids:
                return catalog.digest
        return ""

    def readiness(
        self,
        task_id: str,
        recipe_id: str | None = None,
    ) -> CatalogReadiness:
        task = self.registry.task(task_id)
        selected_id = recipe_id or task.default_recipe_id
        if selected_id not in task.recipe_ids:
            raise ValueError(
                f"Recipe {selected_id!r} is not linked to task {task_id!r}."
            )
        recipe = self.registry.recipe(selected_id)
        return evaluate_readiness(task, recipe, self.capability_reader)

    def create_native_draft(
        self,
        task_id: str,
        *,
        recipe_id: str | None = None,
        cv_mode: str | None = None,
        require_runnable: bool = False,
        parameter_values: Mapping[str, Any] | None = None,
    ):
        task = self.registry.task(task_id)
        selected_id = recipe_id or task.default_recipe_id
        if selected_id not in task.recipe_ids:
            raise ValueError(
                f"Recipe {selected_id!r} is not linked to task {task_id!r}."
            )
        recipe = self.registry.recipe(selected_id)
        if require_runnable:
            readiness = evaluate_readiness(
                task,
                recipe,
                self.capability_reader,
            )
            if not readiness.runnable:
                raise RuntimeError(
                    f"Recipe {selected_id!r} is not runnable: "
                    f"{readiness.state.value}."
                )
        return create_native_recipe_draft(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )

    def create_pipeline_draft(
        self,
        task_id: str,
        *,
        recipe_id: str | None = None,
        cv_mode: str | None = None,
        require_runnable: bool = False,
        parameter_values: Mapping[str, Any] | None = None,
    ):
        task = self.registry.task(task_id)
        selected_id = recipe_id or task.default_recipe_id
        if selected_id not in task.recipe_ids:
            raise ValueError(
                f"Recipe {selected_id!r} is not linked to task {task_id!r}."
            )
        recipe = self.registry.recipe(selected_id)
        if recipe.kind is not RecipeKind.LINEAR_PIPELINE:
            raise NotImplementedError(
                f"Recipe {selected_id!r} is not a linear pipeline."
            )
        return self.create_native_draft(
            task_id,
            recipe_id=selected_id,
            cv_mode=cv_mode,
            require_runnable=require_runnable,
            parameter_values=parameter_values,
        )

    def compile_native_plan(
        self,
        task_id: str,
        *,
        recipe_id: str | None = None,
        cv_mode: str | None = None,
        require_runnable: bool = False,
        parameter_values: Mapping[str, Any] | None = None,
    ):
        task = self.registry.task(task_id)
        selected_id = recipe_id or task.default_recipe_id
        if selected_id not in task.recipe_ids:
            raise ValueError(
                f"Recipe {selected_id!r} is not linked to task {task_id!r}."
            )
        recipe = self.registry.recipe(selected_id)
        if require_runnable:
            readiness = evaluate_readiness(
                task,
                recipe,
                self.capability_reader,
            )
            if not readiness.runnable:
                raise RuntimeError(
                    f"Recipe {selected_id!r} is not runnable: "
                    f"{readiness.state.value}."
                )
        return compile_native_recipe(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )

    def compile_pipeline_plan(
        self,
        task_id: str,
        *,
        recipe_id: str | None = None,
        cv_mode: str | None = None,
        require_runnable: bool = False,
        parameter_values: Mapping[str, Any] | None = None,
    ):
        task = self.registry.task(task_id)
        selected_id = recipe_id or task.default_recipe_id
        if selected_id not in task.recipe_ids:
            raise ValueError(
                f"Recipe {selected_id!r} is not linked to task {task_id!r}."
            )
        recipe = self.registry.recipe(selected_id)
        if recipe.kind is not RecipeKind.LINEAR_PIPELINE:
            raise NotImplementedError(
                f"Recipe {selected_id!r} is not a linear pipeline."
            )
        return self.compile_native_plan(
            task_id,
            recipe_id=selected_id,
            cv_mode=cv_mode,
            require_runnable=require_runnable,
            parameter_values=parameter_values,
        )
