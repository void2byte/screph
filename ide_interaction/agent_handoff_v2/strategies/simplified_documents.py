"""Task plus post-save project projection; full generation stays on demand."""

from __future__ import annotations

from .base import ProjectionPlan, resource_plan


AGENT_DOCUMENT_SEMANTIC_ROLE = "agent_document_projection"


class SimplifiedDocumentsStrategy:
    strategy_id = "simplified_documents"
    version = "1.1.0"
    prompt_style = "simplified_document_first"
    startup_documents = ("task.json", "transport.json")

    def plan(self, *, task, resources) -> ProjectionPlan:
        guide_ids = set(task.target.get("guide_resource_ids") or ())
        return resource_plan(
            strategy_id=self.strategy_id,
            version=self.version,
            resources=resources,
            availability_for=lambda item: (
                "startup"
                if item.resource_id in guide_ids
                or item.semantic_role == AGENT_DOCUMENT_SEMANTIC_ROLE
                or (item.necessity == "required" and item.kind != "image")
                else "on_demand"
            ),
            prompt_style=self.prompt_style,
            startup_documents=self.startup_documents,
        )
