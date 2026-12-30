"""Bounded invocations of the existing lazy graph executor (no second engine)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import math
import time

import numpy as np

from vision.cv_algorithms.detection_records import copy_detection_records, detection_bbox
from ...methods.core.types import CVFrame, CVIssue, CVResult, CVResultStatus
from ...methods.core.spatial import CVSpatialUpdate, ensure_spatial_state, normalize_source_identity
from ...programmable.values import CVValuePayload
from ..trace_preview_budget import TracePreviewBudget
from ..result_binding import classify_result_payload_state
from .composition_contracts import compile_definition_body, validate_composition_params, validate_definition
from .control_contracts import evaluate_predicate
from screph_process.messages import translate

ROI_BATCH_SCHEMA = "screph.cv.roi_batch.v2"


class GraphBudgetExceeded(RuntimeError):
    pass


class CompositionFailure(ValueError):
    def __init__(self, message, *, runs=(), omitted=0, status=CVResultStatus.USER_CONFIG_ERROR):
        super().__init__(message)
        self.runs = list(runs)
        self.omitted = omitted
        self.status = status


@dataclass
class GraphBudget:
    max_steps: int = 10000
    max_pixels: int = 256_000_000
    max_result_bytes: int = 32 * 1024 * 1024
    steps: int = 0
    pixels: int = 0
    result_bytes: int = 0
    trace_runs: int = 0
    previews: TracePreviewBudget = field(default_factory=TracePreviewBudget)

    def step(self):
        self.steps += 1
        if self.steps > self.max_steps:
            raise GraphBudgetExceeded("Nested graph exceeded the shared 10000-step budget.")

    def image(self, image):
        if isinstance(image, np.ndarray):
            self.pixels += math.prod(image.shape[:2])
        if self.pixels > self.max_pixels:
            raise GraphBudgetExceeded("Nested graph exceeded the shared pixel budget.")

    def retain(self, value, depth=0):
        if depth > 32:
            raise GraphBudgetExceeded("Nested result depth limit exceeded.")
        if isinstance(value, np.ndarray):
            self.result_bytes += value.nbytes
        elif isinstance(value, str):
            self.result_bytes += len(value.encode("utf-8"))
        elif isinstance(value, dict):
            for key, item in value.items():
                self.retain(key, depth + 1)
                self.retain(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.retain(item, depth + 1)
        else:
            self.result_bytes += 8
        if self.result_bytes > self.max_result_bytes:
            raise GraphBudgetExceeded("Collected ROI results exceed 32 MiB; return smaller outputs or fewer objects.")


@dataclass
class GraphInvocation:
    sources: dict
    budget: GraphBudget
    deadline: float
    depth: int = 1
    owner_checkpoint: object = None
    targets: tuple[dict, ...] = ()

    def checkpoint(self):
        if self.owner_checkpoint is not None:
            self.owner_checkpoint()
        if time.monotonic() >= self.deadline:
            raise GraphBudgetExceeded("Nested graph timeout reached.")


@dataclass
class NestedExecution:
    """One nested execution cache, queried by the actual outer consumer."""
    read: Callable[[dict], tuple[object, CVFrame | None, list[dict]]]
    trace: list
    edges: dict


@dataclass
class CompositionResult:
    outputs: dict
    frames: dict
    runs: list
    omitted: int = 0
    stop_reason: str = "completed"
    request: Callable[[str], None] | None = None


def _invocation_frame(frame):
    result = frame.clone()
    result.metrics = {key: value for key, value in result.metrics.items()
                      if not key.startswith(("method_flow", "compiled_", "pipeline_steps"))}
    result.artifacts = {key: value for key, value in result.artifacts.items()
                        if not key.startswith(("method_flow", "compiled_", "pipeline_trace"))}
    return result


def execute_composition(node_type, params, inputs, input_frames, *, panel=None, checkpoint=None,
                        python_executable=None, invocation=None, budget=None, defer_outputs=False):
    from .lazy_runtime import run_lazy_method_flow_on_frame_traced
    from .graph_runtime import _frame_coherence_mismatch

    values = validate_composition_params(node_type, params, compile_body=False)
    definition, graph = validate_definition(values["definition"], compile_body=False)
    for entry in definition["parameters"]:
        if entry["key"] in values["arguments"]:
            next(node for node in graph.nodes if node.id == entry["node_id"]).params[entry["parameter"]] = values["arguments"][entry["key"]]
    targets = tuple(definition["outputs"])
    plan = compile_definition_body(graph, targets)
    parent_budget = invocation.budget if invocation is not None else budget or GraphBudget()
    deadline = time.monotonic() + values["timeout_ms"] / 1000
    if invocation is not None:
        deadline = min(deadline, invocation.deadline)
    depth = invocation.depth + 1 if invocation is not None else 1
    if depth > 4:
        raise GraphBudgetExceeded("Nested invocation depth exceeds four.")
    context = GraphInvocation({}, parent_budget, deadline, depth,
                              invocation.owner_checkpoint if invocation is not None else checkpoint, targets)
    runs, omitted = [], 0
    nodes = {node.id: node for node in graph.nodes}

    def invoke(arguments, frames, label, index):
        nonlocal omitted
        context.checkpoint()
        sources = {}
        for entry in definition["inputs"]:
            key = entry["key"]
            if key not in arguments or arguments[key] is None or frames.get(key) is None:
                raise CompositionFailure(f'Required nested input "{key}" is absent.', runs=runs, omitted=omitted)
            port = "image" if nodes[entry["node_id"]].node_type == "source_image" else "value"
            sources[entry["node_id"]] = {port: (arguments[key], frames[key])}
        body_frame = next((frames[entry["key"]] for entry in definition["inputs"] if entry["kind"] == "image"), next(iter(frames.values())))
        parent_budget.image(body_frame.working_image)
        context.sources = sources
        execution = run_lazy_method_flow_on_frame_traced(_invocation_frame(body_frame), graph, panel=panel,
            compiled_plan=plan, checkpoint=context.checkpoint, python_executable=python_executable, invocation=context)
        context.checkpoint()
        row = {"index": index, "label": label, "status": "ok", "outputs": [],
               "trace": execution.trace, "edge_payloads": []}
        if parent_budget.trace_runs < 64:
            parent_budget.trace_runs += 1
            runs.append(row)
        else:
            omitted += 1
        outputs, carriers = {}, {}

        def request(key):
            context.checkpoint()
            target = next(item for item in targets if item["key"] == key)
            value, carrier, issues = execution.read(target)
            context.checkpoint()
            row["edge_payloads"] = list(execution.edges.values())
            state = "error" if issues else classify_result_payload_state(value, kind=target["kind"]).value
            row["outputs"].append({**target, "state": state, **({"issues": issues} if issues else {})})
            if issues:
                issue = CVIssue.from_any(issues[0])
                row["status"] = issue.normalized_status().value
                raise CompositionFailure(issue.message, runs=runs, omitted=omitted, status=issue.normalized_status())
            outputs[key], carriers[key] = value, carrier

        if node_type == "graph_subgraph" and defer_outputs:
            return CompositionResult(outputs, carriers, runs, omitted, request=request)
        for target in targets:
            request(target["key"])
        return CompositionResult(outputs, carriers, runs, omitted)

    if node_type == "graph_subgraph":
        return invoke(inputs, input_frames, definition["title"], 0)

    image, image_frame = inputs.get("image"), input_frames.get("image")
    if not isinstance(image, np.ndarray) or image.ndim not in (2, 3) or not image.size or image_frame is None:
        raise ValueError("A nonempty image and its coordinate frame are required.")
    if node_type == "graph_repeat":
        current = image_frame
        outputs = {}
        previous_values = None
        stop_reason = "iteration_limit"
        for index in range(values["max_iterations"]):
            context.checkpoint()
            arguments = {"image": current.working_image, "item": CVValuePayload({"index": index, "previous": previous_values})}
            result = invoke(arguments, {key: current for key in arguments}, translate(
                "CVMessages",
                "Итерация {value}",
            ).format(value=index + 1), index)
            outputs, frames = result.outputs, result.frames
            current = frames["image"]
            payload = outputs.get("values")
            previous_values = payload.value if isinstance(payload, CVValuePayload) else None
            if values["stop_condition"] is not None:
                decision, _ = evaluate_predicate("condition_value", values["stop_condition"], {"values": payload})
                if decision:
                    stop_reason = "condition"
                    break
        return CompositionResult(outputs, frames, runs, omitted, stop_reason)

    mismatch = _frame_coherence_mismatch(input_frames)
    if mismatch:
        raise ValueError("ROI image and detections have incompatible source/coordinates.")
    identity = dict(normalize_source_identity(image_frame.data))
    if not identity:
        raise ValueError("ROI processing requires an explicit source identity.")
    records = copy_detection_records(inputs.get("detections"))
    if len(records) > values["max_items"]:
        raise ValueError("Object count exceeds the ROI limit; filter objects explicitly before this step.")
    state = ensure_spatial_state(image_frame.data, base_image=image_frame.base_image, current_image=image)
    from .roi_operations import check_detection_space

    object_ids, occurrences = [], {}
    for record in records:
        check_detection_space(record, identity, state)
        fingerprint = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:20]
        occurrence = occurrences.get(fingerprint, 0)
        occurrences[fingerprint] = occurrence + 1
        object_ids.append(record.get("id", f"roi:{fingerprint}:{occurrence}"))
    if len(object_ids) != len(set(object_ids)):
        raise ValueError("Duplicate object IDs make ROI results ambiguous.")
    height, width = image.shape[:2]
    results = []
    for index, (record, object_id) in enumerate(zip(records, object_ids)):
        context.checkpoint()
        x1, y1, x2, y2 = detection_bbox(record)
        padding = values["padding"]
        left, top = max(0, math.floor(x1) - padding), max(0, math.floor(y1) - padding)
        right, bottom = min(width, math.ceil(x2) + padding), min(height, math.ceil(y2) + padding)
        roi = {"bbox": [left, top, right, bottom], "bbox_format": "xyxy", "coordinate_space": "input_image_px", "spatial": state.to_data()}
        item = {"object_id": object_id, "index": index, "status": "ok", "roi": roi, "outputs": {}, "error": ""}
        try:
            if right <= left or bottom <= top:
                raise ValueError("Object ROI has no pixels inside the image.")
            crop = image[top:bottom, left:right].copy()
            update = CVSpatialUpdate.from_matrix([[1, 0, -left], [0, 1, -top], [0, 0, 1]], output_shape=crop.shape, reason="ROI map crop")
            crop_frame = image_frame.apply_result(CVResult(image=crop, spatial_update=update, replace_derived_payloads=True))
            roi["crop_spatial"] = crop_frame.data["spatial"]
            arguments = {"image": crop, "item": CVValuePayload({"object": record, "object_id": object_id, "index": index, "roi": roi})}
            result = invoke(arguments, {key: crop_frame for key in arguments}, f"{index + 1}: {object_id}", index)
            outputs, frames = result.outputs, result.frames
            item["outputs"] = {key: value.value if isinstance(value, CVValuePayload) else value for key, value in outputs.items()}
            item["output_spatial"] = {key: frame.data["spatial"] for key, frame in frames.items()}
        except (ValueError, TypeError) as exc:
            if values["on_error"] == "stop":
                raise CompositionFailure(f"ROI {object_id}: {exc}", runs=runs, omitted=omitted,
                    status=exc.status if isinstance(exc, CompositionFailure) else CVResultStatus.USER_CONFIG_ERROR) from exc
            item["status"], item["error"] = "error", str(exc)[:4096]
        parent_budget.retain(item)
        results.append(item)
    payload = CVValuePayload({"schema": ROI_BATCH_SCHEMA, "source_identity": identity, "items": results})
    return CompositionResult({"values": payload}, {"values": image_frame}, runs, omitted)
