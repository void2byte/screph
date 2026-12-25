"""Finite processor composition shared by GUI and saved replay programs."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from project_core.serialization import thaw_json_value

from .graph import TemporalGraphProcessor, temporal_graph_from_method_flow

TEMPORAL_GRAPH_PROVIDER_ID = "__configured_temporal_graph__"


def resolve_named_artifact_processor(
    *,
    provider_id: str,
    execution_definition: dict,
    compiled_plan_digest: str,
    provider_registry,
    scope: str,
):
    """Rebuild only the immutable owner-captured spec and verify its plan."""

    kind = str(execution_definition.get("kind") or "")
    if kind not in {
        "named_linear_pipeline",
        "named_temporal_method_flow",
    }:
        raise ValueError("Unsupported named Sequence artifact kind.")
    artifact_ref = str(
        execution_definition.get("artifact_ref") or ""
    ).strip()
    if not artifact_ref or artifact_ref != str(provider_id or "").strip():
        raise ValueError(
            "Named Sequence artifact provider identity mismatch."
        )
    raw_spec = execution_definition.get("spec")
    if not isinstance(raw_spec, Mapping):
        raise ValueError("Named Sequence artifact spec is missing.")
    # Qt job requests freeze nested mappings and lists before crossing threads.
    # Decode an independent JSON value without mutating that captured contract.
    raw_spec = thaw_json_value(raw_spec)
    canonical = json.dumps(
        raw_spec,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    artifact_digest = hashlib.sha256(
        canonical.encode("utf-8")
    ).hexdigest()
    if (
        artifact_digest
        != str(execution_definition.get("artifact_digest") or "")
        or not artifact_ref.endswith(f":{artifact_digest}")
    ):
        raise ValueError("Named Sequence artifact payload digest mismatch.")
    declared_plan_digest = str(
        execution_definition.get("compiled_plan_digest") or ""
    )
    if (
        not compiled_plan_digest
        or declared_plan_digest != compiled_plan_digest
    ):
        raise ValueError("Named Sequence compiled-plan identity mismatch.")

    if kind == "named_linear_pipeline":
        from screen_selector.cv.pipeline.compiler import (
            compile_pipeline_spec,
        )
        from screen_selector.cv.pipeline.models import (
            deserialize_pipeline_spec_strict,
            pipeline_spec_semantic_digest,
        )
        from screen_selector.cv.temporal.processors.frame_pipeline import (
            FramePipelineTemporalProcessor,
        )

        spec = deserialize_pipeline_spec_strict(raw_spec)
        plan = compile_pipeline_spec(spec)
        actual_schema = str(plan.plan_schema_version or "")
        actual_digest = str(plan.plan_digest or "")
        semantic_digest = pipeline_spec_semantic_digest(spec)
        if not plan.compatible or not plan.operations:
            raise ValueError(
                "Named linear Sequence artifact is not executable."
            )
        processor = FramePipelineTemporalProcessor(
            spec,
            processor_id=provider_id,
        )
    else:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            deserialize_graph_spec_strict,
            graph_spec_semantic_digest,
        )
        from screen_selector.cv.temporal.graph import (
            temporal_graph_plan_digest,
            temporal_graph_plan_payload,
        )

        spec = deserialize_graph_spec_strict(raw_spec)
        if str(spec.execution_family or "") != "temporal":
            raise ValueError(
                "Named frame graph has no Sequence execution adapter."
            )
        temporal_plan = temporal_graph_from_method_flow(spec)
        plan_payload = temporal_graph_plan_payload(temporal_plan)
        actual_schema = str(plan_payload.get("schema_version") or "")
        actual_digest = temporal_graph_plan_digest(temporal_plan)
        semantic_digest = graph_spec_semantic_digest(spec)
        processor = TemporalGraphProcessor(
            temporal_plan,
            provider_registry,
            scope=scope,
            processor_id=provider_id,
        )
    if (
        actual_digest != declared_plan_digest
        or actual_schema
        != str(
            execution_definition.get(
                "compiled_plan_schema_version"
            )
            or ""
        )
        or semantic_digest
        != str(execution_definition.get("semantic_digest") or "")
        or str(getattr(spec, "spec_id", "") or "")
        != str(execution_definition.get("spec_id") or "")
    ):
        raise ValueError(
            "Named Sequence artifact compiler identity mismatch."
        )
    return processor


@dataclass(frozen=True)
class ResolvedTemporalProcessor:
    processor: object
    execution_definition: dict
    gap_policy: str
    capability_plan: dict


def resolve_temporal_processor(*, provider_id, execution_definition, compiled_plan_digest,
                               provider_registry, scope, params, gap_policy, direction,
                               graph_spec=None, capability_plan=None):
    definition = thaw_json_value(execution_definition or {})
    capability = thaw_json_value(capability_plan or {})
    kind = str(definition.get("kind") or "")
    if kind.startswith("named_"):
        processor = resolve_named_artifact_processor(
            provider_id=provider_id, execution_definition=definition,
            compiled_plan_digest=compiled_plan_digest,
            provider_registry=provider_registry, scope=scope,
        )
    elif provider_id == TEMPORAL_GRAPH_PROVIDER_ID or kind == "temporal_method_flow":
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            deserialize_graph_spec_strict, serialize_graph_spec,
        )
        graph = graph_spec
        if graph is None:
            raw = definition.get("graph")
            if not isinstance(raw, dict):
                raise ValueError("Configured temporal method graph is unavailable.")
            graph = deserialize_graph_spec_strict(raw)
        processor = TemporalGraphProcessor(
            temporal_graph_from_method_flow(graph), provider_registry, scope=scope,
        )
        definition = {**definition, "kind": "temporal_method_flow",
                      "graph": serialize_graph_spec(graph)}
    else:
        if kind not in {"", "provider", "provider_default", "temporal_provider"}:
            raise ValueError("Unsupported temporal execution definition kind.")
        descriptor = provider_registry.descriptor(provider_id)
        gap_policy = str(gap_policy or descriptor.capability.default_gap_policy)
        descriptor.capability.validate_request(
            params=dict(params), gap_policy=gap_policy, direction=direction, scope=scope,
        )
        processor = provider_registry.create(provider_id)
        capability["provider_contract"] = descriptor.capability.to_dict()
    if not gap_policy:
        raise ValueError("Temporal execution requires an explicit provider-owned gap policy.")
    return ResolvedTemporalProcessor(processor, definition, gap_policy, capability)
