from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from ..methods.core.registry import get_method_descriptor_by_step_type, get_pipeline_methods
from .models import PipelineSpec, StepSpec
from .registry import get_step_title

_KIND_ORDER = [
    "image",
    "mask",
    "contours",
    "detections",
    "elements",
    "text",
    "point_prompt",
    "preview",
    "metrics",
    "artifacts",
]

_KIND_LABELS = {
    "image": "image",
    "mask": "mask",
    "contours": "contours",
    "detections": "detections",
    "elements": "elements",
    "text": "text",
    "point_prompt": "point prompt",
    "preview": "preview",
    "metrics": "metrics",
    "artifacts": "artifacts",
}


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _sort_kinds(kinds: Set[str]) -> List[str]:
    def _key(kind: str) -> tuple[int, str]:
        try:
            return _KIND_ORDER.index(kind), kind
        except ValueError:
            return len(_KIND_ORDER), kind

    return sorted({str(k or "").strip() for k in (kinds or set()) if str(k or "").strip()}, key=_key)


def format_kind_list(kinds: Set[str]) -> str:
    ordered = _sort_kinds(set(kinds or set()))
    if not ordered:
        return "none"
    return ", ".join(_KIND_LABELS.get(kind, kind) for kind in ordered)


def _missing_input_hint(kind: str) -> str:
    mapping = {
        "mask": "Add an image -> mask step before it.",
        "contours": "Add a contours-producing step before it.",
        "point_prompt": "This step needs a point-prompt source.",
        "image": "A source image must exist before this step.",
    }
    return mapping.get(str(kind or "").strip(), "")


@dataclass
class StepCompatibilityReport:
    step_id: str
    step_type: str
    enabled: bool = True
    available_before: Set[str] = field(default_factory=set)
    required_inputs: Set[str] = field(default_factory=set)
    optional_inputs: Set[str] = field(default_factory=set)
    outputs: Set[str] = field(default_factory=set)
    optional_outputs: Set[str] = field(default_factory=set)
    compatible: bool = True
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    adapters: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    invalidated_after: Set[str] = field(default_factory=set)
    available_after: Set[str] = field(default_factory=set)
    downstream_issues: List[str] = field(default_factory=list)
    downstream_warnings: List[str] = field(default_factory=list)


@dataclass
class CandidateCompatibilityReport:
    step_type: str
    available_before: Set[str] = field(default_factory=set)
    required_inputs: Set[str] = field(default_factory=set)
    optional_inputs: Set[str] = field(default_factory=set)
    outputs: Set[str] = field(default_factory=set)
    optional_outputs: Set[str] = field(default_factory=set)
    compatible: bool = True
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    adapters: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    invalidated_after: Set[str] = field(default_factory=set)
    available_after: Set[str] = field(default_factory=set)
    downstream_issues: List[str] = field(default_factory=list)
    downstream_warnings: List[str] = field(default_factory=list)


@dataclass
class _SimulatedSuffixStep:
    step_id: str
    step_type: str
    title: str
    compatible: bool = True
    missing_inputs: Set[str] = field(default_factory=set)
    placed_after_terminal: bool = False
    available_before: Set[str] = field(default_factory=set)
    available_after: Set[str] = field(default_factory=set)


def _base_available_kinds() -> Set[str]:
    return {"image"}


def _descriptor_ports(descriptor) -> tuple[Set[str], Set[str], Set[str], Set[str]]:
    required = {
        _normalize_kind(port.kind)
        for port in getattr(descriptor, "inputs", ())
        if not getattr(port, "optional", False)
    }
    optional_inputs = {
        _normalize_kind(port.kind)
        for port in getattr(descriptor, "inputs", ())
        if getattr(port, "optional", False)
    }
    outputs = {
        _normalize_kind(port.kind)
        for port in getattr(descriptor, "outputs", ())
        if not getattr(port, "optional", False)
    }
    optional_outputs = {
        _normalize_kind(port.kind)
        for port in getattr(descriptor, "outputs", ())
        if getattr(port, "optional", False)
    }
    return required, optional_inputs, outputs, optional_outputs


def _apply_state_transition(
    available_before: Set[str],
    outputs: Set[str],
) -> tuple[Set[str], Set[str]]:
    available_after = set(available_before or set())
    invalidated: Set[str] = set()

    if "mask" in outputs and "contours" in available_after and "contours" not in outputs:
        invalidated.add("contours")
        available_after.discard("contours")

    available_after.update(outputs)
    available_after.add("image")
    return available_after, invalidated


