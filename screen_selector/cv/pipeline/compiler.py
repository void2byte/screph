from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping, Tuple

from ..app_mode import parse_app_mode
from ..methods.core import registry as method_registry
from ..methods.core.contracts import CVSpatialBehavior
from .compatibility import analyze_pipeline_spec
from .compiled_values import (
    freeze_compiled_value,
    materialize_compiled_value,
)
from .models import (
    PIPELINE_SCHEMA_VERSION,
    PipelineSpec,
    StepSpec,
    pipeline_spec_semantic_digest,
)
from .registry import merge_params_with_defaults
from .result_binding import (
    CompiledResultBinding,
    compiled_payload_binding,
)
from .spec_identity import (
    CVCatalogBinding,
    CVSpecKind,
    catalog_binding_from_metadata,
)


COMPILED_LINEAR_PLAN_SCHEMA_VERSION = "0.2.0"


def _sorted_strings(values: Any) -> Tuple[str, ...]:
    return tuple(
        sorted(
            {
                str(item or "").strip()
                for item in tuple(values or ())
                if str(item or "").strip()
            }
        )
    )


def _descriptor_io_signature(descriptor: Any) -> str:
    inputs = ", ".join(
        str(getattr(port, "key", "") or "")
        for port in tuple(getattr(descriptor, "inputs", ()) or ())
        if str(getattr(port, "key", "") or "")
    ) or "none"
    outputs = ", ".join(
        str(getattr(port, "key", "") or "")
        for port in tuple(getattr(descriptor, "outputs", ()) or ())
        if str(getattr(port, "key", "") or "")
    ) or "none"
    return f"{inputs} -> {outputs}"


@dataclass(frozen=True)
class CompiledLinearOperation:
    operation_id: str
    authoring_index: int
    step_type: str
    implementation: Any = field(
        default=None,
        repr=False,
        compare=False,
    )
    canonical_params: Mapping[str, Any] = field(default_factory=dict)
    descriptor_family: str = ""
    io_signature: str = ""
    terminal_in_pipeline: bool = False
    spatial_behavior: CVSpatialBehavior = field(
        default_factory=CVSpatialBehavior
    )
    required_inputs: Tuple[str, ...] = ()
    optional_inputs: Tuple[str, ...] = ()
    outputs: Tuple[str, ...] = ()
    optional_outputs: Tuple[str, ...] = ()
    invalidated_after: Tuple[str, ...] = ()
    compatibility_warnings: Tuple[str, ...] = ()
    compatibility_adapters: Tuple[str, ...] = ()
    compatibility_notes: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "canonical_params",
            freeze_compiled_value(dict(self.canonical_params or {})),
        )
        for field_name in (
            "required_inputs",
            "optional_inputs",
            "outputs",
            "optional_outputs",
            "invalidated_after",
        ):
            object.__setattr__(
                self,
                field_name,
                _sorted_strings(getattr(self, field_name)),
            )
        for field_name in (
            "compatibility_warnings",
            "compatibility_adapters",
            "compatibility_notes",
        ):
            object.__setattr__(
                self,
                field_name,
                tuple(
                    str(item or "")
                    for item in tuple(getattr(self, field_name) or ())
                ),
            )

    @property
    def id(self) -> str:
        return self.operation_id

    @property
    def type(self) -> str:
        return self.step_type

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "authoring_index": self.authoring_index,
            "step_type": self.step_type,
            "canonical_params": materialize_compiled_value(
                self.canonical_params
            ),
            "descriptor_family": self.descriptor_family,
            "terminal_in_pipeline": self.terminal_in_pipeline,
            "spatial_behavior": self.spatial_behavior.to_dict(),
            "required_inputs": list(self.required_inputs),
            "optional_inputs": list(self.optional_inputs),
            "outputs": list(self.outputs),
            "optional_outputs": list(self.optional_outputs),
            "invalidated_after": list(self.invalidated_after),
        }


