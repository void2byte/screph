"""Bounded CPU runs through the normal compiled CV engines."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import platform
import time
import uuid
from typing import Any

import cv2
import numpy as np

from ..methods.core.types import CVFrame, is_problem_status
from ..pipeline.compiler import compile_pipeline_spec
from ..pipeline.engine import run_pipeline_on_frame_traced
from ..pipeline.method_graph_ui.compiler import compile_graph_spec
from ..pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from .contracts import CVFrozenInput, CVVariantCase, MAX_RESULTS_BYTES

# Deliberate, local CPU subset. No SDK/model/side-effect method is implicitly run.
CPU_METHODS = frozenset({
    "adaptive_threshold", "canny", "hsv_mask", "morph", "extract_contours",
    "connected_components", "shape_analyze", "line_rect_layout", "contours_detect",
    "preprocess_grayscale", "preprocess_brightness_contrast", "preprocess_gamma",
    "preprocess_gaussian_blur", "preprocess_median_blur", "preprocess_clahe",
    "invert_mask", "apply_mask_to_image",
})
MAX_RUN_HISTORY = 256


def preflight_case(case: CVVariantCase):
    if case.runtime_kind == "linear":
        spec = case.linear_spec()
        plan = compile_pipeline_spec(spec)
        method_types = [op.step_type for op in plan.operations]
    else:
        spec = case.graph_spec()
        if spec.execution_family != "frame":
            raise ValueError("Only stateless frame graphs can be compared in this lab.")
        plan = compile_graph_spec(spec)
        method_types = [node.node_type for node in plan.nodes if node.role == "method"]
        for node in plan.nodes:
            if (node.role == "source" and node.node_type != "source_image"
                    and any(edge.source_node_id == node.node_id for edge in plan.edges)):
                raise ValueError(f"Unsupported external input: {node.node_type}.")
    if not plan.compatible:
        issue = getattr(plan, "issue_message", "") or "; ".join(getattr(plan, "issues", ()))
        raise ValueError(f"Variant cannot be compiled: {issue}")
    unsupported = sorted(set(method_types) - CPU_METHODS)
    if unsupported:
        raise ValueError("Frame lab CPU support is unavailable for: " + ", ".join(unsupported))
    if not method_types or len(method_types) > 32:
        raise ValueError("A variant requires 1–32 CPU method steps.")
    return spec, plan


@dataclass
class CVCaseRun:
    case_id: str
    input_id: str
    case_digest: str
    input_digest: str
    state: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    compiled_digest: str = ""
    elapsed_ms: float = 0.0
    frame: CVFrame | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    environment: dict[str, str] = field(default_factory=dict)
    case_snapshot: dict[str, Any] = field(default_factory=dict)

    def matches(self, case: CVVariantCase, value: CVFrozenInput) -> bool:
        return (self.case_id == case.case_id and self.input_id == value.input_id
                and self.case_digest == case.spec_digest and self.input_digest == value.sha256)


def result_nbytes(value, seen=None) -> int:
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    if isinstance(value, np.ndarray):
        return int(value.nbytes)
    from PySide6.QtGui import QImage
    if isinstance(value, QImage):
        return int(value.sizeInBytes())
    if isinstance(value, dict):
        return sum(result_nbytes(item, seen) for item in value.values())
    if isinstance(value, (tuple, list)):
        return sum(result_nbytes(item, seen) for item in value)
    if isinstance(value, CVFrame):
        return result_nbytes(vars(value), seen)
    return 0


def execute_case(case: CVVariantCase, value: CVFrozenInput, *, checkpoint=None) -> CVCaseRun:
    spec, plan = preflight_case(case)
    if checkpoint is not None:
        checkpoint()
    # Native methods may mutate their inputs; each job receives its own pixels.
    frame = CVFrame.from_roi_image(value.image().copy(), source_identity={
        "variant_input_id": value.input_id, "content_sha256": value.sha256,
    })
    started = time.perf_counter()
    run = CVCaseRun(case.case_id, value.input_id, case.spec_digest, value.sha256,
                    "running", compiled_digest=plan.plan_digest,
                    case_snapshot=asdict(case),
                    environment={"python": platform.python_version(), "opencv": cv2.__version__,
                                 "numpy": np.__version__, "device": "cpu"})
    runner = run_pipeline_on_frame_traced if case.runtime_kind == "linear" else run_method_flow_on_frame_traced
    result, trace = runner(frame, spec, compiled_plan=plan, checkpoint=checkpoint)
    if checkpoint is not None:
        checkpoint()
    if result_nbytes((result, trace)) > MAX_RESULTS_BYTES:
        raise ValueError("A result/trace exceeds the 128 MiB study budget.")
    run.frame, run.trace = result, trace
    run.elapsed_ms = (time.perf_counter() - started) * 1000
    run.state = "failed" if is_problem_status(result.normalized_status()) else "completed"
    run.error = "; ".join(issue.message for issue in result.normalized_issues()) if run.state == "failed" else ""
    return run


@dataclass(frozen=True)
class CVVariantComparison:
    comparable: bool
    channel: str
    reason: str = ""
    difference: np.ndarray | None = field(default=None, compare=False)
    changed_values: int = 0
    total_values: int = 0
    mean_absolute_difference: float = 0.0


def compare_runs(left: CVCaseRun, right: CVCaseRun, channel: str = "mask") -> CVVariantComparison:
    if channel not in {"image", "mask", "contours", "detections", "elements", "text"}:
        raise ValueError("Unknown result channel.")
    if left.input_id != right.input_id or left.input_digest != right.input_digest:
        return CVVariantComparison(False, channel, "Different frozen inputs.")
    if left.state != "completed" or right.state != "completed" or left.frame is None or right.frame is None:
        return CVVariantComparison(False, channel, "A run is incomplete or failed.")
    a, b = (dict(frame.artifacts.get("compiled_result_values") or {}).get("result:" + channel)
            for frame in (left.frame, right.frame))
    if a is None or b is None:
        return CVVariantComparison(False, channel, "Output absent; absence is not an empty output.")
    if channel not in {"image", "mask"}:
        return CVVariantComparison(False, channel, "Structured values are available in the existing inspector; numerical matching is not defined.")
    if not isinstance(a, np.ndarray) or not isinstance(b, np.ndarray):
        return CVVariantComparison(False, channel, "Output is not a typed pixel array.")
    if a.shape != b.shape or a.dtype != b.dtype:
        return CVVariantComparison(False, channel, "Output geometry or dtype differs.")
    from ..methods.core.spatial import ensure_spatial_state
    spaces = [ensure_spatial_state(frame.data, base_image=frame.base_image,
                                  current_image=frame.working_image) for frame in (left.frame, right.frame)]
    keys = ("base_to_current", "current_to_base", "base_shape", "current_shape")
    if any(spaces[0].to_data()[key] != spaces[1].to_data()[key] for key in keys):
        return CVVariantComparison(False, channel, "Output coordinate mapping differs.")
    delta = np.abs(a.astype(np.float64) - b.astype(np.float64))
    if not np.isfinite(delta).all():
        return CVVariantComparison(False, channel, "Non-finite output values.")
    return CVVariantComparison(True, channel, difference=delta,
                               changed_values=int(np.count_nonzero(delta)), total_values=int(delta.size),
                               mean_absolute_difference=float(delta.mean()) if delta.size else 0.0)


def ablate_case(case: CVVariantCase, step_ids: tuple[str, ...], label: str) -> CVVariantCase:
    """Compile the altered case; ambiguous graph rewiring is never invented."""
    from .contracts import _object_json
    candidate = case.duplicate(label)
    if case.runtime_kind == "graph":
        from ..pipeline.method_graph_ui.models import GraphEdgeSpec, GraphNodeRole
        from ..methods.core.registry import get_method_by_step_type
        graph = case.graph_spec()
        for node_id in step_ids:
            node = next((n for n in graph.nodes if n.id == node_id), None)
            if node is None or node.role != GraphNodeRole.METHOD:
                raise ValueError("Select an existing method node for ablation.")
            method = get_method_by_step_type(node.node_type, cv_mode=graph.cv_mode)
            if method is None or method.get_descriptor().changes_geometry:
                raise ValueError("This node requires an explicit coordinate-preserving bypass.")
            incoming = [edge for edge in graph.edges if edge.enabled and edge.target_node_id == node_id]
            outgoing = [edge for edge in graph.edges if edge.enabled and edge.source_node_id == node_id]
            replacements = []
            for edge in outgoing:
                output = next((port for port in node.outputs if port.key == edge.source_port_key), None)
                candidates = [item for item in incoming if output is not None and any(
                    port.key == item.target_port_key and port.kind == output.kind for port in node.inputs)]
                if len(candidates) != 1:
                    raise ValueError("Graph bypass is ambiguous; connect compatible ports explicitly in the graph editor.")
                source = candidates[0]
                replacements.append(GraphEdgeSpec(uuid.uuid4().hex, source.source_node_id, source.source_port_key,
                                                   edge.target_node_id, edge.target_port_key,
                                                   input_order=edge.input_order))
            graph.nodes = [n for n in graph.nodes if n.id != node_id]
            graph.edges = [edge for edge in graph.edges if edge.source_node_id != node_id and edge.target_node_id != node_id] + replacements
        candidate = CVVariantCase.capture(label, case.linear_spec(), graph, runtime_kind="graph",
                                          case_id=candidate.case_id, parent_case_id=case.case_id,
                                          change_json=_object_json({"removed_nodes": list(step_ids)}))
        preflight_case(candidate)
        return candidate
    spec = case.linear_spec()
    selected = set(step_ids)
    if not selected or not selected <= {item.id for item in spec.steps}:
        raise ValueError("Select existing method steps for ablation.")
    plan = compile_pipeline_spec(spec)
    for op in plan.operations:
        if op.operation_id in selected:
            required, output = set(op.required_inputs), set(op.outputs)
            if not required <= output or op.invalidated_after:
                raise ValueError("This stage cannot be bypassed without an explicit compatible connection.")
    spec.steps = [item for item in spec.steps if item.id not in selected]
    from ..pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
    graph = pipeline_spec_to_graph_spec(spec)
    candidate = CVVariantCase.capture(label, spec, graph, case_id=candidate.case_id,
                                      parent_case_id=case.case_id,
                                      change_json=_object_json({"removed_steps": list(step_ids)}))
    preflight_case(candidate)
    return candidate