def _populate_report_messages(
    report: StepCompatibilityReport | CandidateCompatibilityReport,
    descriptor,
) -> None:
    available_before = set(report.available_before or set())

    if "image" in report.required_inputs:
        if "mask" in available_before:
            report.adapters.append("Image input will use the current masked ROI.")
        else:
            report.notes.append("Image input will use the original ROI.")

    if "mask" in report.required_inputs and "mask" in available_before:
        report.notes.append("Consumes the current mask from an earlier step.")

    if "contours" in report.required_inputs and "contours" in available_before:
        report.notes.append("Consumes contours produced earlier in the chain.")

    if "point_prompt" in report.optional_inputs and "point_prompt" not in available_before:
        report.notes.append("Point prompt is optional and is usually absent in normal pipeline runs.")

    if report.optional_outputs:
        report.notes.append("May also emit: " + format_kind_list(report.optional_outputs))

    if bool(getattr(descriptor, "terminal_in_pipeline", False)):
        report.notes.append("This step ends the pipeline flow.")

    missing = {kind for kind in report.required_inputs if kind not in available_before}
    if missing:
        report.compatible = False
        report.issues.append("Missing inputs: " + format_kind_list(missing))
        for kind in _sort_kinds(missing):
            hint = _missing_input_hint(kind)
            if hint and hint not in report.notes:
                report.notes.append(hint)

    if "mask" in report.outputs and "contours" in available_before and "contours" not in report.outputs:
        report.warnings.append("Recomputes mask and invalidates contours from earlier steps.")


def _analyze_steps_prefix(
    spec: PipelineSpec,
    stop_before_index: Optional[int] = None,
) -> tuple[Set[str], bool]:
    available = _base_available_kinds()
    terminal_seen = False
    for idx, step in enumerate(spec.steps or []):
        if stop_before_index is not None and idx >= stop_before_index:
            break
        if not isinstance(step, StepSpec) or not bool(getattr(step, "enabled", True)):
            continue
        descriptor = get_method_descriptor_by_step_type(step.type)
        if descriptor is None:
            continue
        required, _optional_inputs, outputs, _optional_outputs = _descriptor_ports(descriptor)
        if required and not required.issubset(available):
            continue
        available, _invalidated = _apply_state_transition(available, outputs)
        if bool(getattr(descriptor, "terminal_in_pipeline", False)):
            terminal_seen = True
    return available, terminal_seen


def _simulate_suffix(
    spec: PipelineSpec,
    start_index: int,
    available_before: Set[str],
    terminal_seen: bool,
) -> Dict[str, _SimulatedSuffixStep]:
    statuses: Dict[str, _SimulatedSuffixStep] = {}
    available = set(available_before or set())
    after_terminal = bool(terminal_seen)

    for idx, step in enumerate(spec.steps or []):
        if idx < int(start_index):
            continue
        if not isinstance(step, StepSpec) or not bool(getattr(step, "enabled", True)):
            continue

        step_type = str(getattr(step, "type", "") or "")
        status = _SimulatedSuffixStep(
            step_id=str(getattr(step, "id", "") or ""),
            step_type=step_type,
            title=get_step_title(step_type),
            available_before=set(available),
            available_after=set(available),
        )
        statuses[status.step_id] = status

        descriptor = get_method_descriptor_by_step_type(step_type)
        if descriptor is None:
            status.compatible = False
            continue

        required, _optional_inputs, outputs, _optional_outputs = _descriptor_ports(descriptor)
        missing = {kind for kind in required if kind not in available}
        status.missing_inputs = set(missing)

        if after_terminal:
            status.compatible = False
            status.placed_after_terminal = True
            continue

        if missing:
            status.compatible = False
            continue

        available, _invalidated = _apply_state_transition(available, outputs)
        status.available_after = set(available)
        if bool(getattr(descriptor, "terminal_in_pipeline", False)):
            after_terminal = True

    return statuses


