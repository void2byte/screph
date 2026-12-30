from __future__ import annotations

from typing import Any, Dict, Iterable

from .runtime_debug import get_last_method_flow_runtime_snapshot


def _normalize_payload_map(payloads: Iterable[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for payload in (payloads or []):
        if not isinstance(payload, dict):
            continue
        key = str(payload.get("port_key") or "").strip()
        if not key:
            continue
        result[key] = dict(payload)
    return result


def _payload_is_available(payload: dict[str, Any]) -> bool:
    if bool(payload.get("available", False)):
        return True
    if payload.get("value") is not None:
        return True
    summary = str(payload.get("summary") or "").strip()
    if summary:
        return True
    debug = payload.get("debug")
    if isinstance(debug, dict) and debug:
        return True
    return False


def _payload_signature(payload: dict[str, Any]) -> tuple[Any, ...]:
    debug = dict(payload.get("debug") or {})
    return (
        _payload_is_available(payload),
        str(payload.get("kind") or ""),
        str(payload.get("summary") or ""),
        tuple(sorted((str(key), repr(value)) for key, value in debug.items())),
    )


def _format_payload_label(payload: dict[str, Any]) -> str:
    port_key = str(payload.get("port_key") or "")
    kind = str(payload.get("kind") or "unknown")
    summary = str(payload.get("summary") or "").strip()
    available = _payload_is_available(payload)
    base = f"{port_key}:{kind}"
    if not available:
        return f"{base} missing"
    if summary:
        return f"{base} {summary}"
    return f"{base} available"


def _format_payload_changes(
    *,
    current_payloads: Iterable[dict[str, Any]] | None,
    previous_payloads: Iterable[dict[str, Any]] | None,
    label: str,
) -> list[str]:
    current_map = _normalize_payload_map(current_payloads)
    previous_map = _normalize_payload_map(previous_payloads)
    keys = sorted(set(current_map) | set(previous_map))
    if not keys:
        return [f"{label}: none"]

    added: list[str] = []
    removed: list[str] = []
    changed: list[str] = []
    unchanged_count = 0
    for key in keys:
        current = current_map.get(key)
        previous = previous_map.get(key)
        if current is None and previous is not None:
            removed.append(_format_payload_label(previous))
            continue
        if previous is None and current is not None:
            added.append(_format_payload_label(current))
            continue
        if current is None or previous is None:
            continue
        if _payload_signature(current) != _payload_signature(previous):
            changed.append(f"{key}: {str(previous.get('summary') or 'missing')} -> {str(current.get('summary') or 'missing')}")
        else:
            unchanged_count += 1

    lines = [f"{label}:"]
    if added:
        lines.append("- added:")
        lines.extend(f"  {item}" for item in added[:6])
        if len(added) > 6:
            lines.append(f"  ... and {len(added) - 6} more")
    if removed:
        lines.append("- removed:")
        lines.extend(f"  {item}" for item in removed[:6])
        if len(removed) > 6:
            lines.append(f"  ... and {len(removed) - 6} more")
    if changed:
        lines.append("- changed:")
        lines.extend(f"  {item}" for item in changed[:6])
        if len(changed) > 6:
            lines.append(f"  ... and {len(changed) - 6} more")
    if unchanged_count:
        lines.append(f"- matching descriptions: {unchanged_count} (payload content not compared)")
    if len(lines) == 1:
        lines.append("- no changes in descriptions")
    return lines


def _format_payload_inventory(
    *,
    payloads: Iterable[dict[str, Any]] | None,
    label: str,
) -> list[str]:
    payload_map = _normalize_payload_map(payloads)
    if not payload_map:
        return [f"{label}: none"]
    lines = [f"{label}:"]
    for key in sorted(payload_map):
        lines.append(f"- {_format_payload_label(payload_map[key])}")
    return lines


def _payload_summary_by_key(payloads: Iterable[dict[str, Any]] | None, port_key: str) -> str:
    normalized_key = str(port_key or "").strip()
    if not normalized_key:
        return "missing"
    for payload in (payloads or []):
        if not isinstance(payload, dict):
            continue
        if str(payload.get("port_key") or "").strip() != normalized_key:
            continue
        if not _payload_is_available(payload):
            return "missing"
        summary = str(payload.get("summary") or "").strip()
        return summary or "available"
    return "missing"


def _build_explanation_lines(current: dict[str, Any]) -> list[str]:
    debug = dict(current.get("debug") or {})
    input_payloads = list(current.get("input_payloads") or [])
    warnings = [str(item) for item in (current.get("warnings") or []) if str(item).strip()]
    lines: list[str] = []

    if "selected_branch" in debug:
        selected_branch = str(debug.get("selected_branch") or "").strip() or "unknown"
        condition = debug.get("condition")
        selected_port = ""
        fallback_port = ""
        node_type = str(current.get("type") or "").strip()
        if node_type == "if_image":
            selected_port = "true_image" if selected_branch == "true" else "false_image"
            fallback_port = "false_image" if selected_branch == "true" else "true_image"
        elif node_type == "if_mask":
            selected_port = "true_mask" if selected_branch == "true" else "false_mask"
            fallback_port = "false_mask" if selected_branch == "true" else "true_mask"
        selected_summary = _payload_summary_by_key(input_payloads, selected_port)
        explanation = f"Selected {selected_branch} branch"
        if condition is not None:
            explanation += f" because condition={condition}"
        if selected_port:
            explanation += f" ({selected_port}: {selected_summary})"
        lines.append(explanation)
        if debug.get("selected_branch_missing"):
            lines.append(
                "Selected branch produced no payload, and the opposite branch was intentionally not used."
            )
            if debug.get("alternate_branch_connected"):
                fallback_summary = _payload_summary_by_key(input_payloads, fallback_port)
                lines.append(
                    f"Opposite branch stayed inactive ({fallback_port}: {fallback_summary})."
                )
        elif debug.get("used_fallback"):
            fallback_summary = _payload_summary_by_key(input_payloads, fallback_port)
            lines.append(
                f"Legacy runtime used the opposite branch as a fallback ({fallback_port}: {fallback_summary})."
            )
        else:
            lines.append("Only the selected branch was used.")

    merge_policy = str(debug.get("merge_policy") or "").strip()
    if merge_policy:
        policy_text = {
            "average_blend": "both image branches were averaged together",
            "union_max": "both mask branches were unioned with max()",
            "branch_a_only": "only branch A had usable data",
            "branch_b_only": "only branch B had usable data",
            "branch_a_fallback": "branch A was kept as a fallback",
        }.get(merge_policy, merge_policy)
        branch_a = _payload_summary_by_key(input_payloads, "image_a")
        if branch_a == "missing":
            branch_a = _payload_summary_by_key(input_payloads, "mask_a")
        branch_b = _payload_summary_by_key(input_payloads, "image_b")
        if branch_b == "missing":
            branch_b = _payload_summary_by_key(input_payloads, "mask_b")
        lines.append(f"Merge policy: {policy_text}.")
        lines.append(f"Branch A input: {branch_a}")
        lines.append(f"Branch B input: {branch_b}")

    if "point_prompt" in debug:
        lines.append(f"Point prompt: {debug.get('point_prompt')}")
    if "value" in debug:
        lines.append(f"Value: {debug.get('value')}")
    if warnings:
        warning_excerpt = warnings[0]
        lines.append(f"Most relevant warning: {warning_excerpt}")
    return lines


def build_pinned_runtime_step_text(
    *,
    pinned_entry: dict[str, Any] | None,
    pinned_index: int | None = None,
    pinned_trace_len: int | None = None,
    current_entry: dict[str, Any] | None = None,
    current_index: int | None = None,
    current_trace_len: int | None = None,
    snapshot_matches: bool = True,
) -> str:
    if not isinstance(pinned_entry, dict) or not pinned_entry:
        return (
            "No pinned execution step.\n\n"
            "Select a concrete execution step and use 'Pin Step' to keep it here "
            "for comparison."
        )

    lines = ["Pinned Execution Step"]
    if pinned_index is not None and pinned_trace_len:
        lines.append(f"- pinned step: {int(pinned_index) + 1} / {int(pinned_trace_len)}")
    lines.append(f"- node: {pinned_entry.get('title') or pinned_entry.get('type') or 'node'}")
    lines.append(f"- role: {pinned_entry.get('trace_role') or 'node'}")
    runtime_summary = str(pinned_entry.get("runtime_summary") or "").strip()
    if runtime_summary:
        lines.append(f"- summary: {runtime_summary}")
    runtime_state = str(pinned_entry.get("runtime_state") or "").strip()
    if runtime_state:
        lines.append(f"- state: {runtime_state}")
    state_reason = str(pinned_entry.get("state_reason") or "").strip()
    if state_reason:
        lines.append(f"- reason: {state_reason}")
    if not snapshot_matches:
        lines.append("- note: pinned step comes from an older runtime snapshot")

    explanation_lines = _build_explanation_lines(pinned_entry)
    if explanation_lines:
        lines.append("")
        lines.append("Pinned explanation:")
        lines.extend(f"- {item}" for item in explanation_lines)

    warnings = list(pinned_entry.get("warnings") or [])
    if warnings:
        lines.append("")
        lines.append("Pinned warnings:")
        lines.extend(f"- {warning}" for warning in warnings)

    lines.append("")
    lines.extend(
        _format_payload_inventory(
            payloads=pinned_entry.get("input_payloads"),
            label="Pinned inputs",
        )
    )
    lines.append("")
    lines.extend(
        _format_payload_inventory(
            payloads=pinned_entry.get("output_payloads"),
            label="Pinned outputs",
        )
    )

    if isinstance(current_entry, dict) and current_entry:
        current_title = str(current_entry.get("title") or current_entry.get("type") or "current step")
        lines.append("")
        if current_index is not None and current_trace_len:
            lines.append(
                f"Compared with current step {int(current_index) + 1} / {int(current_trace_len)}: {current_title}"
            )
        else:
            lines.append(f"Compared with current step: {current_title}")
        lines.append("")
        lines.extend(
            _format_payload_changes(
                current_payloads=current_entry.get("input_payloads"),
                previous_payloads=pinned_entry.get("input_payloads"),
                label="Current inputs vs pinned",
            )
        )
        lines.append("")
        lines.extend(
            _format_payload_changes(
                current_payloads=current_entry.get("output_payloads"),
                previous_payloads=pinned_entry.get("output_payloads"),
                label="Current outputs vs pinned",
            )
        )
    return "\n".join(lines).strip()


def build_runtime_step_diff_text(panel, step_index: int | None) -> str:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return (
            "No advanced method-flow runtime snapshot yet.\n\n"
            "Run the graph once to compare payload changes between execution steps."
        )
    trace = list(snapshot.trace or [])
    if not trace:
        return "Runtime snapshot has no trace entries."
    if step_index is None:
        return (
            "Full trace view.\n\n"
            "Select a concrete execution step to inspect payload changes versus the previous step."
        )
    normalized_index = max(0, min(int(step_index), len(trace) - 1))
    current = dict(trace[normalized_index] or {})
    previous = dict(trace[normalized_index - 1] or {}) if normalized_index > 0 else {}
    lines = [
        "Step Diff / Explanation",
        f"- step: {normalized_index + 1} / {len(trace)}",
        f"- node: {current.get('title') or current.get('type') or 'node'}",
        f"- role: {current.get('trace_role') or 'node'}",
        "",
    ]
    if normalized_index == 0:
        lines.append("This is the first executed step in the visible execution trace.")
        lines.append("")
    else:
        previous_title = str(previous.get("title") or previous.get("type") or "previous step")
        lines.append(f"Previous step: {previous_title}")
        lines.append("")

    runtime_summary = str(current.get("runtime_summary") or "").strip()
    if runtime_summary:
        lines.append(f"Summary: {runtime_summary}")
    runtime_state = str(current.get("runtime_state") or "").strip()
    if runtime_state:
        lines.append(f"State: {runtime_state}")
    state_reason = str(current.get("state_reason") or "").strip()
    if state_reason:
        lines.append(f"Reason: {state_reason}")

    explanation_lines = _build_explanation_lines(current)
    if explanation_lines:
        lines.append("")
        lines.append("Explanation:")
        lines.extend(f"- {item}" for item in explanation_lines)

    warnings = list(current.get("warnings") or [])
    if warnings:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"- {warning}" for warning in warnings)

    lines.append("")
    lines.extend(
        _format_payload_changes(
            current_payloads=current.get("input_payloads"),
            previous_payloads=previous.get("input_payloads"),
            label="Inputs",
        )
    )
    lines.append("")
    lines.extend(
        _format_payload_changes(
            current_payloads=current.get("output_payloads"),
            previous_payloads=previous.get("output_payloads"),
            label="Outputs",
        )
    )
    return "\n".join(lines).strip()


def find_next_runtime_trace_step(
    panel,
    *,
    current_index: int | None,
    target: str,
) -> int | None:
    snapshot = get_last_method_flow_runtime_snapshot(panel)
    if snapshot is None:
        return None
    trace = list(snapshot.trace or [])
    if not trace:
        return None
    normalized_target = str(target or "").strip().lower()
    start_index = -1 if current_index is None else int(current_index)
    for index in range(start_index + 1, len(trace)):
        entry = dict(trace[index] or {})
        warnings = list(entry.get("warnings") or [])
        runtime_state = str(entry.get("runtime_state") or "").strip().lower()
        trace_role = str(entry.get("trace_role") or "").strip().lower()
        if normalized_target == "warning" and warnings:
            return index
        if normalized_target == "error" and (runtime_state == "error" or any("error" in str(item).lower() for item in warnings)):
            return index
        if normalized_target == "method" and trace_role == "method":
            return index
        if normalized_target == "control" and trace_role == "control":
            return index
    return None