@dataclass(frozen=True)
class CompiledLinearPlan:
    compatible: bool = True
    operations: Tuple[CompiledLinearOperation, ...] = ()
    issue_code: str = ""
    issue_message: str = ""
    issue_step_ids: Tuple[str, ...] = ()
    issue_details: Mapping[str, Any] = field(default_factory=dict)
    output_operation_id: str = ""
    result_binding: CompiledResultBinding = field(
        default_factory=lambda: CompiledResultBinding("", "")
    )
    authored_step_count: int = 0
    authoring_spec_id: str = ""
    authoring_semantic_revision: int = 0
    authoring_semantic_digest: str = ""
    authored_schema_version: str = PIPELINE_SCHEMA_VERSION
    spec_kind: str = CVSpecKind.LINEAR_PIPELINE.value
    cv_mode: str = ""
    execution_family: str = "frame"
    catalog_binding: CVCatalogBinding = field(
        default_factory=CVCatalogBinding
    )
    plan_schema_version: str = COMPILED_LINEAR_PLAN_SCHEMA_VERSION
    plan_digest: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "operations", tuple(self.operations or ()))
        object.__setattr__(
            self,
            "issue_step_ids",
            tuple(str(item or "") for item in self.issue_step_ids),
        )
        object.__setattr__(
            self,
            "issue_details",
            freeze_compiled_value(dict(self.issue_details or {})),
        )
        expected_digest = compiled_linear_plan_digest(self)
        if self.plan_digest and self.plan_digest != expected_digest:
            raise ValueError(
                "Compiled linear plan digest does not match its payload."
            )
        if not self.plan_digest:
            object.__setattr__(self, "plan_digest", expected_digest)

    @property
    def plan_id(self) -> str:
        return f"linear:{self.plan_digest}"

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "plan_schema_version": self.plan_schema_version,
            "authored_schema_version": self.authored_schema_version,
            "authoring_semantic_digest": self.authoring_semantic_digest,
            "spec_kind": self.spec_kind,
            "cv_mode": self.cv_mode,
            "execution_family": self.execution_family,
            "catalog_binding": self.catalog_binding.to_dict(),
            "compatible": self.compatible,
            "issue_code": self.issue_code,
            "issue_step_ids": list(self.issue_step_ids),
            "operations": [
                operation.to_digest_payload()
                for operation in self.operations
            ],
            "output_operation_id": self.output_operation_id,
            "result_binding": self.result_binding.to_dict(),
        }


