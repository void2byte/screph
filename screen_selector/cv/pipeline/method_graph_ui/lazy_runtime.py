from __future__ import annotations

from ..trace_preview_budget import PreviewEntries, PreviewTrace, TracePreviewBudget

from typing import Any, Dict, Optional, Tuple
import time
from runtime.job_interruption import JobCancelled

from ...methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVIssue,
    CVResult,
    CVResultStatus,
    is_problem_status,
)
from ...methods.core.spatial import FRAME_SOURCE_IDENTITY_DATA_KEY
from ...industrial.runtime_resources import strip_runtime_resources
from ..compiled_values import materialize_compiled_value
from ..result_binding import (
    build_compiled_result_outcome,
)
from ...utils import get_logger
from ..engine import (
    _finalize_pipeline_frame,
    _get_effective_img,
    _publish_runtime_output_selection,
)
from .graph_runtime import (
    _append_runtime_trace,
    _build_contours_preview_qimage,
    _build_edge_payload_entry,
    _build_method_frame,
    _build_port_payloads,
    _build_preview_from_payload,
    _frame_coherence_mismatch,
    _frame_generation_state,
    _frame_source_identity,
    _get_port_value_from_frame,
    _merge_image_values,
    _merge_mask_values,
    _node_role,
    _payload_has_visible_result,
    _resolve_method_execution_mode,
    _set_edge_state,
    _analyze_method_flow_runtime_with_plan,
)
from .catalog import graph_spec_cv_mode
from .reference_inputs import REFERENCE_IMAGE_PORTS
from .control_contracts import CONDITIONAL_KINDS, PREDICATE_KINDS, evaluate_predicate
from .data_operation_contracts import DATA_OPERATIONS, evaluate_data_operation
from .composition_contracts import COMPOSITION_NODES
from .composition_runtime import CompositionFailure, GraphBudget, GraphBudgetExceeded, GraphInvocation, execute_composition
from ...programmable.values import CVValuePayload
from .compiler import (
    CompiledGraphEdge,
    CompiledGraphNode,
    CompiledGraphPlan,
    compile_graph_spec,
)
from .models import (
    GraphNodeRole,
    GraphSpec,
    graph_spec_semantic_digest,
)
from screph_process.messages import translate

logger = get_logger(__name__)


def _build_empty_result_output_error(
    *,
    result_sink,
    trace: list[dict[str, Any]],
    runtime,
    payload: Dict[str, Any] | None = None,
) -> str:
    sink_keys = sorted(
        str(key)
        for key, value in dict(payload or {}).items()
        if value is not None
    )
    if runtime.ordered_method_node_ids:
        return (
            translate(
                "CVMessages",
                "Processing graph produced no visible result. Подключите видимый выход "
                "операции к узлу «Выход результата».",
            )
        )
    return (
        translate(
            "CVMessages",
            "Processing graph did not execute any operation nodes. Добавьте и подключите "
            "хотя бы один узел операции между «Входным изображением» и «Выходом "
            "результата».",
        )
    )


def _build_empty_visible_result_frame(
    base_frame: CVFrame,
    metrics: Dict[str, Any],
    trace: list[dict[str, Any]],
    *,
    error_message: str,
) -> CVFrame:
    final_frame = CVFrame()
    final_frame.metrics = dict(metrics or {})
    final_frame.metrics["error"] = (
        str(error_message or "").strip()
        or "Processing graph produced no visible result."
    )
    warnings = list(final_frame.metrics.get("warnings", []) or [])
    if error_message and error_message not in warnings:
        warnings.append(error_message)
    final_frame.metrics["warnings"] = warnings
    final_frame.metrics["method_flow_no_visible_result"] = True
    metrics["method_flow_no_visible_result"] = True
    issue = CVIssue(
        final_frame.metrics["error"],
        status=CVResultStatus.USER_CONFIG_ERROR,
        code="method_flow_no_visible_result",
        source="advanced_method_flow",
    )
    final_frame.add_issue(issue)
    final_frame.metrics.setdefault("cv_issues", []).append(issue.to_data())
    final_frame.artifacts = dict(base_frame.artifacts or {})
    final_frame.prompt = dict(base_frame.prompt or {})
    final_frame.artifacts["method_flow_edge_payloads"] = []
    return _finalize_pipeline_frame(final_frame, final_frame.metrics, trace)


