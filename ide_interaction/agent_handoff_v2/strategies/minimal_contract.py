"""Minimum viable v2 projection used to measure the actual baseline."""

from __future__ import annotations

from .base import DEFAULT_STARTUP_DOCUMENTS, ProjectionPlan, resource_plan


class MinimalContractStrategy:
    strategy_id = "minimal_contract"
    version = "1.1.0"
    prompt_style = "minimum_contract"
    startup_documents = DEFAULT_STARTUP_DOCUMENTS

    def plan(self, *, task, resources) -> ProjectionPlan:
        del task
        return resource_plan(
            strategy_id=self.strategy_id,
            version=self.version,
            resources=resources,
            availability_for=lambda item: (
                "startup"
                if item.necessity == "required" and item.kind != "image"
                else "on_demand"
            ),
            prompt_style=self.prompt_style,
        )
