from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ...methods.core.types import CVFrame
from PySide6.QtGui import QImage


@dataclass
class MethodFlowRuntimeSnapshot:
    frame: CVFrame | None = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    trace: List[Dict[str, Any]] = field(default_factory=list)
    edge_payloads: List[Dict[str, Any]] = field(default_factory=list)
    result_publication: object = None


def get_last_method_flow_runtime_snapshot(panel) -> MethodFlowRuntimeSnapshot | None:
    if panel is None:
        return None
    frame = getattr(panel, "_pipeline_frame", None)
    from ...variant_lab.editor_scope import active_scope
    scope = active_scope(panel)
    from ...frame_trials.runtime import active_trials, trial_publication
    trials = active_trials(panel)
    trial_result = trials.selected_result if trials is not None else None
    run = scope.lab.selected_run() if scope is not None else None
    if trials is not None:
        frame = trial_result.frame if trial_result is not None else None
    elif scope is not None:
        frame = run.frame if run is not None else None
    if not isinstance(frame, CVFrame):
        return None
    metrics = dict(frame.metrics or {})
    if str(metrics.get("runtime") or "") != "advanced_method_flow":
        return None
    trace = [
        entry
        for entry in ((trial_result.pipeline_trace if trial_result is not None else []) if trials is not None else
                     (run.trace if run is not None else []) if scope is not None
                      else (getattr(panel, "_pipeline_step_previews", None) or []))
        if isinstance(entry, dict)
    ]
    edge_payloads = [
        entry
        for entry in (getattr(frame, "artifacts", {}) or {}).get("method_flow_edge_payloads", [])
        if isinstance(entry, dict)
    ]
    from ..result_identity import trace_publication, variant_publication
    publication = (variant_publication(run, scope.lab.study, getattr(panel, "mw", None)) if scope is not None
                   else trace_publication(panel, getattr(panel, "_pipeline_step_previews", None)))
    if trials is not None:
        publication = trial_publication(trials)
    return MethodFlowRuntimeSnapshot(
        result_publication=publication,
        frame=frame,
        metrics=metrics,
        trace=trace,
        edge_payloads=edge_payloads,
    )


def _format_trace_line(entry: Dict[str, Any], display_index: int) -> str:
    title = str(entry.get("title") or entry.get("type") or "node")
    step_type = str(entry.get("type") or "").strip()
    trace_role = str(entry.get("trace_role") or "node")
    runtime_summary = str(entry.get("runtime_summary") or "").strip()
    exec_mode = str(entry.get("exec_mode") or "").strip()
    ms = entry.get("ms")
    badge = str(entry.get("runtime_badge") or "").strip()

    suffix: List[str] = [trace_role]
    if badge:
        suffix.append(badge)
    if exec_mode:
        suffix.append(exec_mode)
    if ms is not None:
        suffix.append(f"{ms} ms")
    suffix_text = " | ".join(suffix)
    title_text = title
    if step_type and step_type not in {title, title.lower()}:
        title_text = f"{title} ({step_type})"
    prefix = f"{display_index}. "
    if runtime_summary:
        return f"{prefix}{title_text} [{suffix_text}] - {runtime_summary}"
    return f"{prefix}{title_text} [{suffix_text}]"