def run_lazy_method_flow_on_frame_traced(
    frame: CVFrame,
    spec: GraphSpec,
    *,
    panel=None,
    compiled_plan: CompiledGraphPlan | None = None,
    checkpoint=None,
    python_executable: str | None = None,
    invocation: GraphInvocation | None = None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    plan = compiled_plan or compile_graph_spec(spec)
    if compiled_plan is not None and (
        plan.authoring_spec_id != str(spec.spec_id or "")
        or plan.authoring_semantic_revision != int(spec.revision.semantic)
        or plan.authoring_semantic_digest
        != graph_spec_semantic_digest(spec)
        or plan.cv_mode != graph_spec_cv_mode(spec).value
        or plan.execution_family
        != str(spec.execution_family or "frame")
    ):
        raise ValueError(
            "Compiled graph plan does not match the supplied GraphSpec."
        )
    runtime = _analyze_method_flow_runtime_with_plan(
        spec,
        plan,
        frame=frame,
    )
    result = frame.clone()
    result.metrics = dict(result.metrics or {})
    result.metrics.update(
        {
            "compiled_plan_schema_version": plan.plan_schema_version,
            "compiled_plan_digest": plan.plan_digest,
            "compiled_authoring_semantic_digest": (
                plan.authoring_semantic_digest
            ),
        }
    )
    if not runtime.executable:
        result.metrics.update(
            {
                "error": "Processing graph is not executable yet.",
                "issues": list(runtime.issues or []),
                "warnings": list(runtime.warnings or []),
                "runtime": "advanced_method_flow",
                "method_flow_execution": "lazy",
            }
        )
        result.add_issue(
            CVIssue(
                "Processing graph is not executable yet.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="method_flow_not_executable",
                source="advanced_method_flow",
                details={"issues": list(runtime.issues or [])},
            )
        )
        result.metrics["compiled_result_binding"] = (
            plan.result_binding.to_dict()
        )
        result.metrics["compiled_result_outcome"] = (
            build_compiled_result_outcome(
                plan.result_binding,
                overall_status=CVResultStatus.USER_CONFIG_ERROR.value,
            )
        )
        result.metrics = result.metrics_with_status()
        return result, []

    nodes_by_id = {
        str(node.node_id or ""): node
        for node in plan.nodes
    }
    incoming_edges: Dict[str, list[CompiledGraphEdge]] = {
        node_id: []
        for node_id in nodes_by_id
    }
    for edge in plan.edges:
        incoming_edges.setdefault(
            str(edge.target_node_id or ""),
            [],
        ).append(edge)
    node_outputs: Dict[str, Dict[str, Any]] = {}
    node_output_frames: Dict[str, Dict[str, CVFrame]] = {}
    node_frames: Dict[str, CVFrame] = {}
    input_value_frames: Dict[tuple[str, str], CVFrame] = {}
    node_output_states: Dict[str, Dict[str, Any]] = {}
    node_result_statuses: Dict[str, str] = {}
    sink_payloads: Dict[str, Dict[str, Any]] = {}
    def _node_payloads(node, outputs, values, *, reference_image=None):
        frames = (node_output_frames.get(node.id, {}) if outputs else
                  {port.key: input_value_frames.get((node.id, port.key)) for port in node.inputs})
        return _build_port_payloads(node.outputs if outputs else node.inputs, values, frames=frames, reference_image=reference_image)

    preview_budget = invocation.budget.previews if invocation is not None else TracePreviewBudget()
    composition_budget = invocation.budget if invocation is not None else GraphBudget(previews=preview_budget)
    edge_payloads: Dict[str, dict[str, Any]] = PreviewEntries(preview_budget)
    metrics: Dict[str, Any] = dict(frame.metrics or {})
    metrics.pop("pipeline_source_identity", None)
    source_identity = dict(frame.data or {}).get(
        FRAME_SOURCE_IDENTITY_DATA_KEY
    )
    if isinstance(source_identity, dict):
        metrics["pipeline_source_identity"] = dict(source_identity)
    else:
        normalized_source_identity = _frame_source_identity(frame)
        if normalized_source_identity:
            metrics["pipeline_source_identity"] = dict(
                normalized_source_identity
            )
    metrics.update(
        {
            "compiled_plan_schema_version": plan.plan_schema_version,
            "compiled_plan_digest": plan.plan_digest,
            "compiled_authoring_semantic_digest": (
                plan.authoring_semantic_digest
            ),
        }
    )
    metrics.setdefault("pipeline_steps", [])
    metrics["runtime"] = "advanced_method_flow"
    metrics["method_flow_execution"] = "lazy"
    if runtime.warnings:
        metrics.setdefault("warnings", []).extend(list(runtime.warnings))
    trace: list[dict[str, Any]] = PreviewTrace(preview_budget)
    base_frame = frame.clone()
    if base_frame.base_image is None:
        base_frame.base_image = base_frame.working_image

    executing_nodes: set[str] = set()
    def _incoming_port_edges(
        node_id: str,
        target_key: str,
    ) -> list[CompiledGraphEdge]:
        return [
            edge
            for edge in incoming_edges.get(str(node_id or ""), [])
            if str(edge.target_port_key or "") == str(target_key or "")
        ]

    def _record_node_output_state(
        node_id: str,
        *,
        state: str,
        active: bool = True,
        reason: str = "",
        branch: str = "",
    ) -> None:
        node_output_states[str(node_id or "")] = {
            "state": str(state or "").strip(),
            "active": bool(active),
            "reason": str(reason or ""),
            "branch": str(branch or ""),
        }

    def _input_frame_for(
        node: CompiledGraphNode,
        *port_keys: str,
    ) -> CVFrame | None:
        node_id = str(getattr(node, "id", "") or "")
        for port_key in port_keys:
            frame_value = input_value_frames.get((node_id, str(port_key or "")))
            if frame_value is not None:
                return frame_value
        return None

    def _sink_payload_frame(
        node: CompiledGraphNode,
        payload: Dict[str, Any],
    ) -> CVFrame | None:
        for port_key in (
            "mask",
            "contours",
            "detections",
            "elements",
            "text",
            "image",
            "preview",
            "values",
        ):
            if dict(payload or {}).get(port_key) is not None:
                frame_value = _input_frame_for(node, port_key)
                if frame_value is not None:
                    return frame_value
        return None

    def _evaluate_edge(
        edge: CompiledGraphEdge,
        *,
        state: str = "",
        active: bool | None = None,
        branch: str = "",
        reason: str = "",
    ) -> Any:
        source_node_id = str(edge.source_node_id or "")
        source_port_key = str(edge.source_port_key or "")
        source_map = _execute_node(source_node_id)
        value = source_map.get(source_port_key)
        source_frame = node_output_frames.get(source_node_id, {}).get(source_port_key)
        input_frame_key = (
            str(edge.target_node_id or ""),
            str(edge.target_port_key or ""),
        )
        if source_frame is not None:
            input_value_frames[input_frame_key] = source_frame
        else:
            input_value_frames.pop(input_frame_key, None)
        entry = _build_edge_payload_entry(
            edge,
            nodes_by_id=nodes_by_id,
            value=value,
            frame=source_frame,
            reference_image=(
                source_frame.working_image
                if source_frame is not None
                and source_frame.working_image is not None
                else (
                    source_frame.base_image
                    if source_frame is not None
                    else None
                )
            ),
        )
        source_state = dict(node_output_states.get(source_node_id) or {})
        resolved_state = str(state or source_state.get("state") or "carried").strip()
        resolved_branch = str(branch or source_state.get("branch") or "").strip()
        resolved_reason = str(reason or source_state.get("reason") or "").strip()
        resolved_active = active
        # Presentation roles (condition/selected/sink) cannot conceal failure.
        if source_state.get("state") == "error":
            resolved_state = "error"
            resolved_active = False
            resolved_reason = str(source_state.get("reason") or "Input producer failed.")
            value = None
        if resolved_state == "carried" and value is None:
            resolved_state = "missing"
            if not resolved_reason:
                resolved_reason = "Payload is empty."
            if resolved_active is None:
                resolved_active = False
        if resolved_active is None:
            resolved_active = value is not None
            if resolved_state in {"rejected", "inactive", "error"}:
                resolved_active = False
        edge_payloads[str(edge.id or "")] = entry
        _set_edge_state(
            edge_payloads,
            edge,
            nodes_by_id=nodes_by_id,
            node_outputs=node_outputs,
            state=resolved_state,
            active=resolved_active,
            branch=resolved_branch,
            reason=resolved_reason,
        )
        return value

    def _resolve_connected_inputs(node: CompiledGraphNode) -> Dict[str, Any]:
        values: Dict[str, Any] = {}
        for port in (node.inputs or ()):
            port_key = str(getattr(port, "key", "") or "")
            port_edges = _incoming_port_edges(str(node.id or ""), port_key)
            if not port_edges:
                continue
            if bool(getattr(port, "multi_input", False)):
                resolved_values = [_evaluate_edge(edge) for edge in port_edges]
                values[port_key] = [value for value in resolved_values if value is not None]
                continue
            selected_value = None
            for edge in port_edges:
                selected_value = _evaluate_edge(edge)
                if selected_value is not None:
                    break
            values[port_key] = selected_value
        return values

    def _execute_source_node(node: CompiledGraphNode) -> Dict[str, Any]:
        node_type = str(node.node_type or "")
        if invocation is not None and node.id in invocation.sources:
            bound = invocation.sources[node.id]
            outputs = {key: value for key, (value, _frame) in bound.items()}
            node_outputs[node.id] = outputs
            node_output_frames[node.id] = {key: frame for key, (_value, frame) in bound.items()}
            _record_node_output_state(node.id, state="carried", reason="Declared nested input.")
            _append_runtime_trace(trace, node, trace_role="source", family="source", runtime_badge="INPUT",
                                  output_payloads=_node_payloads(node, True, outputs), runtime_state="source")
            return outputs
        if node_type == "graph_input":
            return _reject_control(node, {}, translate(
                "CVMessages",
                "Этот вход доступен только при вызове вложенной схемы.",
            ), code="method_flow_unbound_graph_input")
        if node_type == "source_image":
            output_map = {"image": base_frame.working_image}
            node_outputs[node.id] = output_map
            node_output_frames[node.id] = {"image": base_frame}
            _record_node_output_state(
                node.id,
                state="carried",
                active=output_map.get("image") is not None,
                reason="Base image is available for downstream nodes.",
            )
            _append_runtime_trace(
                trace,
                node,
                trace_role="source",
                family="source",
                runtime_summary="Base image is available for downstream nodes.",
                runtime_badge="IMAGE",
                output_payloads=_node_payloads(node, True, output_map),
                runtime_state="source",
            )
            return output_map

        if node_type == "source_point_prompt":
            point_prompt = base_frame.get_point_prompt()
            output_map = {"point": point_prompt}
            node_outputs[node.id] = output_map
            node_output_frames[node.id] = (
                {"point": base_frame} if point_prompt is not None else {}
            )
            _record_node_output_state(
                node.id,
                state="carried",
                active=point_prompt is not None,
                reason="Point prompt source evaluated.",
            )
            summary = "Point prompt is not attached."
            badge = "NO-POINT"
            debug = {"point_prompt": None}
            if point_prompt is not None:
                summary = f"Point prompt at ({point_prompt.x}, {point_prompt.y})."
                badge = "POINT"
                debug = {"point_prompt": (int(point_prompt.x), int(point_prompt.y))}
            _append_runtime_trace(
                trace,
                node,
                trace_role="source",
                family="source",
                runtime_summary=summary,
                runtime_badge=badge,
                debug=debug,
                output_payloads=_node_payloads(node, True, output_map),
                runtime_state="source",
                state_reason="" if point_prompt is not None else "Point prompt is not attached.",
            )
            return output_map

        if node_type == "const_bool":
            value = bool(node.params.get("value", False))
            output_map = {"value": value}
            node_outputs[node.id] = output_map
            node_output_frames[node.id] = {"value": base_frame}
            _record_node_output_state(
                node.id,
                state="carried",
                active=True,
                reason="Boolean constant source evaluated.",
            )
            _append_runtime_trace(
                trace,
                node,
                trace_role="source",
                family="source",
                runtime_summary=f"Boolean constant is {value}.",
                runtime_badge="TRUE" if value else "FALSE",
                debug={"value": value},
                output_payloads=_node_payloads(node, True, output_map),
                runtime_state="source",
            )
            return output_map

        output_map: Dict[str, Any] = {}
        node_outputs[node.id] = output_map
        node_output_frames[node.id] = {}
        _record_node_output_state(
            node.id,
            state="carried",
            active=False,
            reason="Source node produced no runtime payloads.",
        )
        _append_runtime_trace(
            trace,
            node,
            trace_role="source",
            family="source",
            runtime_summary="Source node produced no runtime payloads.",
            output_payloads=_node_payloads(node, True, output_map),
            runtime_state="source",
        )
        return output_map

    def _execute_utility_node(node: CompiledGraphNode) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        output_map: Dict[str, Any] = {}
        output_frames: Dict[str, CVFrame] = {}
        for output_port in (node.outputs or ()):
            replacement_key = str(output_port.key or "")
            if replacement_key.endswith("_out"):
                source_key = replacement_key[:-4] + "_in"
                value = input_values.get(source_key)
                if value is None:
                    source_key = replacement_key[:-4]
                    value = input_values.get(source_key)
            else:
                source_key = replacement_key
                value = input_values.get(replacement_key)
            output_map[replacement_key] = value
            source_frame = _input_frame_for(node, source_key)
            if value is not None and source_frame is not None:
                output_frames[replacement_key] = source_frame
        node_outputs[node.id] = output_map
        node_output_frames[node.id] = output_frames
        active = any(value is not None for value in output_map.values())
        _record_node_output_state(
            node.id,
            state="forwarded",
            active=active,
            reason="Utility node forwarded this payload.",
        )
        _append_runtime_trace(
            trace,
            node,
            trace_role="utility",
            family="utility",
            runtime_summary="Utility node forwarded runtime payloads.",
            runtime_badge="PASS",
            input_payloads=_node_payloads(node, False, input_values),
            output_payloads=_node_payloads(node, True, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state="forwarded",
        )
        return output_map

    def _reject_control(node, inputs, message, *, code="method_flow_condition_invalid", debug=None, status=CVResultStatus.USER_CONFIG_ERROR):
        issue = CVIssue(
            message, status=status, code=code,
            source=str(node.node_type), details={"node_id": str(node.id)},
        )
        metrics.setdefault("warnings", []).append(message)
        metrics.setdefault("issues", []).append(message)
        metrics.setdefault("cv_issues", []).append(issue.to_data())
        node_outputs[node.id] = {}
        node_output_frames[node.id] = {}
        _record_node_output_state(node.id, state="error", active=False, reason=message)
        _append_runtime_trace(
            trace, node, trace_role="control", family="control", runtime_summary=message,
            runtime_badge="ERROR", warnings=[message],
            debug={"status": issue.normalized_status().value, "issues": [issue.to_data()], **(debug or {})},
            input_payloads=_node_payloads(node, False, inputs),
            output_payloads=_node_payloads(node, True, {}),
            runtime_state="error", state_reason=message,
        )
        return {}

    def _execute_predicate_node(node: CompiledGraphNode) -> Dict[str, Any]:
        if node.node_type == "logic_boolean" and node.params.get("operator") == "not":
            edges = _incoming_port_edges(node.id, "a")
            inputs = {"a": _evaluate_edge(edges[0]) if edges else None}
        else:
            inputs = _resolve_connected_inputs(node)
        try:
            decision, observed = evaluate_predicate(node.node_type, node.params, inputs)
            outputs = {"condition": decision, "values": CVValuePayload(observed)}
        except (ValueError, TypeError) as exc:
            return _reject_control(node, inputs, f"{node.title}: {exc}")
        node_outputs[node.id] = outputs
        input_frame = _input_frame_for(node, *inputs)
        output_frame = input_frame.apply_result(CVResult(values=outputs["values"], replace_derived_payloads=True)) if input_frame is not None else None
        node_output_frames[node.id] = {key: output_frame for key in outputs} if output_frame is not None else {}
        if output_frame is not None:
            node_frames[node.id] = output_frame
        _record_node_output_state(node.id, state="executed", reason="CV result condition evaluated.")
        _append_runtime_trace(
            trace, node, trace_role="control", family="control",
            runtime_summary=f"Condition is {decision}; observed value is available on the Values output.",
            runtime_badge="TRUE" if decision else "FALSE",
            debug={"condition": decision, "operator": node.params.get("operator")},
            input_payloads=_node_payloads(node, False, inputs),
            output_payloads=_node_payloads(node, True, outputs), runtime_state="executed",
        )
        return outputs

    def _execute_data_operation(node: CompiledGraphNode) -> Dict[str, Any]:
        inputs = _resolve_connected_inputs(node)
        if node.node_type != "extract_value":
            mismatch = _frame_coherence_mismatch({key: _input_frame_for(node, key) for key in inputs})
            if mismatch is not None:
                return _reject_control(node, inputs,
                    f"{node.title}: inputs have incompatible coordinates or sources. Align both inputs before this operation.",
                    code="method_flow_data_operation_incoherent", debug={"coherence_mismatch": mismatch})
        try:
            outputs = evaluate_data_operation(node.node_type, node.params, inputs)
        except (ValueError, TypeError) as exc:
            return _reject_control(node, inputs, f"{node.title}: {exc}", code="method_flow_data_operation_invalid")
        input_frame = _input_frame_for(node, *inputs)
        output_frame = input_frame.apply_result(CVResult(**outputs, replace_derived_payloads=True)) if input_frame is not None else None
        node_outputs[node.id] = outputs
        node_output_frames[node.id] = {key: output_frame for key in outputs} if output_frame is not None else {}
        if output_frame is not None:
            node_frames[node.id] = output_frame
        _record_node_output_state(node.id, state="executed", reason="Explicit CV data operation completed.")
        _append_runtime_trace(trace, node, trace_role="control", family="control",
            runtime_summary=str(dict(node.params)), runtime_badge="DATA" if node.node_type == "extract_value" else "COMBINE",
            debug={"operation": node.node_type, "parameters": dict(node.params)},
            input_payloads=_node_payloads(node, False, inputs), output_payloads=_node_payloads(node, True, outputs),
            qimg=_build_preview_from_payload(outputs), runtime_state="executed")
        return outputs

    def _execute_composition(node):
        inputs = _resolve_connected_inputs(node)
        input_frames = {key: _input_frame_for(node, key) for key in inputs}
        try:
            composed = execute_composition(node.node_type, node.params, inputs, input_frames, panel=panel,
                checkpoint=checkpoint, python_executable=python_executable, invocation=invocation, budget=composition_budget)
        except GraphBudgetExceeded as exc:
            if invocation is not None:
                raise
            return _reject_control(node, inputs, f"{node.title}: {exc}", code="method_flow_composition_budget", status=CVResultStatus.RUNTIME_ERROR)
        except (ValueError, TypeError) as exc:
            outputs = _reject_control(node, inputs, f"{node.title}: {exc}", code="method_flow_composition_invalid",
                status=exc.status if isinstance(exc, CompositionFailure) else CVResultStatus.USER_CONFIG_ERROR)
            if isinstance(exc, CompositionFailure):
                trace[-1]["nested_runs"] = exc.runs
                trace[-1]["nested_runs_omitted"] = exc.omitted
            return outputs
        node_outputs[node.id] = composed.outputs
        node_output_frames[node.id] = composed.frames
        node_frames[node.id] = next(iter(composed.frames.values()), base_frame)
        _record_node_output_state(node.id, state="executed", reason=composed.stop_reason)
        _append_runtime_trace(trace, node, trace_role="control", family="composition",
            runtime_summary=composed.stop_reason, runtime_badge="ROI" if node.node_type == "roi_map" else "SCHEME",
            debug={"stop_reason": composed.stop_reason, "definition_id": node.params["definition"]["id"],
                   "definition_revision": node.params["definition"]["revision"], "definition_digest": node.params["definition"]["digest"]},
            input_payloads=_node_payloads(node, False, inputs), output_payloads=_node_payloads(node, True, composed.outputs),
            qimg=_build_preview_from_payload(composed.outputs), runtime_state="executed")
        trace[-1]["nested_runs"] = composed.runs
        trace[-1]["nested_runs_omitted"] = composed.omitted
        return composed.outputs

    def _execute_if_node(node: CompiledGraphNode) -> Dict[str, Any]:
        node_type = str(node.node_type or "")
        condition_edges = _incoming_port_edges(str(node.id or ""), "condition")
        condition_value = (
            _evaluate_edge(condition_edges[0])
            if condition_edges
            else None
        )
        if type(condition_value) is not bool:
            return _reject_control(
                node, {"condition": condition_value},
                f"{node.title}: condition is absent, failed or is not a boolean. Neither data branch was evaluated.",
            )
        condition = condition_value
        _set_edge_state(
            edge_payloads, condition_edges[0], nodes_by_id=nodes_by_id,
            node_outputs=node_outputs, state="condition", active=True,
            reason="Validated boolean condition.",
        )
        output_key = CONDITIONAL_KINDS[node_type]
        selected_port = f"true_{output_key}" if condition else f"false_{output_key}"
        fallback_port = f"false_{output_key}" if condition else f"true_{output_key}"

        selected_value = None
        selected_edges = _incoming_port_edges(str(node.id or ""), selected_port)
        if selected_edges:
            selected_value = _evaluate_edge(
                selected_edges[0],
                state="selected",
                active=None,
                branch="true" if condition else "false",
                reason="Selected branch for control node output.",
            )

        fallback_edges = _incoming_port_edges(str(node.id or ""), fallback_port)
        used_ports = {selected_port}
        for port_key in (f"true_{output_key}", f"false_{output_key}"):
            if port_key in used_ports:
                continue
            for edge in _incoming_port_edges(str(node.id or ""), port_key):
                _set_edge_state(
                    edge_payloads,
                    edge,
                    nodes_by_id=nodes_by_id,
                    node_outputs=node_outputs,
                    state="rejected",
                    active=False,
                    branch="true" if "true" in port_key else "false",
                    reason="Branch was not selected by control node.",
                )

        if selected_value is None:
            return _reject_control(
                node, {"condition": condition, selected_port: selected_value},
                f"{node.title}: Selected branch produced no payload or is not connected. Opposite branch was not used automatically.",
                code="method_flow_selected_branch_unavailable",
                debug={"condition": condition, "selected_branch": "true" if condition else "false",
                       "used_fallback": False, "selected_branch_missing": True,
                       "alternate_branch_connected": bool(fallback_edges)},
            )
        output_value = selected_value
        output_map = {output_key: output_value}
        node_outputs[node.id] = output_map
        selected_frame = _input_frame_for(node, selected_port)
        node_output_frames[node.id] = (
            {output_key: selected_frame}
            if selected_frame is not None
            else {}
        )
        selected_branch = "true" if condition else "false"
        runtime_summary = f"Condition {condition} selected the {selected_branch} {output_key} branch."
        debug = {
            "condition": condition,
            "selected_branch": selected_branch,
            "used_fallback": False,
            "selected_branch_missing": False,
            "alternate_branch_connected": bool(fallback_edges),
        }
        _record_node_output_state(
            node.id,
            state="selected",
            active=True,
            reason="Selected control output.",
            branch=selected_branch,
        )
        output_mask = output_map.get("mask")
        try:
            mask_cov = float((output_mask > 0).mean()) if output_mask is not None else None
        except Exception as exc:
            logger.debug(
                "Method-flow runtime: failed to compute mask coverage for control node %s",
                str(getattr(node, "id", "") or ""),
                exc_info=exc,
            )
            mask_cov = None
        _append_runtime_trace(
            trace,
            node,
            trace_role="control",
            family="control",
            mask_cov=mask_cov,
            runtime_summary=runtime_summary,
            runtime_badge=selected_branch.upper(),
            debug=debug,
            input_payloads=_node_payloads(node, False,
                {
                    "condition": condition_value,
                    selected_port: selected_value,
                },
            ),
            output_payloads=_node_payloads(node, True, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state="selected",
        )
        return output_map

    def _execute_merge_node(node: CompiledGraphNode) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        output_map: Dict[str, Any] = {}
        runtime_summary = ""
        debug: dict[str, Any] = {}
        merge_ports = (
            ("image_a", "image_b")
            if str(node.node_type or "") == "merge_image"
            else ("mask_a", "mask_b")
        )

        def _reject_merge_input(
            issue: CVIssue,
            *,
            debug: dict[str, Any],
        ) -> Dict[str, Any]:
            message = issue.message
            metrics.setdefault("warnings", []).append(message)
            metrics.setdefault("issues", []).append(message)
            metrics.setdefault("cv_issues", []).append(issue.to_data())
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=message,
            )
            _append_runtime_trace(
                trace,
                node,
                trace_role="control",
                family="control",
                runtime_summary=message,
                runtime_badge="ERROR",
                warnings=[message],
                debug={
                    "status": issue.normalized_status().value,
                    "issues": [issue.to_data()],
                    **debug,
                },
                input_payloads=_node_payloads(node, False, input_values),
                output_payloads=_node_payloads(node, True, {}),
                runtime_state="error",
                state_reason=message,
            )
            return {}

        error_input_ports = sorted(
            {
                port_key
                for port_key in merge_ports
                for edge in _incoming_port_edges(str(node.id or ""), port_key)
                if str(
                    dict(edge_payloads.get(str(edge.id or "")) or {}).get(
                        "state"
                    )
                    or ""
                )
                == "error"
            }
        )
        if error_input_ports:
            return _reject_merge_input(
                CVIssue(
                    f"{node.title} was not executed because an input branch "
                    "ended with an error.",
                    status=CVResultStatus.RUNTIME_ERROR,
                    code="method_flow_merge_input_error",
                    source=str(getattr(node, "node_type", "") or ""),
                    details={
                        "node_id": str(getattr(node, "id", "") or ""),
                        "error_input_ports": error_input_ports,
                    },
                ),
                debug={"error_input_ports": error_input_ports},
            )

        coherence_mismatch = _frame_coherence_mismatch(
            {
                port_key: _input_frame_for(node, port_key)
                for port_key in merge_ports
                if input_values.get(port_key) is not None
            }
        )
        if coherence_mismatch is not None:
            message = (
                f"{node.title} was not executed because input payloads "
                f"have incompatible {coherence_mismatch['kind']}."
            )
            issue = CVIssue(
                message,
                status=CVResultStatus.RUNTIME_ERROR,
                code="method_flow_incoherent_merge_input",
                source=str(getattr(node, "node_type", "") or ""),
                details={
                    "node_id": str(getattr(node, "id", "") or ""),
                    **coherence_mismatch,
                },
            )
            return _reject_merge_input(
                issue,
                debug={"coherence_mismatch": coherence_mismatch},
            )
        if str(node.node_type or "") == "merge_image":
            merged, merge_failure = _merge_image_values(
                input_values.get("image_a"),
                input_values.get("image_b"),
            )
            if merge_failure:
                return _reject_merge_input(
                    CVIssue(
                        f"{node.title} could not merge image branches.",
                        status=CVResultStatus.RUNTIME_ERROR,
                        code="method_flow_merge_payload_incompatible",
                        source=str(getattr(node, "node_type", "") or ""),
                        details={
                            "node_id": str(getattr(node, "id", "") or ""),
                            "payload_kind": "image",
                            "reason": merge_failure,
                        },
                    ),
                    debug={"merge_failure": merge_failure},
                )
            merge_policy = "average_blend"
            if input_values.get("image_a") is None and input_values.get("image_b") is not None:
                merge_policy = "branch_b_only"
            elif input_values.get("image_b") is None and input_values.get("image_a") is not None:
                merge_policy = "branch_a_only"
            output_map["image"] = merged
            runtime_summary = f"Image branches merged via {merge_policy}."
            debug = {"merge_policy": merge_policy}
            output_frame = (
                _input_frame_for(node, "image_b")
                if merge_policy == "branch_b_only"
                else _input_frame_for(node, "image_a")
            )
        else:
            merged, merge_failure = _merge_mask_values(
                input_values.get("mask_a"),
                input_values.get("mask_b"),
            )
            if merge_failure:
                return _reject_merge_input(
                    CVIssue(
                        f"{node.title} could not merge mask branches.",
                        status=CVResultStatus.RUNTIME_ERROR,
                        code="method_flow_merge_payload_incompatible",
                        source=str(getattr(node, "node_type", "") or ""),
                        details={
                            "node_id": str(getattr(node, "id", "") or ""),
                            "payload_kind": "mask",
                            "reason": merge_failure,
                        },
                    ),
                    debug={"merge_failure": merge_failure},
                )
            merge_policy = "union_max"
            if input_values.get("mask_a") is None and input_values.get("mask_b") is not None:
                merge_policy = "branch_b_only"
            elif input_values.get("mask_b") is None and input_values.get("mask_a") is not None:
                merge_policy = "branch_a_only"
            output_map["mask"] = merged
            runtime_summary = f"Mask branches merged via {merge_policy}."
            debug = {"merge_policy": merge_policy}
            output_frame = (
                _input_frame_for(node, "mask_b")
                if merge_policy == "branch_b_only"
                else _input_frame_for(node, "mask_a")
            )
        node_outputs[node.id] = output_map
        output_key = "image" if str(node.node_type or "") == "merge_image" else "mask"
        node_output_frames[node.id] = (
            {output_key: output_frame}
            if output_map.get(output_key) is not None and output_frame is not None
            else {}
        )
        _record_node_output_state(
            node.id,
            state="merged",
            active=any(value is not None for value in output_map.values()),
            reason=f"{str(debug.get('merge_policy') or 'Merge policy')} produced this output.",
        )
        output_mask = output_map.get("mask")
        try:
            mask_cov = float((output_mask > 0).mean()) if output_mask is not None else None
        except Exception as exc:
            logger.debug(
                "Method-flow runtime: failed to compute mask coverage for merge node %s",
                str(getattr(node, "id", "") or ""),
                exc_info=exc,
            )
            mask_cov = None
        _append_runtime_trace(
            trace,
            node,
            trace_role="control",
            family="control",
            mask_cov=mask_cov,
            runtime_summary=runtime_summary,
            runtime_badge="MERGE",
            debug=debug,
            input_payloads=_node_payloads(node, False, input_values),
            output_payloads=_node_payloads(node, True, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state="merged",
            state_reason=str(debug.get("merge_policy") or ""),
        )
        return output_map

    def _execute_sink_node(node: CompiledGraphNode) -> Dict[str, Any]:
        sink_payload = {
            str(port.key or ""): None
            for port in (node.inputs or ())
        }
        for port in (node.inputs or ()):
            port_key = str(port.key or "")
            port_edges = _incoming_port_edges(str(node.id or ""), port_key)
            if not port_edges:
                continue
            value = None
            for edge in port_edges:
                value = _evaluate_edge(
                    edge,
                    state="sink",
                    active=None,
                    reason="Sink collected explicit runtime output.",
                )
                if value is not None:
                    break
            sink_payload[port_key] = value
        coherence_mismatch = _frame_coherence_mismatch(
            {
                port_key: _input_frame_for(node, port_key)
                for port_key, value in sink_payload.items()
                if value is not None
            }, check_spatial=False,
        ) or _frame_coherence_mismatch(
            {port_key: _input_frame_for(node, port_key)
             for port_key, value in sink_payload.items()
             if value is not None and port_key not in {"values", "transform"}}
        )
        if coherence_mismatch is not None:
            message = (
                f"{node.title} rejected output payloads with incompatible "
                f"{coherence_mismatch['kind']}."
            )
            rejected_payload = dict(sink_payload)
            issue = CVIssue(
                message,
                status=CVResultStatus.RUNTIME_ERROR,
                code="method_flow_incoherent_sink_input",
                source=str(getattr(node, "node_type", "") or ""),
                details={
                    "node_id": str(getattr(node, "id", "") or ""),
                    **coherence_mismatch,
                },
            )
            metrics.setdefault("warnings", []).append(message)
            metrics.setdefault("issues", []).append(issue.message)
            metrics.setdefault("cv_issues", []).append(issue.to_data())
            sink_payload = {
                port_key: None for port_key in sink_payload
            }
            sink_payloads[node.id] = sink_payload
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=message,
            )
            _append_runtime_trace(
                trace,
                node,
                trace_role="sink",
                family="sink",
                runtime_summary=message,
                runtime_badge="ERROR",
                warnings=[message],
                debug={
                    "status": issue.normalized_status().value,
                    "issues": [issue.to_data()],
                    "coherence_mismatch": coherence_mismatch,
                },
                input_payloads=_node_payloads(node, False,
                    rejected_payload,
                ),
                output_payloads=[],
                runtime_state="error",
                state_reason=message,
            )
            return {}
        sink_payloads[node.id] = sink_payload
        node_outputs[node.id] = {}
        node_output_frames[node.id] = {}
        sink_preview_qimg = _build_preview_from_payload(sink_payload, reference_image=(_sink_payload_frame(node, sink_payload) or base_frame).working_image)
        if sink_preview_qimg is None:
            sink_preview_qimg = _build_contours_preview_qimage(
                sink_payload.get("contours"),
                reference_image=(
                    base_frame.base_image
                    if base_frame.base_image is not None
                    else base_frame.working_image
                ),
            )
        _record_node_output_state(
            node.id,
            state="sink",
            active=any(value is not None for value in sink_payload.values()),
            reason="Sink collected explicit runtime outputs.",
        )
        _append_runtime_trace(
            trace,
            node,
            trace_role="sink",
            family="sink",
            runtime_summary="Sink collected explicit runtime outputs.",
            runtime_badge="SINK",
            input_payloads=_node_payloads(node, False, sink_payload),
            output_payloads=[],
            qimg=sink_preview_qimg,
            runtime_state="sink",
        )
        return {}

    def _execute_method_node(node: CompiledGraphNode) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        reference_binding = REFERENCE_IMAGE_PORTS.get(node.node_type)
        reference_port = reference_binding[0] if reference_binding is not None else ""
        reference_frame = _input_frame_for(node, reference_port) if reference_port else None
        reference_input_identity = (
            {reference_port: dict(_frame_source_identity(reference_frame))}
            if reference_frame is not None else {}
        )
        method = node.implementation
        if method is None:
            warning = f'No registered CV method for "{node.node_type}".'
            metrics.setdefault("warnings", []).append(warning)
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=warning,
            )
            _append_runtime_trace(
                trace,
                node,
                trace_role="method",
                family="method",
                runtime_summary="Method node could not execute because no registered CV method was found.",
                runtime_badge="ERROR",
                warnings=[warning],
                input_payloads=_node_payloads(node, False, input_values),
                output_payloads=_node_payloads(node, True, {}),
                runtime_state="error",
                state_reason=warning,
            )
            return {}

        missing_required_ports = []
        for port in (node.inputs or ()):
            if bool(getattr(port, "optional", False)):
                continue
            port_key = str(getattr(port, "key", "") or "")
            value = input_values.get(port_key)
            if bool(getattr(port, "multi_input", False)):
                available = isinstance(value, (list, tuple)) and bool(value)
            else:
                available = value is not None
            if not available:
                missing_required_ports.append(port_key)
        # Point prompts and transforms carry their own coordinate contract.
        # Raster/geometry payloads must agree before a method can combine them.
        coherence_mismatch = _frame_coherence_mismatch(
            {
                port.key: _input_frame_for(node, port.key)
                for port in node.inputs
                if port.kind in {"image", "mask", "contours", "detections", "elements", "text", "preview"}
                and port.key != reference_port
                and input_values.get(port.key) is not None
            }
        )
        if missing_required_ports or coherence_mismatch is not None:
            if missing_required_ports:
                message = (
                    f"{node.title} was not executed because required runtime "
                    "payloads are unavailable: "
                    + ", ".join(missing_required_ports)
                )
                issue_code = "method_flow_required_input_unavailable"
                issue_details = {"ports": list(missing_required_ports)}
                input_debug = {"missing_required_ports": list(missing_required_ports)}
            else:
                message = (
                    f"{node.title} rejected input payloads with incompatible "
                    f"{coherence_mismatch['kind']}."
                )
                issue_code = "method_flow_incoherent_method_input"
                issue_details = coherence_mismatch
                input_debug = {"coherence_mismatch": coherence_mismatch}
            issue = CVIssue(
                message,
                status=CVResultStatus.RUNTIME_ERROR,
                code=issue_code,
                source=str(getattr(node, "node_type", "") or ""),
                details={
                    "node_id": str(getattr(node, "id", "") or ""),
                    **issue_details,
                },
            )
            metrics.setdefault("warnings", []).append(message)
            metrics.setdefault("issues", []).append(issue.message)
            metrics.setdefault("cv_issues", []).append(issue.to_data())
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=message,
            )
            descriptor = method.get_descriptor()
            _append_runtime_trace(
                trace,
                node,
                trace_role="method",
                family=str(
                    getattr(
                        getattr(descriptor, "family", ""),
                        "value",
                        getattr(descriptor, "family", ""),
                    )
                    or ""
                ),
                io=method.get_io_signature(),
                runtime_summary=message,
                runtime_badge="ERROR",
                warnings=[message],
                debug={
                    "status": issue.normalized_status().value,
                    "issues": [issue.to_data()],
                    "source_identity_by_reference_port": reference_input_identity,
                    **input_debug,
                },
                input_payloads=_node_payloads(node, False,
                    input_values,
                ),
                output_payloads=_node_payloads(node, True, {}),
                runtime_state="error",
                state_reason=message,
            )
            return {}

        debug_img_in_kind = (
            "graph:image" if input_values.get("image") is not None else "graph:implicit"
        )
        payload_frame = _input_frame_for(
            node,
            "image",
            "mask",
            "contours",
            "detections",
            "elements",
            "text",
            "preview",
        )
        fallback_frame = payload_frame or base_frame
        if node.node_type in {"python_code", "ai_request"}:
            payload_frame = _input_frame_for(node, *(p.key for p in node.inputs))
            fallback_frame = payload_frame or base_frame

        step_frame = _build_method_frame(fallback_frame, node, input_values)
        params = materialize_compiled_value(node.params)
        execution_mode = _resolve_method_execution_mode(method, step_frame)
        generation_before = _frame_generation_state(step_frame)
        t0 = time.perf_counter()
        if checkpoint is not None:
            checkpoint()
        try:
            from ...programmable.runtime_selection import selected_cv_python

            result_value = method.run_node_result(
                step_frame,
                params,
                context=CVExecutionContext(
                    mode=execution_mode,
                    panel=panel,
                    step_id=str(node.id or ""),
                    step_type=str(node.node_type or ""),
                    connected_inputs=dict(input_values),
                    checkpoint=checkpoint,
                    allow_custom_execution=bool(getattr(panel, "_allow_custom_execution", False)),
                    allow_python_code_preview=bool(getattr(panel, "_allow_python_code_preview", False)),
                    python_executable=(
                        selected_cv_python(panel=panel, python_executable=python_executable)
                        if node.node_type == "python_code" else None
                    ),
                ),
            )
        except (JobCancelled, GraphBudgetExceeded):
            raise
        except Exception as exc:
            logger.exception(
                "Method-flow runtime: method execution failed node_id=%s node_type=%s",
                str(getattr(node, "id", "") or ""),
                str(getattr(node, "node_type", "") or ""),
            )
            warning = f"{node.title} error: {exc}"
            metrics.setdefault("warnings", []).append(warning)
            issue = CVIssue(
                warning,
                status=CVResultStatus.RUNTIME_ERROR,
                code="method_flow_node_runtime_error",
                source=str(getattr(node, "node_type", "") or ""),
                details={
                    "node_id": str(getattr(node, "id", "") or ""),
                    "exception_type": type(exc).__name__,
                },
            )
            metrics.setdefault("issues", []).append(issue.message)
            metrics.setdefault("cv_issues", []).append(issue.to_data())
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=str(exc),
                )
            _append_runtime_trace(
                trace,
                node,
                trace_role="method",
                family=str(
                    getattr(
                        getattr(method.get_descriptor(), "family", ""),
                        "value",
                        getattr(method.get_descriptor(), "family", ""),
                    )
                    or ""
                ),
                io=method.get_io_signature(),
                exec_mode=str(getattr(execution_mode, "value", execution_mode) or ""),
                runtime_summary=f"Execution failed: {exc}",
                runtime_badge="ERROR",
                warnings=[str(exc)],
                debug={
                    "img_in_kind": debug_img_in_kind,
                    "status": issue.normalized_status().value,
                    "issues": [issue.to_data()],
                    "source_identity_by_reference_port": reference_input_identity,
                    "transition": {
                        "spatial_generation_before": generation_before[0],
                        "spatial_generation_after": generation_before[0],
                        "content_generation_before": generation_before[1],
                        "content_generation_after": generation_before[1],
                        "source_identity_stable": True,
                    },
                },
                input_payloads=_node_payloads(node, False, input_values),
                output_payloads=_node_payloads(node, True, {}),
                runtime_state="error",
                state_reason=str(exc),
            )
            return {}

        out_frame = step_frame.apply_result(result_value, merge_metrics=False)
        if out_frame.base_image is None:
            out_frame.base_image = step_frame.base_image
        generation_after = _frame_generation_state(out_frame)
        transition_evidence = {
            "spatial_generation_before": generation_before[0],
            "spatial_generation_after": generation_after[0],
            "content_generation_before": generation_before[1],
            "content_generation_after": generation_after[1],
            "source_identity_stable": generation_before[2]
            == generation_after[2],
        }
        effective_output_modes = _publish_runtime_output_selection(
            out_frame,
            result_value,
            params.get("output_mode") if "output_mode" in params else (),
            source="advanced_method_flow_node",
            step_id=str(node.id or ""),
            step_type=str(node.node_type or ""),
        )
        node_frames[node.id] = out_frame

        output_map: Dict[str, Any] = {}
        for output_port in (node.outputs or ()):
            output_map[str(output_port.key or "")] = _get_port_value_from_frame(
                out_frame,
                str(getattr(output_port, "kind", "") or ""),
            )
        node_outputs[node.id] = output_map
        node_output_frames[node.id] = {
            str(port_key): out_frame
            for port_key, value in output_map.items()
            if value is not None
        }
        _record_node_output_state(
            node.id,
            state="carried",
            active=any(value is not None for value in output_map.values()),
            reason="Method produced this payload.",
        )

        if getattr(result_value, "metrics", None):
            metrics.update(
                {
                    f"{node.node_type}.{key}": value
                    for key, value in dict(result_value.metrics or {}).items()
                }
            )
            if node.node_type in {"text_ocr", "omniparser", "yolo_seg"}:
                metrics.update(dict(result_value.metrics or {}))
        if getattr(result_value, "data", None):
            metrics.update(strip_runtime_resources(result_value.data))
        if getattr(result_value, "text", None) is not None:
            metrics["text"] = result_value.text
        if getattr(result_value, "elements", None) is not None:
            metrics["elements"] = result_value.elements
        if getattr(result_value, "detections", None) is not None:
            metrics["detections"] = result_value.detections
        result_status_getter = getattr(result_value, "normalized_status", None)
        result_status = (
            result_status_getter()
            if callable(result_status_getter)
            else CVResultStatus.OK
        )
        node_result_statuses[node.id] = result_status.value
        result_issues_getter = getattr(result_value, "normalized_issues", None)
        result_issues = (
            list(result_issues_getter())
            if callable(result_issues_getter)
            else []
        )
        if result_issues:
            metrics.setdefault("cv_issues", []).extend(
                [issue.to_data() for issue in result_issues]
            )
            for issue in result_issues:
                if issue.message:
                    metrics.setdefault("issues", []).append(issue.message)

        problem_result = is_problem_status(result_status)
        problem_reason = ""
        if problem_result:
            if not result_issues:
                issue = CVIssue(
                    f"{node.title} returned problem status {result_status.value}.",
                    status=result_status,
                    code="method_flow_node_failed",
                    source=str(getattr(node, "node_type", "") or ""),
                    details={"node_id": str(getattr(node, "id", "") or "")},
                )
                result_issues = [issue]
                metrics.setdefault("cv_issues", []).append(issue.to_data())
                metrics.setdefault("issues", []).append(issue.message)
            problem_reason = (
                f"{node.title} returned {result_status.value}; "
                "its payloads were discarded."
            )
            effective_output_modes = ()
            output_map = {}
            node_outputs[node.id] = {}
            node_output_frames[node.id] = {}
            _record_node_output_state(
                node.id,
                state="error",
                active=False,
                reason=problem_reason,
            )

        dt_ms = (time.perf_counter() - t0) * 1000.0
        output_mask = None if problem_result else out_frame.mask
        try:
            mask_cov = float((output_mask > 0).mean()) if output_mask is not None else 0.0
        except Exception as exc:
            logger.debug(
                "Method-flow runtime: failed to compute mask coverage for method node %s",
                str(getattr(node, "id", "") or ""),
                exc_info=exc,
            )
            mask_cov = 0.0

        metrics["pipeline_steps"].append(
            {
                "id": node.id,
                "type": node.node_type,
                "family": str(
                    getattr(
                        getattr(method.get_descriptor(), "family", ""),
                        "value",
                        getattr(method.get_descriptor(), "family", ""),
                    )
                    or ""
                ),
                "ms": round(dt_ms, 2),
                "exec_mode": str(getattr(execution_mode, "value", execution_mode) or ""),
                "img_in_kind": debug_img_in_kind,
                "mask_out_cov": round(mask_cov, 4),
                "status": result_status.value,
                "issues": [issue.to_data() for issue in result_issues],
                "source_identity_by_reference_port": reference_input_identity,
                "output_modes": list(effective_output_modes),
                **transition_evidence,
            }
        )

        contour_preview_qimg = None
        for output_port in (node.outputs or ()):
            port_key = str(getattr(output_port, "key", "") or "")
            port_kind = str(getattr(output_port, "kind", "") or "")
            if output_map.get(port_key) is None:
                continue
            if port_kind == "contours":
                contour_preview_qimg = _build_contours_preview_qimage(
                    output_map.get(port_key),
                    reference_image=(
                        out_frame.working_image
                        if out_frame.working_image is not None
                        else out_frame.base_image
                    ),
                )
            break

        preview_qimg = (
            None
            if problem_result
            else contour_preview_qimg
        )
        if preview_qimg is None and not problem_result:
            preview_qimg = getattr(result_value, "preview_qimg", None)
        if preview_qimg is None and not problem_result:
            preview_qimg = _build_preview_from_payload(output_map)

        _append_runtime_trace(
            trace,
            node,
            trace_role="method",
            family=str(
                getattr(
                    getattr(method.get_descriptor(), "family", ""),
                    "value",
                    getattr(method.get_descriptor(), "family", ""),
                )
                or ""
            ),
            io=method.get_io_signature(),
            exec_mode=str(getattr(execution_mode, "value", execution_mode) or ""),
            ms=dt_ms,
            mask_cov=mask_cov,
            qimg=preview_qimg,
            runtime_summary=(
                problem_reason
                or (
                    "Executed via "
                    f"{str(getattr(execution_mode, 'value', execution_mode) or 'pipeline')} mode."
                )
            ),
            runtime_badge=(
                "ERROR"
                if problem_result
                else (
                    "POINT"
                    if execution_mode == CVExecutionMode.POINT_PROMPT
                    else "STEP"
                )
            ),
            debug={
                "img_in_kind": debug_img_in_kind,
                "status": result_status.value,
                "issues": [issue.to_data() for issue in result_issues],
                "source_identity_by_reference_port": reference_input_identity,
                "output_modes": list(effective_output_modes),
                "transition": transition_evidence,
            },
            input_payloads=_node_payloads(node, False, input_values),
            output_payloads=_node_payloads(node, True,
                output_map,
                reference_image=(
                    out_frame.working_image
                    if out_frame.working_image is not None
                    else out_frame.base_image
                ),
            ),
            runtime_state="error" if problem_result else "executed",
            state_reason=problem_reason,
        )
        return output_map

    def _execute_node(node_id: str) -> Dict[str, Any]:
        if checkpoint is not None:
            checkpoint()
        normalized_id = str(node_id or "")
        if not normalized_id:
            return {}
        if normalized_id in node_outputs:
            return node_outputs[normalized_id]
        if invocation is not None:
            invocation.budget.step()
        if normalized_id in executing_nodes:
            raise RuntimeError(f"Recursive method-flow execution detected at node {normalized_id}")
        node = nodes_by_id.get(normalized_id)
        if node is None:
            return {}
        executing_nodes.add(normalized_id)
        try:
            role = _node_role(node)
            if role == GraphNodeRole.SOURCE.value:
                return _execute_source_node(node)
            if role == GraphNodeRole.UTILITY.value:
                return _execute_utility_node(node)
            if role == GraphNodeRole.CONTROL.value:
                if node.node_type in COMPOSITION_NODES:
                    return _execute_composition(node)
                if node.node_type in DATA_OPERATIONS:
                    return _execute_data_operation(node)
                if node.node_type in PREDICATE_KINDS or node.node_type == "logic_boolean":
                    return _execute_predicate_node(node)
                if str(node.node_type or "") in CONDITIONAL_KINDS:
                    return _execute_if_node(node)
                if str(node.node_type or "") in {"merge_image", "merge_mask"}:
                    return _execute_merge_node(node)
            if role == GraphNodeRole.SINK.value:
                return _execute_sink_node(node)
            if role == GraphNodeRole.METHOD.value:
                return _execute_method_node(node)
            node_outputs[normalized_id] = {}
            return node_outputs[normalized_id]
        finally:
            executing_nodes.discard(normalized_id)

    output_binding = plan.output_binding
    result_sink_payload: Dict[str, Any] = {}
    preview_sink_payload: Dict[str, Any] = {}
    result_sink = nodes_by_id.get(output_binding.result_node_id)
    preview_sink = (
        nodes_by_id.get(output_binding.preview_node_id)
        if output_binding.preview_node_id
        else None
    )

    if result_sink is not None:
        _execute_node(str(result_sink.id or ""))

    final_frame: Optional[CVFrame] = None
    if result_sink is not None and str(result_sink.id or "") in sink_payloads:
        result_sink_payload = sink_payloads.get(
            str(result_sink.id or ""),
            {},
        )
        payload = result_sink_payload
        if _payload_has_visible_result(payload) and (node_frames or invocation is not None):
            payload_frame = _sink_payload_frame(result_sink, payload)
            final_frame = payload_frame.clone() if payload_frame is not None else base_frame.clone()
            if payload.get("image") is not None:
                final_frame.image = payload.get("image")
            if final_frame.base_image is None:
                final_frame.base_image = (
                    base_frame.base_image
                    if base_frame.base_image is not None
                    else base_frame.working_image
                )
            final_frame.mask = payload.get("mask")
            final_frame.contours = payload.get("contours")
            final_frame.detections = payload.get("detections")
            final_frame.elements = payload.get("elements")
            final_frame.values = payload.get("values")
            final_frame.data["declared_result_kinds"] = [key for key, value in payload.items() if value is not None]
            final_frame.text = payload.get("text")
            final_frame.preview_qimg = _build_preview_from_payload(payload, reference_image=final_frame.working_image if final_frame is not None else base_frame.working_image)
            if final_frame.preview_qimg is None:
                final_frame.preview_qimg = _build_contours_preview_qimage(
                    final_frame.contours,
                    reference_image=(
                        base_frame.base_image
                        if base_frame.base_image is not None
                        else base_frame.working_image
                    ),
                )
        elif _payload_has_visible_result(payload):
            error_message = (
                translate(
                    "CVMessages",
                    "Processing graph returned only source data. Добавьте и подключите "
                    "хотя бы один узел операции перед «Выходом результата».",
                )
            )
            metrics["error"] = error_message
            metrics.setdefault("warnings", []).append(error_message)
            logger.warning(
                "Method-flow runtime: visible sink payload without executed methods "
                "node_id=%s trace_steps=%s sink_keys=%s",
                str(getattr(result_sink, "id", "") or ""),
                len(trace),
                sorted(str(key) for key, value in dict(payload or {}).items() if value is not None),
            )
            final_frame = _build_empty_visible_result_frame(
                base_frame,
                metrics,
                trace,
                error_message=error_message,
            )
        else:
            warning = (
                "Processing graph result_output produced no visible payloads; "
                "no fallback result will be returned."
            )
            metrics.setdefault("warnings", []).append(warning)
            error_message = _build_empty_result_output_error(
                result_sink=result_sink,
                trace=trace,
                runtime=runtime,
                payload=payload,
            )
            metrics["error"] = error_message
            logger.warning(
                "Method-flow runtime: empty result_output node_id=%s trace_steps=%s sink_keys=%s",
                str(getattr(result_sink, "id", "") or ""),
                len(trace),
                sorted(str(key) for key, value in dict(payload or {}).items() if value is not None),
            )
            final_frame = _build_empty_visible_result_frame(
                base_frame,
                metrics,
                trace,
                error_message=error_message,
            )

    if final_frame is None:
        error_message = (
            translate(
                "CVMessages",
                "Processing graph produced no visible result. Убедитесь, что выполнился "
                "хотя бы один узел операции и его выход дошёл до «Выхода результата».",
            )
        )
        metrics["error"] = error_message
        metrics.setdefault("warnings", []).append(error_message)
        final_frame = _build_empty_visible_result_frame(
            base_frame,
            metrics,
            trace,
            error_message=error_message,
        )

    selected_preview_qimg = None
    if preview_sink is not None:
        _execute_node(str(preview_sink.id or ""))
        preview_sink_payload = sink_payloads.get(
            str(preview_sink.id or ""),
            {},
        )
        payload = preview_sink_payload
        preview_qimg = _build_preview_from_payload(payload, reference_image=final_frame.working_image if final_frame is not None else base_frame.working_image)
        if preview_qimg is None:
            preview_qimg = _build_contours_preview_qimage(
                payload.get("contours"),
                reference_image=(
                    base_frame.base_image
                    if base_frame.base_image is not None
                    else base_frame.working_image
                ),
            )
        selected_preview_qimg = preview_qimg

    metrics["method_flow_nodes"] = len(trace)
    metrics["method_flow_methods"] = len(
        [
            entry
            for entry in trace
            if str(entry.get("trace_role") or "") == GraphNodeRole.METHOD.value
        ]
    )
    if (
        final_frame.mask is None
        and final_frame.contours is None
        and final_frame.detections is None
        and final_frame.elements is None
        and final_frame.text is None
        and final_frame.values is None
        and final_frame.preview_qimg is None
    ):
        logger.warning(
            "Method-flow runtime finished without visible outputs "
            "trace_steps=%s method_steps=%s result_sink=%s preview_sink=%s",
            len(trace),
            len(runtime.ordered_method_node_ids or []),
            str(getattr(result_sink, "id", "") or ""),
            str(getattr(preview_sink, "id", "") or ""),
        )
    try:
        if final_frame.contours is not None and "contours_count" not in metrics:
            metrics["contours_count"] = int(len(final_frame.contours))
    except Exception as exc:
        logger.debug(
            "Method-flow runtime: failed to infer contours_count from final frame",
            exc_info=exc,
        )
    final_frame.artifacts = dict(final_frame.artifacts or {})
    final_frame.artifacts["method_flow_edge_payloads"] = list(edge_payloads.values())
    finalized_frame = _finalize_pipeline_frame(
        final_frame,
        metrics,
        trace,
        allow_preview_fallback=False,
        remap_to_base=invocation is None,
    )
    if selected_preview_qimg is not None:
        finalized_frame.preview_qimg = selected_preview_qimg
    values_by_sink_port = {}
    producer_statuses = {}
    for payload_binding in plan.result_binding.payloads:
        channel_payload = (
            preview_sink_payload
            if payload_binding.channel == "preview"
            else result_sink_payload
        )
        values_by_sink_port[payload_binding.key] = channel_payload.get(
            payload_binding.sink_port
        )
        producer_state = dict(
            node_output_states.get(payload_binding.producer_id) or {}
        )
        producer_statuses[payload_binding.producer_id] = (
            CVResultStatus.RUNTIME_ERROR.value
            if str(producer_state.get("state") or "") == "error"
            else node_result_statuses.get(
                payload_binding.producer_id,
                CVResultStatus.OK.value,
            )
        )
    finalized_frame.metrics["compiled_result_binding"] = (
        plan.result_binding.to_dict()
    )
    finalized_frame.artifacts["compiled_result_values"] = dict(values_by_sink_port)
    finalized_frame.metrics["compiled_result_outcome"] = (
        build_compiled_result_outcome(
            plan.result_binding,
            values_by_sink_port=values_by_sink_port,
            producer_statuses=producer_statuses,
            overall_status=finalized_frame.normalized_status().value,
        )
    )
    return finalized_frame, trace
