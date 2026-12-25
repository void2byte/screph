"""Strict comparison of pre-plugin recordings with freshly admitted recipes.

Only the known unrestricted General admission annotation can be projected.
The full remaining canonical graph must reproduce the pinned archive digest.
This never changes the live recipe, its receipt, or the recorded model inputs.
"""
from copy import deepcopy

from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph


def verify_archive_hash(candidate, expected_hash):
    graph = CVExecutionRecipeGraph.from_dict(candidate)
    if graph.recipe_hash == expected_hash:
        return None
    annotation = graph.execution_settings.get("processing_extension")
    expected = {"mode": "general", "context": "default", "api_version": 1}
    if (graph.cv_mode != "general" or annotation != expected
            or type(annotation.get("api_version")) is not int):
        raise ValueError("Full recipe differs beyond the known General admission annotation")
    from mode_plugins.catalog import get_registry
    from mode_plugins.api import ProcessingPolicy
    registry = get_registry()
    spec = registry.resolve("general", "default")
    if (spec.id != "screph.general" or spec.api_version != 1
            or registry.policy("general", "default") != ProcessingPolicy()):
        raise ValueError("General admission policy is no longer unrestricted")
    comparison = deepcopy(candidate)
    del comparison["execution_settings"]["processing_extension"]
    if CVExecutionRecipeGraph.from_dict(comparison).recipe_hash != expected_hash:
        raise ValueError("Full recipe computation differs from the pinned archive")
    return {"projection": "general_default_v1_admission_annotation",
            "annotation": dict(annotation), "archive_hash_verified": expected_hash}