def build_runtime_summary_text(panel) -> str:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return (
            "No advanced method-flow runtime snapshot yet.\n\n"
            "Apply the pipeline or run a point-prompt method-flow to inspect the "
            "latest branch, merge, and prompt decisions here."
        )

    metrics = snapshot.metrics
    frame = snapshot.frame
    warnings = list(metrics.get("warnings") or [])
    issues = list(metrics.get("issues") or [])
    lines = [
        "Last advanced method-flow runtime",
        f"- runtime: {metrics.get('runtime') or 'unknown'}",
        f"- execution: {metrics.get('method_flow_execution') or 'unknown'}",
        f"- traced nodes: {len(snapshot.trace)}",
        f"- traced edges: {len(snapshot.edge_payloads)}",
        f"- method nodes: {metrics.get('method_flow_methods', 0)}",
        f"- point prompt attached: {bool(frame.get_point_prompt() if frame is not None else None)}",
        "",
    ]
    if issues:
        lines.append("Issues:")
        lines.extend(f"- {issue}" for issue in issues)
        lines.append("")
    if warnings:
        lines.append("Warnings:")
        lines.extend(f"- {warning}" for warning in warnings)
        lines.append("")
    if snapshot.trace:
        lines.append("Execution trace:")
        lines.extend(
            _format_trace_line(entry, display_index)
            for display_index, entry in enumerate(snapshot.trace, start=1)
        )
    else:
        lines.append("Execution trace is empty.")
    if snapshot.edge_payloads:
        state_counts: Dict[str, int] = {}
        for entry in snapshot.edge_payloads:
            state = str(entry.get("state") or "").strip()
            if not state:
                continue
            state_counts[state] = state_counts.get(state, 0) + 1
        if state_counts:
            lines.append("")
            lines.append("Edge states:")
            for state, count in sorted(state_counts.items(), key=lambda item: item[0]):
                lines.append(f"- {state}: {count}")
        lines.append("")
        lines.append("Edge payloads:")
        for entry in snapshot.edge_payloads:
            lines.append(
                "- "
                + f"{entry.get('source_node_title')}:{entry.get('source_port_key')} -> "
                + f"{entry.get('target_node_title')}:{entry.get('target_port_key')} "
                + f"[{entry.get('kind') or 'unknown'}] "
                + f"{entry.get('summary') or ''}".strip()
            )
    return "\n".join(lines).strip()


def get_edge_payload_map(panel) -> Dict[str, Dict[str, Any]]:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return {}
    payload_map: Dict[str, Dict[str, Any]] = {}
    for entry in snapshot.edge_payloads:
        edge_id = str(entry.get("id") or "").strip()
        if edge_id:
            payload_map[edge_id] = dict(entry)
    return payload_map


def get_node_trace_map(panel) -> Dict[str, Dict[str, Any]]:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return {}
    trace_map: Dict[str, Dict[str, Any]] = {}
    for entry in snapshot.trace:
        node_id = str(entry.get("id") or "").strip()
        if node_id:
            trace_map[node_id] = dict(entry)
    return trace_map


def build_node_runtime_text(panel, node_id: str) -> str:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    target_id = str(node_id or "").strip()
    if snapshot is None or not target_id:
        return ""

    entry = next(
        (
            item
            for item in reversed(snapshot.trace)
            if str(item.get("id") or "") == target_id
        ),
        None,
    )
    if entry is None:
        return "runtime: this node was not part of the last advanced method-flow execution"

    lines = [
        "runtime:",
        f"- role: {entry.get('trace_role') or 'node'}",
    ]
    runtime_state = str(entry.get("runtime_state") or "").strip()
    if runtime_state:
        lines.append(f"- state: {runtime_state}")
    runtime_summary = str(entry.get("runtime_summary") or "").strip()
    if runtime_summary:
        lines.append(f"- summary: {runtime_summary}")
    exec_mode = str(entry.get("exec_mode") or "").strip()
    if exec_mode:
        lines.append(f"- execution mode: {exec_mode}")
    if entry.get("ms") is not None:
        lines.append(f"- duration: {entry.get('ms')} ms")
    if entry.get("mask_cov") is not None:
        lines.append(f"- mask coverage: {entry.get('mask_cov')}")

    debug = dict(entry.get("debug") or {})
    if "condition" in debug:
        lines.append(f"- condition: {debug.get('condition')}")
    if "selected_branch" in debug:
        lines.append(f"- selected branch: {debug.get('selected_branch')}")
    if "used_fallback" in debug:
        lines.append(f"- used fallback: {debug.get('used_fallback')}")
    if "selected_branch_missing" in debug:
        lines.append(f"- selected branch missing: {debug.get('selected_branch_missing')}")
    if "alternate_branch_connected" in debug:
        lines.append(
            f"- alternate branch connected: {debug.get('alternate_branch_connected')}"
        )
    if "merge_policy" in debug:
        lines.append(f"- merge policy: {debug.get('merge_policy')}")
    if "point_prompt" in debug:
        lines.append(f"- point prompt: {debug.get('point_prompt')}")
    if "value" in debug:
        lines.append(f"- value: {debug.get('value')}")
    state_reason = str(entry.get("state_reason") or "").strip()
    if state_reason:
        lines.append(f"- reason: {state_reason}")

    warnings = list(entry.get("warnings") or [])
    if warnings:
        lines.append("- warnings:")
        lines.extend(f"  {warning}" for warning in warnings)
    return "\n".join(lines)