def analyze_pipeline_spec(spec: PipelineSpec) -> Dict[str, StepCompatibilityReport]:
    reports: Dict[str, StepCompatibilityReport] = {}
    available = _base_available_kinds()
    enabled_steps = [
        step
        for step in (spec.steps or [])
        if isinstance(step, StepSpec) and bool(getattr(step, "enabled", True))
    ]
    last_enabled_id = str(enabled_steps[-1].id) if enabled_steps else ""
    terminal_seen = False

    for step in (spec.steps or []):
        if not isinstance(step, StepSpec):
            continue

        descriptor = get_method_descriptor_by_step_type(step.type)
        report = StepCompatibilityReport(
            step_id=str(step.id or ""),
            step_type=str(step.type or ""),
            enabled=bool(getattr(step, "enabled", True)),
            available_before=set(available),
        )
        reports[report.step_id] = report

        if descriptor is None:
            report.compatible = False
            report.issues.append(f"Unknown step type: {step.type}")
            report.available_after = set(available)
            continue

        required, optional_inputs, outputs, optional_outputs = _descriptor_ports(descriptor)
        report.required_inputs = required
        report.optional_inputs = optional_inputs
        report.outputs = outputs
        report.optional_outputs = optional_outputs

        if not report.enabled:
            report.available_after = set(available)
            continue

        _populate_report_messages(report, descriptor)

        if terminal_seen:
            report.compatible = False
            report.issues.append("Placed after a terminal step.")

        if bool(getattr(descriptor, "terminal_in_pipeline", False)) and last_enabled_id:
            if str(step.id or "") != last_enabled_id:
                report.compatible = False
                report.issues.append("Terminal step must be last.")

        if report.compatible:
            available_after, invalidated = _apply_state_transition(available, outputs)
            report.invalidated_after = invalidated
            report.available_after = set(available_after)
            available = available_after
        else:
            report.available_after = set(available)

        if bool(getattr(descriptor, "terminal_in_pipeline", False)):
            terminal_seen = True

    return reports


def get_insertion_candidate_reports(
    spec: PipelineSpec,
    insert_index: int,
) -> Dict[str, CandidateCompatibilityReport]:
    available, terminal_seen = _analyze_steps_prefix(spec, stop_before_index=insert_index)
    baseline_suffix = _simulate_suffix(spec, insert_index, available, terminal_seen)
    reports: Dict[str, CandidateCompatibilityReport] = {}

    for method in get_pipeline_methods():
        descriptor = method.get_descriptor()
        step_type = str(getattr(method, "step_type", "") or "").strip()
        if not step_type:
            continue

        required, optional_inputs, outputs, optional_outputs = _descriptor_ports(descriptor)
        report = CandidateCompatibilityReport(
            step_type=step_type,
            available_before=set(available),
            required_inputs=required,
            optional_inputs=optional_inputs,
            outputs=outputs,
            optional_outputs=optional_outputs,
        )
        reports[step_type] = report

        _populate_report_messages(report, descriptor)

        if terminal_seen:
            report.compatible = False
            report.issues.append("Cannot insert after a terminal step.")

        if report.compatible:
            available_after, invalidated = _apply_state_transition(available, outputs)
            report.invalidated_after = invalidated
            report.available_after = set(available_after)
            candidate_suffix = _simulate_suffix(
                spec,
                insert_index,
                available_after,
                terminal_seen or bool(getattr(descriptor, "terminal_in_pipeline", False)),
            )
            for step_id, candidate_state in candidate_suffix.items():
                baseline_state = baseline_suffix.get(step_id)
                baseline_ok = bool(getattr(baseline_state, "compatible", True)) if baseline_state is not None else True
                if candidate_state.compatible or not baseline_ok:
                    continue
                if candidate_state.placed_after_terminal:
                    message = f'Would place downstream step "{candidate_state.title}" after a terminal step.'
                elif candidate_state.missing_inputs:
                    message = (
                        f'Would break downstream step "{candidate_state.title}": missing '
                        f'{format_kind_list(candidate_state.missing_inputs)}.'
                    )
                else:
                    message = f'Would break downstream step "{candidate_state.title}".'
                if message not in report.downstream_issues:
                    report.downstream_issues.append(message)
            if report.downstream_issues:
                report.compatible = False
                report.issues.extend(list(report.downstream_issues))
            elif report.invalidated_after:
                report.downstream_warnings.append(
                    "Downstream steps will see updated state: "
                    + format_kind_list(report.invalidated_after)
                    + "."
                )
                report.warnings.extend(
                    [msg for msg in report.downstream_warnings if msg not in report.warnings]
                )
        else:
            report.available_after = set(available)

    return reports


def get_compatible_step_types_for_insertion(spec: PipelineSpec, insert_index: int) -> Set[str]:
    reports = get_insertion_candidate_reports(spec, insert_index)
    return {
        step_type
        for step_type, report in reports.items()
        if bool(getattr(report, "compatible", False))
    }