def compiled_linear_plan_digest(plan: CompiledLinearPlan) -> str:
    canonical = json.dumps(
        plan.to_digest_payload(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _compile_linear_result_binding(
    operations: tuple[CompiledLinearOperation, ...],
) -> CompiledResultBinding:
    providers: dict[
        str,
        tuple[CompiledLinearOperation, bool],
    ] = {}
    for operation in operations:
        for kind in operation.invalidated_after:
            providers.pop(str(kind or "").strip(), None)
        for kind in operation.outputs:
            normalized = str(kind or "").strip()
            if normalized:
                providers[normalized] = (operation, False)
        for kind in operation.optional_outputs:
            normalized = str(kind or "").strip()
            if normalized:
                providers[normalized] = (operation, True)
    payloads = tuple(
        compiled_payload_binding(
            channel=(
                "preview"
                if kind == "preview"
                else "result"
            ),
            sink_port=kind,
            kind=kind,
            producer_id=operation.operation_id,
            producer_port=kind,
            producer_role="method",
            optional=optional,
        )
        for kind, (operation, optional) in sorted(providers.items())
    )
    terminal_operation_id = (
        operations[-1].operation_id if operations else ""
    )
    return CompiledResultBinding(
        result_sink_id="linear_result" if operations else "",
        terminal_operation_id=terminal_operation_id,
        payloads=payloads,
    )


def compile_pipeline_spec(spec: PipelineSpec) -> CompiledLinearPlan:
    """Compile one authored linear spec into an immutable runtime snapshot."""

    cv_mode = parse_app_mode(spec.cv_mode)
    semantic_digest = pipeline_spec_semantic_digest(spec)
    reports = analyze_pipeline_spec(spec)
    enabled_steps = [
        (index, step)
        for index, step in enumerate(tuple(spec.steps or ()), start=1)
        if isinstance(step, StepSpec) and bool(step.enabled)
    ]
    terminal_ids = [
        report.step_id
        for report in reports.values()
        if report.enabled and report.terminal_violation
    ]
    unknown_ids = [
        report.step_id
        for report in reports.values()
        if report.enabled and report.unknown_step
    ]
    incompatible_reports = [
        report
        for report in reports.values()
        if (
            report.enabled
            and not report.compatible
            and not report.unknown_step
            and not report.terminal_violation
        )
    ]
    issue_code = ""
    issue_message = ""
    issue_step_ids: tuple[str, ...] = ()
    issue_details: dict[str, Any] = {}
    if terminal_ids:
        issue_code = "terminal_sequence_invalid"
        issue_message = "Pipeline contains an invalid terminal step sequence."
        issue_step_ids = tuple(terminal_ids)
    elif unknown_ids:
        issue_code = "unknown_step"
        issue_message = "Pipeline contains an unknown step type."
        issue_step_ids = tuple(unknown_ids)
    elif incompatible_reports:
        issue_code = "incompatible_step"
        issue_message = (
            "Pipeline contains a step with missing or incompatible inputs."
        )
        issue_step_ids = tuple(
            report.step_id for report in incompatible_reports
        )
        issue_details["issues"] = {
            report.step_id: list(report.issues)
            for report in incompatible_reports
        }

    normalization_issues: dict[str, list[str]] = {}
    operations: list[CompiledLinearOperation] = []
    steps_to_compile = enabled_steps if not issue_code else ()

    for authoring_index, step in steps_to_compile:
        step_id = str(step.id or "")
        step_type = str(step.type or "").strip()
        report = reports.get(step_id)
        method = method_registry.get_method_by_step_type(
            step_type,
            cv_mode=cv_mode,
        )
        descriptor = None
        io_signature = ""
        params = dict(step.params or {})
        if method is None:
            if step_id not in unknown_ids:
                unknown_ids.append(step_id)
        else:
            try:
                params = merge_params_with_defaults(
                    step_type,
                    params,
                    cv_mode=cv_mode,
                )
                descriptor = method.resolve_descriptor(params)
                io_signature = _descriptor_io_signature(descriptor)
            except Exception as exc:
                normalization_issues.setdefault(step_id, []).append(str(exc))

        operations.append(
            CompiledLinearOperation(
                operation_id=step_id,
                authoring_index=authoring_index,
                step_type=step_type,
                implementation=method,
                canonical_params=params,
                descriptor_family=str(
                    getattr(
                        getattr(descriptor, "family", ""),
                        "value",
                        getattr(descriptor, "family", ""),
                    )
                    or ""
                ),
                io_signature=io_signature,
                terminal_in_pipeline=bool(
                    getattr(descriptor, "terminal_in_pipeline", False)
                ),
                spatial_behavior=(
                    descriptor.spatial_behavior
                    if descriptor is not None
                    else CVSpatialBehavior()
                ),
                required_inputs=(
                    report.required_inputs if report is not None else ()
                ),
                optional_inputs=(
                    report.optional_inputs if report is not None else ()
                ),
                outputs=report.outputs if report is not None else (),
                optional_outputs=(
                    report.optional_outputs if report is not None else ()
                ),
                invalidated_after=(
                    report.invalidated_after if report is not None else ()
                ),
                compatibility_warnings=(
                    tuple(report.warnings or ())
                    if report is not None
                    else ()
                ),
                compatibility_adapters=(
                    tuple(report.adapters or ())
                    if report is not None
                    else ()
                ),
                compatibility_notes=(
                    tuple(report.notes or ())
                    if report is not None
                    else ()
                ),
            )
        )

    if not issue_code and unknown_ids:
        issue_code = "unknown_step"
        issue_message = "Pipeline contains an unknown step type."
        issue_step_ids = tuple(unknown_ids)
    elif not issue_code and normalization_issues:
        issue_code = "incompatible_step"
        issue_message = (
            "Pipeline contains a step with missing or incompatible inputs."
        )
        issue_step_ids = tuple(normalization_issues)
        issue_details["issues"] = {
            step_id: list(normalization_issues.get(step_id, ()))
            for step_id in issue_step_ids
        }
    if issue_step_ids:
        issue_details["step_ids"] = list(issue_step_ids)

    compiled_operations = tuple(operations)
    return CompiledLinearPlan(
        compatible=not bool(issue_code),
        operations=compiled_operations,
        issue_code=issue_code,
        issue_message=issue_message,
        issue_step_ids=issue_step_ids,
        issue_details=issue_details,
        output_operation_id=(
            operations[-1].operation_id
            if operations
            else ""
        ),
        result_binding=_compile_linear_result_binding(
            compiled_operations
        ),
        authored_step_count=len(tuple(spec.steps or ())),
        authoring_spec_id=str(spec.spec_id or ""),
        authoring_semantic_revision=int(spec.revision.semantic),
        authoring_semantic_digest=semantic_digest,
        cv_mode=cv_mode.value,
        catalog_binding=catalog_binding_from_metadata(
            spec.metadata,
            authored_semantic_digest=semantic_digest,
            authored_steps={step.id: step.params for step in spec.steps if step.enabled},
        ),
    )
