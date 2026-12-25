"""Exact application outputs required by delivered domain integrations."""

from __future__ import annotations

from collections.abc import Iterable

from .adapters import DeliveryResource


def required_output_paths(resources: Iterable[DeliveryResource]) -> tuple[str, ...]:
    # The model owner also emits this index for opt-out reconciliation. Both
    # creation and cleanup must update the same narrowly allowed manifest.
    if any(item.semantic_role == "ml_model_deployment_index" for item in resources):
        return ("screph-model-assets.json",)
    return ()
