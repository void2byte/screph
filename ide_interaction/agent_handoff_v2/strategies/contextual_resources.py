"""Task-focused projection: instructions start eagerly, evidence stays on demand."""

from __future__ import annotations

from .base import DEFAULT_STARTUP_DOCUMENTS, ProjectionPlan, resource_plan


class ContextualResourcesStrategy:
    strategy_id = "contextual_resources"
    version = "1.1.0"
    prompt_style = "task_context_first"
    startup_documents = DEFAULT_STARTUP_DOCUMENTS

    def plan(self, *, task, resources) -> ProjectionPlan:
        guide_ids = set(task.target.get("guide_resource_ids") or ())
        return resource_plan(
            strategy_id=self.strategy_id,
            version=self.version,
            resources=resources,
            availability_for=lambda item: (
                "startup"
                if item.resource_id in guide_ids
                or (
                    item.necessity == "required"
                    and item.kind != "image"
                )
                else "on_demand"
            ),
            prompt_style=self.prompt_style,
        )