def build_edge_runtime_text(panel, edge_id: str) -> str:
    payload_map = get_edge_payload_map(panel)
    entry = payload_map.get(str(edge_id or "").strip())
    if entry is None:
        return "runtime: this connection did not carry a payload in the last advanced method-flow execution"

    lines = [
        "runtime:",
        f"- state: {entry.get('state') or 'unknown'}",
        f"- active: {bool(entry.get('active', True))}",
        f"- payload kind: {entry.get('kind') or 'unknown'}",
        f"- summary: {entry.get('summary') or 'n/a'}",
    ]
    if entry.get("branch"):
        lines.append(f"- branch: {entry.get('branch')}")
    if entry.get("reason"):
        lines.append(f"- reason: {entry.get('reason')}")
    debug = dict(entry.get("debug") or {})
    if "shape" in debug:
        lines.append(f"- shape: {debug.get('shape')}")
    if "dtype" in debug:
        lines.append(f"- dtype: {debug.get('dtype')}")
    if "coverage" in debug:
        lines.append(f"- coverage: {debug.get('coverage')}")
    if "nonzero" in debug:
        lines.append(f"- nonzero: {debug.get('nonzero')}")
    if "count" in debug:
        lines.append(f"- count: {debug.get('count')}")
    if "length" in debug:
        lines.append(f"- length: {debug.get('length')}")
    if "point_prompt" in debug:
        lines.append(f"- point prompt: {debug.get('point_prompt')}")
    if "value" in debug:
        lines.append(f"- value: {debug.get('value')}")
    if entry.get("preview_qimg") is not None:
        lines.append("- preview: available")
    return "\n".join(lines)


def extract_runtime_step_preview_qimg(entry: Dict[str, Any] | None) -> QImage | None:
    if not isinstance(entry, dict):
        return None
    qimg = entry.get("qimg")
    if isinstance(qimg, QImage) and not qimg.isNull():
        return qimg
    for payload in entry.get("output_payloads") or []:
        if not isinstance(payload, dict):
            continue
        preview_qimg = payload.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            return preview_qimg
    for payload in entry.get("input_payloads") or []:
        if not isinstance(payload, dict):
            continue
        preview_qimg = payload.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            return preview_qimg
    return None


def _entry_point_prompt(entry: Dict[str, Any] | None):
    if not isinstance(entry, dict):
        return None
    debug = dict(entry.get("debug") or {})
    if "point_prompt" in debug:
        return debug.get("point_prompt")
    for payload in entry.get("output_payloads") or []:
        if not isinstance(payload, dict):
            continue
        if str(payload.get("kind") or "").strip() != "point_prompt":
            continue
        payload_debug = dict(payload.get("debug") or {})
        if "point_prompt" in payload_debug:
            return payload_debug.get("point_prompt")
        summary = str(payload.get("summary") or "").strip()
        if summary:
            return summary
    for payload in entry.get("input_payloads") or []:
        if not isinstance(payload, dict):
            continue
        if str(payload.get("kind") or "").strip() != "point_prompt":
            continue
        payload_debug = dict(payload.get("debug") or {})
        if "point_prompt" in payload_debug:
            return payload_debug.get("point_prompt")
        summary = str(payload.get("summary") or "").strip()
        if summary:
            return summary
    return None


