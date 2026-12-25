"""Lazy public exports for shared Temporal CV contracts and services."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "TemporalBudgetCode": (".contracts", "TemporalBudgetCode"),
    "TemporalExecutionCapability": (
        ".contracts",
        "TemporalExecutionCapability",
    ),
    "TemporalExecutionContext": (".contracts", "TemporalExecutionContext"),
    "TemporalObservation": (".contracts", "TemporalObservation"),
    "TemporalProjectBinding": (".contracts", "TemporalProjectBinding"),
    "TemporalRangeBudget": (".contracts", "TemporalRangeBudget"),
    "TemporalRunBudgetExceeded": (
        ".contracts",
        "TemporalRunBudgetExceeded",
    ),
    "TemporalRunIssue": (".contracts", "TemporalRunIssue"),
    "TemporalRunOutcome": (".contracts", "TemporalRunOutcome"),
    "TemporalRunSpec": (".contracts", "TemporalRunSpec"),
    "TemporalRunStatus": (".contracts", "TemporalRunStatus"),
    "SequentialTemporalRunner": (".runner", "SequentialTemporalRunner"),
    "TemporalCancellationToken": (".runner", "TemporalCancellationToken"),
    "TemporalGraphEdge": (".graph", "TemporalGraphEdge"),
    "TemporalGraphNode": (".graph", "TemporalGraphNode"),
    "TemporalGraphProcessor": (".graph", "TemporalGraphProcessor"),
    "TemporalGraphSpec": (".graph", "TemporalGraphSpec"),
    "TemporalGraphValidationIssue": (
        ".graph",
        "TemporalGraphValidationIssue",
    ),
    "TemporalPortKind": (".graph", "TemporalPortKind"),
    "temporal_graph_plan_digest": (".graph", "temporal_graph_plan_digest"),
    "temporal_graph_plan_payload": (".graph", "temporal_graph_plan_payload"),
    "temporal_graph_from_method_flow": (
        ".graph",
        "temporal_graph_from_method_flow",
    ),
    "resolve_temporal_graph_output_contract": (
        ".graph",
        "resolve_temporal_graph_output_contract",
    ),
    "validate_temporal_graph": (".graph", "validate_temporal_graph"),
    "AssociatedTrackObservation": (
        ".association",
        "AssociatedTrackObservation",
    ),
    "Detection": (".association", "Detection"),
    "DetectionFrame": (".association", "DetectionFrame"),
    "TemporalAssociationBackendRegistry": (
        ".association",
        "TemporalAssociationBackendRegistry",
    ),
    "build_association_backend_registry": (
        ".association",
        "build_association_backend_registry",
    ),
    "TEMPORAL_CODEGEN_IR_SCHEMA": (
        ".execution_recipe",
        "TEMPORAL_CODEGEN_IR_SCHEMA",
    ),
    "TEMPORAL_EXECUTION_RECIPE_SCHEMA": (
        ".execution_recipe",
        "TEMPORAL_EXECUTION_RECIPE_SCHEMA",
    ),
    "build_temporal_execution_recipe": (
        ".execution_recipe",
        "build_temporal_execution_recipe",
    ),
    "temporal_recipe_to_codegen_ir": (
        ".execution_recipe",
        "temporal_recipe_to_codegen_ir",
    ),
    "validate_temporal_execution_recipe": (
        ".execution_recipe",
        "validate_temporal_execution_recipe",
    ),
    "ProjectBoundTemporalRunQueryService": (
        ".project_query",
        "ProjectBoundTemporalRunQueryService",
    ),
    "TemporalProjectScopeError": (
        ".project_query",
        "TemporalProjectScopeError",
    ),
    "TemporalEventContract": (".output_schema", "TemporalEventContract"),
    "TemporalEventInterval": (".output_schema", "TemporalEventInterval"),
    "TemporalOutputAlignment": (
        ".output_schema",
        "TemporalOutputAlignment",
    ),
    "TemporalOutputField": (".output_schema", "TemporalOutputField"),
    "TemporalOutputSchema": (".output_schema", "TemporalOutputSchema"),
    "TemporalPose3DContract": (
        ".output_schema",
        "TemporalPose3DContract",
    ),
    "TemporalPresentationKind": (
        ".output_schema",
        "TemporalPresentationKind",
    ),
    "TemporalTransform2DContract": (
        ".output_schema",
        "TemporalTransform2DContract",
    ),
    "TemporalValueKind": (".output_schema", "TemporalValueKind"),
    "project_temporal_event_intervals": (
        ".output_schema",
        "project_temporal_event_intervals",
    ),
    "TemporalProviderCapabilityContract": (
        ".provider_capability",
        "TemporalProviderCapabilityContract",
    ),
    "TemporalProviderCapabilityUnavailable": (
        ".provider_capability",
        "TemporalProviderCapabilityUnavailable",
    ),
    "TemporalResetSemantics": (
        ".provider_capability",
        "TemporalResetSemantics",
    ),
    "TemporalSeedKind": (".provider_capability", "TemporalSeedKind"),
    "CAMERA_POSE_SE3_SCHEMA": (".pose", "CAMERA_POSE_SE3_SCHEMA"),
    "CameraPoseSE3": (".pose", "CameraPoseSE3"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
