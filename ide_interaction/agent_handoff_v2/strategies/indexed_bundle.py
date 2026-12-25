"""Production projection preserving publisher startup/on-demand decisions."""

from __future__ import annotations

from .base import DEFAULT_STARTUP_DOCUMENTS, ProjectionPlan, resource_plan


class IndexedBundleStrategy:
    strategy_id = "indexed_bundle"
    version = "1.1.0"
    prompt_style = "indexed_navigation"
    startup_documents = DEFAULT_STARTUP_DOCUMENTS

    def plan(self, *, task, resources) -> ProjectionPlan:
        del task
        return resource_plan(
            strategy_id=self.strategy_id,
            version=self.version,
            resources=resources,
            availability_for=lambda item: item.availability,
            prompt_style=self.prompt_style,
        )
