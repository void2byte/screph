"""Projection of owner-owned named CV artifacts into Sequence methods."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from screen_selector.cv.panel.context_ports import CVPanelCompiledArtifact
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
from screen_selector.cv.temporal.processors.frame_pipeline import (
    FRAME_PIPELINE_RESULT_SCHEMA,
    validate_headless_frame_plan,
)
from screen_selector.cv.temporal.contracts import (
    TemporalExecutionCapability,
)
from screen_selector.cv.temporal.provider_capability import (
    TemporalProviderCapabilityContract,
    TemporalResetSemantics,
)

from ..contracts import SequenceInputPattern
from ..profile_projection import GENERAL_SEQUENCE_PROFILE_ID


@dataclass(frozen=True, slots=True)
class SequenceNamedArtifactDescriptor:
    """Descriptor-shaped view; the artifact owner remains authoritative."""

    provider_id: str
    display_name: str
    output_kinds: tuple[str, ...]
    available: bool
    unavailable_reason: str
    requires_seed_bbox: bool
    method_id: str
    algorithm_id: str
    implementation_id: str
    output_schemas: tuple[object, ...]
    sequence_input_pattern: str
    sequence_profile_ids: tuple[str, ...]
    authored_artifact_ref: str
    compiled_plan_digest: str
    capability: TemporalProviderCapabilityContract


class SequenceNamedArtifactAdapter:
    """Use the existing artifact and recipe ports without another catalog."""

    def __init__(
        self,
        list_artifacts: Callable[[], Iterable[Any]],
        capture_compiled_artifact: Callable[
            [str],
            CVPanelCompiledArtifact,
        ],
        *,
        temporal_provider_registry: object | None = None,
    ) -> None:
        self._list_artifacts = list_artifacts
        self._capture_compiled_artifact = capture_compiled_artifact
        self._temporal_provider_registry = temporal_provider_registry

    def bind_provider_registry(self, registry: object) -> None:
        """Observe the existing owner registry after mode refresh or rollback."""
        self._temporal_provider_registry = registry

    def resolve(self, artifact_ref: str) -> CVPanelCompiledArtifact:
        snapshot = self._capture_compiled_artifact(
            str(artifact_ref or "").strip()
        )
        if not isinstance(snapshot, CVPanelCompiledArtifact):
            raise TypeError(
                "Named artifact recipe port returned an invalid snapshot."
            )
        if snapshot.artifact_ref != str(artifact_ref or "").strip():
            raise RuntimeError(
                "Named artifact recipe port returned a foreign artifact."
            )
        if snapshot.spec_kind == "linear_pipeline":
            plan = compile_pipeline_spec(deserialize_pipeline_spec_strict(snapshot.spec))
            validate_headless_frame_plan(plan)
            if plan.plan_digest != snapshot.compiled_plan_digest:
                raise RuntimeError("Named Sequence compiled-plan identity mismatch.")
        return snapshot

    def descriptors(self) -> tuple[SequenceNamedArtifactDescriptor, ...]:
        rows = []
        try:
            artifacts = tuple(self._list_artifacts() or ())
        except Exception as exc:
            return (
                SequenceNamedArtifactDescriptor(
                    provider_id="named_cv_artifacts:unavailable",
                    display_name="Named CV artifacts",
                    output_kinds=(),
                    available=False,
                    unavailable_reason=(
                        "Named CV artifact owner is unavailable: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                    requires_seed_bbox=False,
                    method_id="named_cv_artifact_unavailable",
                    algorithm_id="",
                    implementation_id="",
                    output_schemas=(),
                    sequence_input_pattern=(
                        SequenceInputPattern.INDEPENDENT_FRAME.value
                    ),
                    sequence_profile_ids=(
                        GENERAL_SEQUENCE_PROFILE_ID,
                    ),
                    authored_artifact_ref="",
                    compiled_plan_digest="",
                    capability=TemporalProviderCapabilityContract(
                        method_id="named_cv_artifact_unavailable",
                        execution_capability=(
                            TemporalExecutionCapability.STATELESS_FRAME
                        ),
                        reset_semantics=TemporalResetSemantics.STATELESS,
                        supported_gap_policies=("reset",),
                        supported_directions=("forward",),
                        supported_scopes=("offline_range",),
                        output_schemas=(),
                        ready=False,
                        issue_code="sequence_named_artifact_owner_unavailable",
                        message="Named CV artifact owner is unavailable.",
                    ),
                ),
            )
        for artifact in artifacts:
            graph = None
            graph_output_kinds: tuple[str, ...] = ()
            graph_output_schemas: tuple[object, ...] = ()
            artifact_ref = str(
                getattr(artifact, "artifact_ref", "") or ""
            ).strip()
            name = str(
                getattr(
                    artifact,
                    "artifact_name",
                    getattr(artifact, "name", ""),
                )
                or ""
            ).strip()
            spec_kind = str(
                getattr(
                    getattr(artifact, "spec_kind", None),
                    "value",
                    getattr(artifact, "spec_kind", ""),
                )
                or ""
            )
            if not artifact_ref or not name:
                continue
            try:
                compiled = self.resolve(artifact_ref)
                available = not (
                    compiled.spec_kind == "method_graph"
                    and compiled.execution_family != "temporal"
                )
                unavailable_reason = (
                    ""
                    if available
                    else (
                        "Frame method-flow artifact has no declared "
                        "Sequence execution adapter."
                    )
                )
                plan_digest = compiled.compiled_plan_digest
                execution_family = compiled.execution_family
                if (
                    compiled.spec_kind == "method_graph"
                    and execution_family == "temporal"
                ):
                    if self._temporal_provider_registry is None:
                        raise RuntimeError(
                            "Temporal provider registry is unavailable; "
                            "named graph output contract cannot be resolved."
                        )
                    from screen_selector.cv.pipeline.method_graph_ui.models import (
                        deserialize_graph_spec_strict,
                    )
                    from screen_selector.cv.temporal.graph import (
                        resolve_temporal_graph_output_contract,
                        temporal_graph_from_method_flow,
                    )

                    graph = temporal_graph_from_method_flow(
                        deserialize_graph_spec_strict(compiled.spec)
                    )
                    (
                        graph_output_kinds,
                        graph_output_schemas,
                    ) = resolve_temporal_graph_output_contract(
                        graph,
                        self._temporal_provider_registry,
                    )
                    if not graph_output_schemas:
                        raise RuntimeError(
                            "Named temporal graph has no declared output "
                            "schema."
                        )
            except Exception as exc:
                available = False
                unavailable_reason = (
                    "Named CV artifact is unavailable: "
                    f"{type(exc).__name__}: {exc}"
                )
                plan_digest = ""
                execution_family = (
                    str(
                        getattr(
                            getattr(artifact, "spec", None),
                            "execution_family",
                            "",
                        )
                        or ""
                    )
                    if spec_kind == "method_graph"
                    else "frame"
                )
            if spec_kind == "linear_pipeline":
                method_id = "named_linear_pipeline"
                input_pattern = SequenceInputPattern.INDEPENDENT_FRAME
                output_kinds = ("frame_pipeline_result",)
                output_schemas = (FRAME_PIPELINE_RESULT_SCHEMA,)
                capability = TemporalProviderCapabilityContract(
                    method_id=method_id,
                    execution_capability=(
                        TemporalExecutionCapability.STATELESS_FRAME
                    ),
                    reset_semantics=TemporalResetSemantics.STATELESS,
                    supported_gap_policies=("reset", "explicit_gap"),
                    supported_directions=("forward", "backward"),
                    supported_scopes=("offline_range",),
                    output_schemas=output_schemas,
                    ready=available,
                    issue_code=(
                        "" if available else "sequence_named_artifact_unavailable"
                    ),
                    message=("" if available else unavailable_reason),
                )
            else:
                method_id = "named_temporal_method_flow"
                input_pattern = SequenceInputPattern.STATEFUL_STREAM
                output_kinds = graph_output_kinds if available else ()
                output_schemas = graph_output_schemas if available else ()
                capability = _named_temporal_graph_capability(
                    graph,
                    self._temporal_provider_registry,
                    method_id=method_id,
                    output_schemas=output_schemas,
                    available=available,
                    unavailable_reason=unavailable_reason,
                )
            rows.append(
                SequenceNamedArtifactDescriptor(
                    provider_id=artifact_ref,
                    display_name=name,
                    output_kinds=output_kinds,
                    available=available,
                    unavailable_reason=unavailable_reason,
                    requires_seed_bbox=False,
                    method_id=method_id,
                    algorithm_id=str(
                        getattr(
                            artifact,
                            "spec_id",
                            getattr(
                                getattr(artifact, "spec", None),
                                "spec_id",
                                "",
                            ),
                        )
                        or artifact_ref
                    ),
                    implementation_id=(
                        "screph.cv.temporal.graph"
                        if execution_family == "temporal"
                        else "screph.cv.pipeline.compiled"
                    ),
                    output_schemas=output_schemas,
                    sequence_input_pattern=input_pattern.value,
                    sequence_profile_ids=(GENERAL_SEQUENCE_PROFILE_ID,),
                    authored_artifact_ref=artifact_ref,
                    compiled_plan_digest=plan_digest,
                    capability=capability,
                )
            )
        return tuple(
            sorted(
                rows,
                key=lambda item: (
                    item.display_name.casefold(),
                    item.provider_id,
                ),
            )
        )


def _named_temporal_graph_capability(
    graph,
    registry,
    *,
    method_id: str,
    output_schemas: tuple[object, ...],
    available: bool,
    unavailable_reason: str,
) -> TemporalProviderCapabilityContract:
    if not available or graph is None or registry is None:
        return TemporalProviderCapabilityContract(
            method_id=method_id,
            execution_capability=(
                TemporalExecutionCapability.STATEFUL_SEQUENCE
            ),
            reset_semantics=TemporalResetSemantics.RESET_STATE,
            supported_gap_policies=("reset",),
            supported_directions=("forward",),
            supported_scopes=("offline_range",),
            output_schemas=tuple(output_schemas),
            ready=False,
            issue_code="sequence_named_artifact_unavailable",
            message=(
                str(unavailable_reason or "").strip()
                or "Named temporal graph is unavailable."
            ),
        )
    contracts = tuple(
        registry.descriptor(node.provider_id).capability
        for node in graph.nodes
        if node.node_type != "frame_stream_input"
    )
    if not contracts:
        raise ValueError("Named temporal graph has no provider capabilities.")

    def _intersection(name: str) -> tuple[str, ...]:
        first = tuple(getattr(contracts[0], name))
        common = set(first)
        for contract in contracts[1:]:
            common.intersection_update(getattr(contract, name))
        values = tuple(item for item in first if item in common)
        if not values:
            raise ValueError(
                f"Named temporal graph has no shared {name} contract."
            )
        return values

    gaps = _intersection("supported_gap_policies")
    seeds = tuple(
        dict.fromkeys(
            seed
            for contract in contracts
            for seed in contract.required_seed_kinds
        )
    )
    return TemporalProviderCapabilityContract(
        method_id=method_id,
        execution_capability=TemporalExecutionCapability.STATEFUL_SEQUENCE,
        reset_semantics=(
            TemporalResetSemantics.FAIL_ON_GAP
            if gaps == ("fail",)
            else TemporalResetSemantics.RESET_STATE
        ),
        supported_gap_policies=gaps,
        supported_directions=_intersection("supported_directions"),
        supported_scopes=_intersection("supported_scopes"),
        required_seed_kinds=seeds,
        output_schemas=tuple(output_schemas),
    )


__all__ = [
    "SequenceNamedArtifactAdapter",
    "SequenceNamedArtifactDescriptor",
]
