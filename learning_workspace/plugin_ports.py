"""Plugin lease composition over the shared Learning dataset owner service."""

from .dataset_workflow import LearningDatasetWorkflow


def build_plugin_services(owner) -> dict:
    return {"learning.workspace": lambda require_active: LearningDatasetWorkflow(
        owner, require_active=require_active)}


__all__ = ["build_plugin_services"]