def build_runtime_point_prompt_text(panel, step_index: int | None) -> str:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return (
            "No advanced runtime snapshot yet.\n\n"
            "Run the processing graph once to inspect point-prompt state here."
        )
    trace, _edge_payloads, current_entry, normalized_index = get_runtime_step_bundle(snapshot, step_index)
    frame = snapshot.frame
    attached = frame.get_point_prompt() if frame is not None else None
    source_entries = [
        dict(entry)
        for entry in (snapshot.trace or [])
        if str(entry.get("type") or "").strip() == "source_point_prompt"
    ]
    visible_prompt_nodes = [
        str(entry.get("title") or entry.get("type") or "node")
        for entry in trace
        if str(entry.get("exec_mode") or "").strip() == "point_prompt"
        or _entry_point_prompt(entry) is not None
    ]
    lines = ["Point Prompt Context"]
    lines.append(f"- attached to frame: {bool(attached)}")
    if attached is not None:
        lines.append(f"- current frame prompt: ({attached.x}, {attached.y})")
    else:
        lines.append("- current frame prompt: none")
    if source_entries:
        lines.append(
            "- prompt source node(s): " + ", ".join(
                str(entry.get("title") or entry.get("type") or "source_point_prompt")
                for entry in source_entries
            )
        )
    else:
        lines.append("- prompt source node(s): none in graph")
    if current_entry is not None and normalized_index is not None:
        lines.append(f"- current step: {normalized_index + 1} / {len(snapshot.trace)}")
        current_prompt = _entry_point_prompt(current_entry)
        if current_prompt is not None:
            lines.append(f"- step prompt: {current_prompt}")
        else:
            lines.append("- step prompt: none on current step")
    else:
        lines.append("- current step: full trace view")
    if visible_prompt_nodes:
        lines.append("- visible prompt-dependent steps:")
        lines.extend(f"  {index + 1}. {title}" for index, title in enumerate(visible_prompt_nodes[:8]))
        if len(visible_prompt_nodes) > 8:
            lines.append(f"  ... and {len(visible_prompt_nodes) - 8} more")
    else:
        lines.append("- visible prompt-dependent steps: none")
    return "\n".join(lines).strip()


def get_runtime_step_bundle(
    snapshot: MethodFlowRuntimeSnapshot | None,
    step_index: int | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None, int | None]:
    if snapshot is None:
        return [], [], None, None
    trace = list(snapshot.trace or [])
    edge_payloads = [dict(entry) for entry in (snapshot.edge_payloads or []) if isinstance(entry, dict)]
    if not trace:
        return [], [], None, None
    if step_index is None:
        normalized_index = len(trace) - 1
        return [dict(entry) for entry in trace], edge_payloads, dict(trace[normalized_index]), normalized_index
    normalized_index = max(0, min(int(step_index), len(trace) - 1))
    visible_trace = [dict(entry) for entry in trace[: normalized_index + 1]]
    visible_node_ids = {
        str(entry.get("id") or "").strip()
        for entry in visible_trace
        if str(entry.get("id") or "").strip()
    }
    visible_edges = [
        dict(entry)
        for entry in edge_payloads
        if str(entry.get("source_node_id") or "").strip() in visible_node_ids
    ]
    return visible_trace, visible_edges, dict(trace[normalized_index]), normalized_index


def build_runtime_step_summary_text(panel, step_index: int | None) -> str:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return build_runtime_summary_text(panel)
    trace, edge_payloads, current_entry, normalized_index = get_runtime_step_bundle(snapshot, step_index)
    if not trace or current_entry is None or normalized_index is None:
        return build_runtime_summary_text(panel)

    metrics = dict(snapshot.metrics or {})
    lines = [
        "Advanced method-flow step-through",
        f"- step: {normalized_index + 1} / {len(snapshot.trace)}",
        f"- execution: {metrics.get('method_flow_execution') or 'unknown'}",
        f"- visible nodes: {len(trace)}",
        f"- visible edges: {len(edge_payloads)}",
        "",
        "Current step:",
        _format_trace_line(current_entry, normalized_index + 1),
    ]
    warnings = list(current_entry.get("warnings") or [])
    if warnings:
        lines.append("")
        lines.append("Current step warnings:")
        lines.extend(f"- {warning}" for warning in warnings)
    if trace:
        lines.append("")
        lines.append("Executed so far:")
        lines.extend(
            _format_trace_line(entry, display_index)
            for display_index, entry in enumerate(trace, start=1)
        )
    return "\n".join(lines).strip()
