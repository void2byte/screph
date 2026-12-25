from __future__ import annotations

from typing import Any, Iterable, List, Tuple

from ..compatibility import format_kind_list


_FAMILY_LABELS = {
    "image_to_mask": "image -> mask",
    "image_to_contours": "image -> contours",
    "image_to_detections": "image -> detections",
    "image_to_elements": "image -> elements",
    "image_to_text": "image -> text",
    "prompt_segmentation": "point prompt",
    "mask_to_mask": "mask -> mask",
    "mask_to_contours": "mask -> contours",
    "general": "general",
}


def _normalize(value: Any) -> str:
    return str(getattr(value, "value", value) or "").strip()


def format_family_label(family: Any) -> str:
    key = _normalize(family)
    return _FAMILY_LABELS.get(key, key or "general")


def format_port_label(port: Any, *, compact: bool = False) -> str:
    key = str(getattr(port, "key", "") or "").strip()
    label = str(getattr(port, "label", "") or "").strip()
    optional = bool(getattr(port, "optional", False))

    if compact:
        text = key or label or "unknown"
    else:
        if label and key:
            normalized_label = label.replace("_", " ").strip().lower()
            normalized_key = key.replace("_", " ").strip().lower()
            text = label if normalized_label == normalized_key else f"{label} ({key})"
        else:
            text = label or key or "unknown"

    if optional:
        text += "?"
    return text


def format_ports_list(ports: Iterable[Any], *, compact: bool = False) -> str:
    rendered = [format_port_label(port, compact=compact) for port in (ports or ()) if port is not None]
    return ", ".join(rendered) if rendered else "none"


def format_descriptor_io_signature(descriptor: Any, *, compact: bool = False) -> str:
    inputs = format_ports_list(getattr(descriptor, "inputs", ()), compact=compact)
    outputs = format_ports_list(getattr(descriptor, "outputs", ()), compact=compact)
    return f"{inputs} -> {outputs}"


def format_descriptor_flags(descriptor: Any) -> str:
    flags: List[str] = []
    if bool(getattr(descriptor, "pipeline_only", False)):
        flags.append("pipeline-only")
    if bool(getattr(descriptor, "terminal_in_pipeline", False)):
        flags.append("terminal")
    if bool(getattr(descriptor, "supports_point_prompt", False)):
        flags.append("point-prompt")
    return ", ".join(flags) if flags else ""


def build_descriptor_detail_rows(descriptor: Any, compatibility: Any = None) -> List[Tuple[str, str]]:
    rows: List[Tuple[str, str]] = []
    if descriptor is None:
        return rows

    inputs = tuple(getattr(descriptor, "inputs", ()) or ())
    outputs = tuple(getattr(descriptor, "outputs", ()) or ())
    required_inputs = tuple(port for port in inputs if not bool(getattr(port, "optional", False)))
    optional_inputs = tuple(port for port in inputs if bool(getattr(port, "optional", False)))
    required_outputs = tuple(port for port in outputs if not bool(getattr(port, "optional", False)))
    optional_outputs = tuple(port for port in outputs if bool(getattr(port, "optional", False)))

    rows.append(("Family", format_family_label(getattr(descriptor, "family", ""))))
    rows.append(("Contract", format_descriptor_io_signature(descriptor, compact=True)))

    if required_inputs:
        rows.append(("Required inputs", format_ports_list(required_inputs, compact=False)))
    if optional_inputs:
        rows.append(("Optional inputs", format_ports_list(optional_inputs, compact=False)))
    if required_outputs:
        rows.append(("Outputs", format_ports_list(required_outputs, compact=False)))
    if optional_outputs:
        rows.append(("Optional outputs", format_ports_list(optional_outputs, compact=False)))

    flags = format_descriptor_flags(descriptor)
    if flags:
        rows.append(("Flags", flags))

    if compatibility is None:
        return rows

    available_before = set(getattr(compatibility, "available_before", set()) or set())
    available_after = set(getattr(compatibility, "available_after", set()) or set())
    invalidated_after = set(getattr(compatibility, "invalidated_after", set()) or set())
    issues = list(getattr(compatibility, "issues", []) or [])
    warnings = list(getattr(compatibility, "warnings", []) or [])
    adapters = list(getattr(compatibility, "adapters", []) or [])
    notes = list(getattr(compatibility, "notes", []) or [])
    downstream_issues = list(getattr(compatibility, "downstream_issues", []) or [])
    downstream_warnings = list(getattr(compatibility, "downstream_warnings", []) or [])

    rows.append(("Available before", format_kind_list(available_before)))
    rows.append(("Available after", format_kind_list(available_after)))
    if invalidated_after:
        rows.append(("Invalidates", format_kind_list(invalidated_after)))
    if issues:
        rows.append(("Issues", "; ".join(issues)))
    if warnings:
        rows.append(("Warnings", "; ".join(warnings)))
    if adapters:
        rows.append(("Adapters", "; ".join(adapters)))
    if notes:
        rows.append(("Notes", "; ".join(notes)))
    if downstream_issues:
        rows.append(("Downstream issues", "; ".join(downstream_issues)))
    if downstream_warnings:
        rows.append(("Downstream warnings", "; ".join(downstream_warnings)))

    return rows


def build_descriptor_tooltip(descriptor: Any, compatibility: Any = None) -> str:
    rows = build_descriptor_detail_rows(descriptor, compatibility=compatibility)
    return "\n".join(f"{label}: {value}" for label, value in rows if str(value or "").strip())
