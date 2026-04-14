from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
import time

from ...methods.core.registry import get_method_by_step_type
from ...methods.core.types import CVExecutionContext, CVExecutionMode, CVFrame
from ...utils import get_logger
from ..engine import _finalize_pipeline_frame, _get_effective_img
from ..registry import merge_params_with_defaults
from .graph_runtime import (
    _append_runtime_trace,
    _build_contours_preview_qimage,
    _build_edge_payload_entry,
    _build_input_maps,
    _build_method_frame,
    _build_port_payloads,
    _build_preview_from_payload,
    _coerce_condition,
    _enabled_nodes,
    _get_port_value_from_frame,
    _merge_image_values,
    _merge_mask_values,
    _node_role,
    _payload_has_visible_result,
    _resolve_method_execution_mode,
    _set_edge_state,
    analyze_method_flow_runtime,
)
from .models import GraphEdgeSpec, GraphNodeRole, GraphNodeSpec, GraphSpec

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
            "Advanced method flow produced no visible result. "
            "Connect a visible method output to Result Output."
        )
    return (
        "Advanced method flow did not execute any method nodes. "
        "Add and connect at least one CV method node between Input Image and Result Output."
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
    final_frame.metrics["error"] = str(error_message or "").strip() or "Advanced method flow produced no visible result."
    warnings = list(final_frame.metrics.get("warnings", []) or [])
    if error_message and error_message not in warnings:
        warnings.append(error_message)
    final_frame.metrics["warnings"] = warnings
    final_frame.metrics["method_flow_no_visible_result"] = True
    final_frame.artifacts = dict(base_frame.artifacts or {})
    final_frame.prompt = dict(base_frame.prompt or {})
    final_frame.artifacts["method_flow_edge_payloads"] = []
    return _finalize_pipeline_frame(final_frame, final_frame.metrics, trace)


def run_lazy_method_flow_on_frame_traced(
    frame: CVFrame,
    spec: GraphSpec,
    *,
    panel=None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    runtime = analyze_method_flow_runtime(spec, frame=frame)
    result = frame.clone()
    result.metrics = dict(result.metrics or {})
    if not runtime.executable:
        result.metrics.update(
            {
                "error": "Advanced method flow is not executable yet.",
                "issues": list(runtime.issues or []),
                "warnings": list(runtime.warnings or []),
                "runtime": "advanced_method_flow",
                "method_flow_execution": "lazy",
            }
        )
        return result, []

    nodes_by_id = _enabled_nodes(spec)
    incoming_edges, _outgoing_edges = _build_input_maps(spec)
    node_outputs: Dict[str, Dict[str, Any]] = {}
    node_frames: Dict[str, CVFrame] = {}
    node_output_states: Dict[str, Dict[str, Any]] = {}
    sink_payloads: Dict[str, Dict[str, Any]] = {}
    edge_payloads: Dict[str, dict[str, Any]] = {}
    metrics: Dict[str, Any] = dict(frame.metrics or {})
    metrics.setdefault("pipeline_steps", [])
    metrics["runtime"] = "advanced_method_flow"
    metrics["method_flow_execution"] = "lazy"
    if runtime.warnings:
        metrics.setdefault("warnings", []).extend(list(runtime.warnings))
    trace: list[dict[str, Any]] = []
    base_frame = frame.clone()
    if base_frame.base_image is None:
        base_frame.base_image = base_frame.working_image

    executing_nodes: set[str] = set()
    ordered_method_index = {
        str(node_id or ""): index
        for index, node_id in enumerate(runtime.ordered_method_node_ids or [])
    }

    def _incoming_port_edges(node_id: str, target_key: str) -> list[GraphEdgeSpec]:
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

    def _find_previous_method_frame(node_id: str) -> CVFrame | None:
        current_index = ordered_method_index.get(str(node_id or ""))
        if current_index is None or current_index <= 0:
            return None
        for previous_node_id in reversed(runtime.ordered_method_node_ids[:current_index]):
            frame_value = node_frames.get(str(previous_node_id or ""))
            if frame_value is not None:
                return frame_value
        return None

    def _node_uses_linear_import_mask_fallback(node: GraphNodeSpec) -> bool:
        metadata = getattr(node, "metadata", {}) or {}
        notes = list(metadata.get("import_notes", []) or [])
        return any("implicit masked ROI semantics" in str(note or "") for note in notes)

    def _evaluate_edge(
        edge: GraphEdgeSpec,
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
        entry = _build_edge_payload_entry(
            edge,
            nodes_by_id=nodes_by_id,
            value=value,
        )
        source_state = dict(node_output_states.get(source_node_id) or {})
        resolved_state = str(state or source_state.get("state") or "carried").strip()
        resolved_branch = str(branch or source_state.get("branch") or "").strip()
        resolved_reason = str(reason or source_state.get("reason") or "").strip()
        resolved_active = active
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

    def _resolve_connected_inputs(node: GraphNodeSpec) -> Dict[str, Any]:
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

    def _execute_source_node(node: GraphNodeSpec) -> Dict[str, Any]:
        node_type = str(node.node_type or "")
        if node_type == "source_image":
            output_map = {"image": base_frame.working_image}
            node_outputs[node.id] = output_map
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
                output_payloads=_build_port_payloads(node.outputs, output_map),
                runtime_state="source",
            )
            return output_map

        if node_type == "source_point_prompt":
            point_prompt = base_frame.get_point_prompt()
            output_map = {"point": point_prompt}
            node_outputs[node.id] = output_map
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
                output_payloads=_build_port_payloads(node.outputs, output_map),
                runtime_state="source",
                state_reason="" if point_prompt is not None else "Point prompt is not attached.",
            )
            return output_map

        if node_type == "const_bool":
            value = bool(node.params.get("value", False))
            output_map = {"value": value}
            node_outputs[node.id] = output_map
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
                output_payloads=_build_port_payloads(node.outputs, output_map),
                runtime_state="source",
            )
            return output_map

        output_map: Dict[str, Any] = {}
        node_outputs[node.id] = output_map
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
            output_payloads=_build_port_payloads(node.outputs, output_map),
            runtime_state="source",
        )
        return output_map

    def _execute_utility_node(node: GraphNodeSpec) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        output_map: Dict[str, Any] = {}
        for output_port in (node.outputs or ()):
            replacement_key = str(output_port.key or "")
            if replacement_key.endswith("_out"):
                source_key = replacement_key[:-4] + "_in"
                value = input_values.get(source_key)
                if value is None:
                    source_key = replacement_key[:-4]
                    value = input_values.get(source_key)
            else:
                value = input_values.get(replacement_key)
            output_map[replacement_key] = value
        node_outputs[node.id] = output_map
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
            input_payloads=_build_port_payloads(node.inputs, input_values),
            output_payloads=_build_port_payloads(node.outputs, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state="forwarded",
        )
        return output_map

    def _execute_if_node(node: GraphNodeSpec) -> Dict[str, Any]:
        node_type = str(node.node_type or "")
        condition_edges = _incoming_port_edges(str(node.id or ""), "condition")
        condition_present = bool(condition_edges)
        condition_value = (
            _evaluate_edge(
                condition_edges[0],
                state="condition",
                active=True,
                reason="Condition input for control node.",
            )
            if condition_present
            else None
        )
        condition = _coerce_condition(condition_value)
        if node_type == "if_image":
            selected_port = "true_image" if condition else "false_image"
            fallback_port = "false_image" if condition else "true_image"
            output_key = "image"
        else:
            selected_port = "true_mask" if condition else "false_mask"
            fallback_port = "false_mask" if condition else "true_mask"
            output_key = "mask"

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
        for port_key in ("true_image", "false_image", "true_mask", "false_mask"):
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

        output_value = selected_value
        output_map = {output_key: output_value}
        node_outputs[node.id] = output_map
        selected_branch = "true" if condition else "false"
        runtime_state = "selected" if output_value is not None else "error"
        state_reason = ""
        if output_value is None:
            if selected_edges:
                state_reason = (
                    "Selected branch produced no payload. Opposite branch was not used automatically."
                )
            else:
                state_reason = (
                    "Selected branch is not connected. Opposite branch was not used automatically."
                )
            warning = f"{node.title}: {state_reason}"
            metrics.setdefault("warnings", []).append(warning)
        elif not condition_present:
            state_reason = "Condition input was missing and was treated as False."
        runtime_summary = f"Condition {condition} selected the {selected_branch} {output_key} branch."
        if state_reason:
            runtime_summary += f" {state_reason}"
        debug = {
            "condition": condition,
            "selected_branch": selected_branch,
            "used_fallback": False,
            "selected_branch_missing": output_value is None,
            "alternate_branch_connected": bool(fallback_edges),
        }
        _record_node_output_state(
            node.id,
            state=runtime_state,
            active=output_value is not None,
            reason=state_reason or "Selected control output.",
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
            input_payloads=_build_port_payloads(
                node.inputs,
                {
                    "condition": condition_value,
                    selected_port: selected_value,
                },
            ),
            output_payloads=_build_port_payloads(node.outputs, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state=runtime_state,
            state_reason=state_reason,
        )
        return output_map

    def _execute_merge_node(node: GraphNodeSpec) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        output_map: Dict[str, Any] = {}
        control_warnings: list[str] = []
        runtime_summary = ""
        debug: dict[str, Any] = {}
        if str(node.node_type or "") == "merge_image":
            merged, warning = _merge_image_values(
                input_values.get("image_a"),
                input_values.get("image_b"),
            )
            merge_policy = "average_blend"
            if input_values.get("image_a") is None and input_values.get("image_b") is not None:
                merge_policy = "branch_b_only"
            elif input_values.get("image_b") is None and input_values.get("image_a") is not None:
                merge_policy = "branch_a_only"
            elif warning:
                merge_policy = "branch_a_fallback"
            if warning:
                full_warning = f"{node.title}: {warning}"
                metrics.setdefault("warnings", []).append(full_warning)
                control_warnings.append(full_warning)
            output_map["image"] = merged
            runtime_summary = f"Image branches merged via {merge_policy}."
            debug = {"merge_policy": merge_policy}
        else:
            merged, warning = _merge_mask_values(
                input_values.get("mask_a"),
                input_values.get("mask_b"),
            )
            merge_policy = "union_max"
            if input_values.get("mask_a") is None and input_values.get("mask_b") is not None:
                merge_policy = "branch_b_only"
            elif input_values.get("mask_b") is None and input_values.get("mask_a") is not None:
                merge_policy = "branch_a_only"
            elif warning:
                merge_policy = "branch_a_fallback"
            if warning:
                full_warning = f"{node.title}: {warning}"
                metrics.setdefault("warnings", []).append(full_warning)
                control_warnings.append(full_warning)
            output_map["mask"] = merged
            runtime_summary = f"Mask branches merged via {merge_policy}."
            debug = {"merge_policy": merge_policy}
        node_outputs[node.id] = output_map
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
            warnings=control_warnings,
            debug=debug,
            input_payloads=_build_port_payloads(node.inputs, input_values),
            output_payloads=_build_port_payloads(node.outputs, output_map),
            qimg=_build_preview_from_payload(output_map),
            runtime_state="merged",
            state_reason=str(debug.get("merge_policy") or ""),
        )
        return output_map

    def _execute_sink_node(node: GraphNodeSpec) -> Dict[str, Any]:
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
        sink_payloads[node.id] = sink_payload
        node_outputs[node.id] = {}
        sink_preview_qimg = _build_preview_from_payload(sink_payload)
        if sink_preview_qimg is None:
            sink_preview_qimg = _build_contours_preview_qimage(
                sink_payload.get("contours"),
                reference_image=base_frame.base_image if base_frame.base_image is not None else base_frame.working_image,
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
            input_payloads=_build_port_payloads(node.inputs, sink_payload),
            output_payloads=[],
            qimg=sink_preview_qimg,
            runtime_state="sink",
        )
        return {}

    def _execute_method_node(node: GraphNodeSpec) -> Dict[str, Any]:
        input_values = _resolve_connected_inputs(node)
        method = get_method_by_step_type(node.node_type)
        if method is None:
            warning = f'No registered CV method for "{node.node_type}".'
            metrics.setdefault("warnings", []).append(warning)
            node_outputs[node.id] = {}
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
                input_payloads=_build_port_payloads(node.inputs, input_values),
                output_payloads=_build_port_payloads(node.outputs, {}),
                runtime_state="error",
                state_reason=warning,
            )
            return {}

        debug_img_in_kind = "graph:image" if input_values.get("image") is not None else "graph:implicit"
        previous_frame = _find_previous_method_frame(str(node.id or ""))
        fallback_frame = base_frame
        used_linear_import_mask_fallback = False
        if _node_uses_linear_import_mask_fallback(node):
            image_edges = _incoming_port_edges(str(node.id or ""), "image")
            if (
                len(image_edges) == 1
                and str(getattr(image_edges[0], "source_node_id", "") or "").startswith("graph-source-image")
                and previous_frame is not None
                and previous_frame.mask is not None
            ):
                fallback_image, _fallback_kind, _fallback_cov = _get_effective_img(previous_frame)
                if fallback_image is not None:
                    input_values = dict(input_values)
                    input_values["image"] = fallback_image
                    fallback_frame = previous_frame
                    debug_img_in_kind = "graph:linear_import_masked"
                    used_linear_import_mask_fallback = True

        if fallback_frame is base_frame and previous_frame is not None and input_values.get("image") is None:
            fallback_frame = previous_frame

        step_frame = _build_method_frame(fallback_frame, node, input_values)
        params = merge_params_with_defaults(node.node_type, dict(node.params or {}))
        execution_mode = _resolve_method_execution_mode(method, step_frame)
        t0 = time.perf_counter()
        try:
            result_value = method.run_node_result(
                step_frame,
                params,
                context=CVExecutionContext(
                    mode=execution_mode,
                    panel=panel,
                    step_id=str(node.id or ""),
                    step_type=str(node.node_type or ""),
                ),
            )
        except Exception as exc:
            logger.debug(
                "Method-flow runtime: method execution failed node_id=%s node_type=%s",
                str(getattr(node, "id", "") or ""),
                str(getattr(node, "node_type", "") or ""),
                exc_info=exc,
            )
            warning = f"{node.title} error: {exc}"
            metrics.setdefault("warnings", []).append(warning)
            node_outputs[node.id] = {}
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
                debug={"img_in_kind": debug_img_in_kind},
                input_payloads=_build_port_payloads(node.inputs, input_values),
                output_payloads=_build_port_payloads(node.outputs, {}),
                runtime_state="error",
                state_reason=str(exc),
            )
            return {}

        out_frame = step_frame.apply_result(result_value, merge_metrics=False)
        if out_frame.base_image is None:
            out_frame.base_image = step_frame.base_image
        node_frames[node.id] = out_frame

        output_map: Dict[str, Any] = {}
        for output_port in (node.outputs or ()):
            output_map[str(output_port.key or "")] = _get_port_value_from_frame(
                out_frame,
                str(getattr(output_port, "kind", "") or ""),
            )
        node_outputs[node.id] = output_map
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
            metrics.update(dict(result_value.data or {}))
        if getattr(result_value, "text", None) is not None:
            metrics["text"] = result_value.text
        if getattr(result_value, "elements", None) is not None:
            metrics["elements"] = result_value.elements
        if getattr(result_value, "detections", None) is not None:
            metrics["detections"] = result_value.detections

        dt_ms = (time.perf_counter() - t0) * 1000.0
        output_mask = out_frame.mask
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
            }
        )

        preview_qimg = getattr(result_value, "preview_qimg", None)
        if preview_qimg is None:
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
            runtime_summary=f"Executed via {str(getattr(execution_mode, 'value', execution_mode) or 'pipeline')} mode.",
            runtime_badge="POINT" if execution_mode == CVExecutionMode.POINT_PROMPT else "STEP",
            debug={
                "img_in_kind": debug_img_in_kind,
                "linear_import_mask_fallback": used_linear_import_mask_fallback,
            },
            input_payloads=_build_port_payloads(node.inputs, input_values),
            output_payloads=_build_port_payloads(node.outputs, output_map),
            runtime_state="executed",
        )
        return output_map

    def _execute_node(node_id: str) -> Dict[str, Any]:
        normalized_id = str(node_id or "")
        if not normalized_id:
            return {}
        if normalized_id in node_outputs:
            return node_outputs[normalized_id]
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
                if str(node.node_type or "") in {"if_image", "if_mask"}:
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

    result_sink = next(
        (
            node
            for node in nodes_by_id.values()
            if str(node.node_type or "") == "result_output"
        ),
        None,
    )
    preview_sink = next(
        (
            node
            for node in nodes_by_id.values()
            if str(node.node_type or "") == "preview_output"
        ),
        None,
    )

    if result_sink is not None:
        _execute_node(str(result_sink.id or ""))

    final_frame: Optional[CVFrame] = None
    if result_sink is not None and str(result_sink.id or "") in sink_payloads:
        payload = sink_payloads.get(str(result_sink.id or ""), {})
        if _payload_has_visible_result(payload) and node_frames:
            final_frame = base_frame.clone()
            final_frame.image = payload.get("image")
            final_frame.base_image = payload.get("image")
            final_frame.mask = payload.get("mask")
            final_frame.contours = payload.get("contours")
            final_frame.detections = payload.get("detections")
            final_frame.elements = payload.get("elements")
            final_frame.text = payload.get("text")
            final_frame.preview_qimg = _build_preview_from_payload(payload)
            if final_frame.preview_qimg is None:
                final_frame.preview_qimg = _build_contours_preview_qimage(
                    final_frame.contours,
                    reference_image=base_frame.base_image if base_frame.base_image is not None else base_frame.working_image,
                )
        elif _payload_has_visible_result(payload):
            error_message = (
                "Advanced method flow returned only source data. "
                "Add and connect at least one CV method node before Result Output."
            )
            metrics["error"] = error_message
            metrics.setdefault("warnings", []).append(error_message)
            logger.warning(
                "Method-flow runtime: visible sink payload without executed methods node_id=%s trace_steps=%s sink_keys=%s",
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
                "Advanced method flow result_output produced no visible payloads; "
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
        last_frame = None
        for node_id in reversed(runtime.ordered_method_node_ids):
            _execute_node(node_id)
            last_frame = node_frames.get(node_id)
            if last_frame is not None:
                break
        if last_frame is not None and _payload_has_visible_result(
            {
                "image": last_frame.image,
                "mask": last_frame.mask,
                "contours": last_frame.contours,
                "detections": last_frame.detections,
                "elements": last_frame.elements,
                "text": last_frame.text,
                "preview": last_frame.preview_qimg,
            }
        ):
            final_frame = last_frame.clone()
        else:
            error_message = (
                "Advanced method flow produced no visible result. "
                "Make sure at least one method node runs and its output reaches Result Output."
            )
            metrics["error"] = error_message
            metrics.setdefault("warnings", []).append(error_message)
            final_frame = _build_empty_visible_result_frame(
                base_frame,
                metrics,
                trace,
                error_message=error_message,
            )

    if preview_sink is not None:
        _execute_node(str(preview_sink.id or ""))
        payload = sink_payloads.get(str(preview_sink.id or ""), {})
        preview_qimg = _build_preview_from_payload(payload)
        if preview_qimg is None:
            preview_qimg = _build_contours_preview_qimage(
                payload.get("contours"),
                reference_image=base_frame.base_image if base_frame.base_image is not None else base_frame.working_image,
            )
        if preview_qimg is not None:
            final_frame.preview_qimg = preview_qimg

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
        and final_frame.text in (None, "")
        and final_frame.preview_qimg is None
    ):
        logger.warning(
            "Method-flow runtime finished without visible outputs trace_steps=%s method_steps=%s result_sink=%s preview_sink=%s",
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
    return _finalize_pipeline_frame(final_frame, metrics, trace), trace
