"""Headless execution of ActionCvPlan objects through the linear CV pipeline."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..deterministic.roi import ActionRoiConfig, build_click_roi
from ..domain.coordinates import CAPTURE_FRAME_PX, Point, Rect
from ..domain.manifests import (
    ActionCvArtifactLayout,
    compact_action_artifact_filename as _compact_artifact_filename,
    compact_action_path_name as _compact_path_name,
)
from ..domain.models import (
    ActionBundle,
    ActionCvDiagnostic,
    ActionCvPlan,
    ActionCvRun,
    ActionTargetCandidate,
)
from ...app_mode import AppMode, parse_app_mode
from ...methods.core.registry import (
    get_method_by_step_type,
    get_method_descriptor_by_step_type,
)
from ...methods.core.types import CVExecutionContext, CVExecutionMode, CVFrame
from ...pipeline.engine import run_pipeline_on_frame_traced
from ...pipeline.models import PipelineSpec, StepSpec, canonicalize_pipeline_spec
from ...pipeline.registry import merge_params_with_defaults


@dataclass(frozen=True)
class ActionCvPlanRunnerConfig:
    default_roi: ActionRoiConfig = ActionRoiConfig()
    max_candidates: int = 12
    min_mask_area_px: int = 12
    cv_mode: AppMode | str = AppMode.GENERAL


@dataclass(frozen=True)
class ActionCvPlanRunResult:
    bundle: ActionBundle
    plan: ActionCvPlan
    run: ActionCvRun
    diagnostics: tuple[ActionCvDiagnostic, ...]

    @property
    def candidates(self) -> tuple[ActionTargetCandidate, ...]:
        return self.run.candidates

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.bundle.action_id,
            "plan": self.plan.to_dict(),
            "run": self.run.to_dict(),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class _ExecutablePlanStep:
    id: str
    type: str
    enabled: bool
    params: dict[str, Any]
    supports_point_prompt: bool = False


@dataclass(frozen=True)
class ActionCvPlanRunner:
    session_dir: Path
    layout: ActionCvArtifactLayout
    config: ActionCvPlanRunnerConfig = ActionCvPlanRunnerConfig()

    def run_plan(
        self,
        bundle: ActionBundle,
        plan: ActionCvPlan,
        *,
        write_artifacts: bool = False,
    ) -> ActionCvPlanRunResult:
        diagnostics: list[ActionCvDiagnostic] = []
        run_id = f"plan_{_safe_name(plan.plan_id or bundle.action_id)}_000001"
        artifact_refs: dict[str, str] = {}
        try:
            cv_mode = self._plan_cv_mode(plan)
        except ValueError as exc:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_cv_mode_invalid",
                    message=str(exc),
                    severity="error",
                    action_id=plan.action_id or bundle.action_id,
                    event_id=bundle.event.event_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        executable_steps = self._resolve_steps(plan, diagnostics, cv_mode=cv_mode)
        if executable_steps is None:
            return self._empty_result(bundle, plan, run_id, diagnostics)
        uses_point_prompt = any(
            step.enabled and step.supports_point_prompt for step in executable_steps
        )

        frame_ref = bundle.primary_frame()
        if frame_ref is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_frame_missing",
                    message="No action frame is available for plan execution.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        image_path = _resolve_frame_path(frame_ref.path, self.session_dir, self.layout)
        if image_path is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_frame_path_missing",
                    message="Primary action frame has no materialized image path.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        cv2, np = _import_cv()
        if cv2 is None or np is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="opencv_unavailable",
                    message="OpenCV and NumPy are required for headless CV plan execution.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_image_load_failed",
                    message="OpenCV could not read the primary action frame image.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                    details={"path": str(image_path)},
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        height, width = image.shape[:2]
        point = bundle.target_point(CAPTURE_FRAME_PX)
        roi = self._resolve_roi(plan, point, width, height, bundle, diagnostics)
        if roi is None:
            return self._empty_result(bundle, plan, run_id, diagnostics)

        x, y, w, h = _rect_to_ints(roi)
        crop = image[y : y + h, x : x + w]
        frame = CVFrame.from_roi_image(crop)
        if point is not None:
            frame.set_point_prompt(int(round(point.x - roi.x)), int(round(point.y - roi.y)))
        elif uses_point_prompt:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_point_prompt_missing",
                    message="Point-prompt CV steps require an action point.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        try:
            if uses_point_prompt:
                final_frame, trace = self._run_mixed_point_prompt_plan(
                    frame,
                    executable_steps,
                    cv_mode=cv_mode,
                )
            else:
                spec = self._pipeline_spec_from_steps(executable_steps, cv_mode=cv_mode)
                final_frame, trace = run_pipeline_on_frame_traced(frame, spec, panel=None)
        except Exception as exc:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_pipeline_execution_failed",
                    message=str(exc),
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                )
            )
            return self._empty_result(bundle, plan, run_id, diagnostics)

        trace_payload = _trace_payload(trace)
        candidates = self._candidates_from_frame(
            final_frame,
            bundle=bundle,
            plan=plan,
            run_id=run_id,
            roi=roi,
            point=point,
            frame_phase=frame_ref.phase,
            frame_id=frame_ref.frame_id,
            image_ref=frame_ref.path,
            source_label=(
                "headless_point_prompt" if uses_point_prompt else "headless_pipeline"
            ),
        )
        status = "needs_review" if candidates else "cv_done_no_candidates"
        if not candidates:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_no_candidates",
                    message="Pipeline executed but did not produce target candidates.",
                    severity="warning",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame_ref.frame_id,
                )
            )

        run_dir = self.layout.run_dir(bundle.action_id)
        if write_artifacts:
            run_dir.mkdir(parents=True, exist_ok=True)
            self.layout.plans_dir.mkdir(parents=True, exist_ok=True)
            plan_path = self.layout.plan_path(plan.plan_id)
            run_token = _compact_path_name(run_id)
            candidates_path = run_dir / _compact_artifact_filename(
                f"candidates.{run_token}",
                extension="jsonl",
            )
            overlay_path = run_dir / _compact_artifact_filename(
                f"overlay.{run_token}",
                extension="png",
            )
            candidate_mask_path = run_dir / _compact_artifact_filename(
                f"candidate_bbox_mask.{run_token}",
                extension="png",
            )
            trace_path = run_dir / _compact_artifact_filename(
                f"method_trace.{run_token}",
                extension="json",
            )
            plan_path.write_text(
                json.dumps(plan.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            _write_jsonl(candidates_path, [candidate.to_dict() for candidate in candidates])
            self._write_overlay(image, point, candidates, overlay_path)
            self._write_candidate_bbox_mask(
                image.shape[:2],
                candidates,
                candidate_mask_path,
            )
            trace_path.write_text(
                json.dumps(trace_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            artifact_refs.update(
                {
                    "plan": _relative_path(plan_path, self.layout.root),
                    "candidates": _relative_path(candidates_path, self.layout.root),
                    "overlay": _relative_path(overlay_path, self.layout.root),
                    "candidate_bbox_mask": _relative_path(
                        candidate_mask_path,
                        self.layout.root,
                    ),
                    "method_trace": _relative_path(trace_path, self.layout.root),
                }
            )

        run = ActionCvRun(
            run_id=run_id,
            action_id=bundle.action_id,
            plan_id=plan.plan_id,
            status=status,
            candidates=tuple(candidates),
            artifact_refs=artifact_refs,
            diagnostics=tuple(diagnostics),
        )
        if write_artifacts:
            run_path = run_dir / _compact_artifact_filename(
                run_id,
                extension="json",
            )
            run_path.write_text(
                json.dumps(run.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._write_summary(bundle, plan, run, diagnostics)

        return ActionCvPlanRunResult(
            bundle=bundle,
            plan=plan,
            run=run,
            diagnostics=tuple(diagnostics),
        )

    def _plan_cv_mode(self, plan: ActionCvPlan) -> AppMode:
        parameters = dict(getattr(plan, "parameters", {}) or {})
        raw_mode = parameters.get("cv_mode", self.config.cv_mode)
        return parse_app_mode(raw_mode)

    def _resolve_steps(
        self,
        plan: ActionCvPlan,
        diagnostics: list[ActionCvDiagnostic],
        *,
        cv_mode: AppMode,
    ) -> tuple[_ExecutablePlanStep, ...] | None:
        steps: list[_ExecutablePlanStep] = []
        for index, item in enumerate(plan.steps, start=1):
            step = dict(item or {})
            step_type = str(step.get("step_type") or step.get("type") or "").strip()
            step_id = str(step.get("step_id") or step.get("id") or f"step_{index:03d}")
            if not step_type:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="plan_step_type_missing",
                        message="Plan step has no executable step_type.",
                        severity="error",
                        action_id=plan.action_id,
                        details={"step_index": index, "step": step},
                    )
                )
                continue
            descriptor = get_method_descriptor_by_step_type(step_type, cv_mode=cv_mode)
            if descriptor is None:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="plan_step_type_unknown",
                        message=f"Unknown CV pipeline step_type: {step_type}",
                        severity="error",
                        action_id=plan.action_id,
                        details={"step_index": index, "step_type": step_type},
                    )
                )
                continue
            if not bool(getattr(descriptor, "supports_pipeline", False)):
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="plan_step_not_pipeline_supported",
                        message=f"CV step_type does not support pipeline mode: {step_type}",
                        severity="error",
                        action_id=plan.action_id,
                        details={"step_index": index, "step_type": step_type},
                    )
                )
                continue
            steps.append(
                _ExecutablePlanStep(
                    id=step_id,
                    type=step_type,
                    enabled=bool(step.get("enabled", True)),
                    params=dict(step.get("params", {}) or {}),
                    supports_point_prompt=bool(
                        getattr(descriptor, "supports_point_prompt", False)
                    ),
                )
            )
        if not steps:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_has_no_executable_steps",
                    message="Action CV plan has no executable pipeline steps.",
                    severity="error",
                    action_id=plan.action_id,
                )
            )
            return None
        return tuple(steps)

    def _pipeline_spec_from_steps(
        self,
        steps: tuple[_ExecutablePlanStep, ...] | list[_ExecutablePlanStep],
        *,
        cv_mode: AppMode,
    ) -> PipelineSpec:
        return canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=cv_mode,
                steps=[
                    StepSpec(
                        id=step.id,
                        type=step.type,
                        enabled=step.enabled,
                        params=dict(step.params or {}),
                    )
                    for step in steps
                ]
            )
        )

    def _run_mixed_point_prompt_plan(
        self,
        frame: CVFrame,
        steps: tuple[_ExecutablePlanStep, ...],
        *,
        cv_mode: AppMode,
    ) -> tuple[CVFrame, list[dict[str, Any]]]:
        state_frame = frame.clone()
        if state_frame.base_image is None:
            state_frame.base_image = state_frame.working_image

        trace: list[dict[str, Any]] = []
        linear_chunk: list[_ExecutablePlanStep] = []

        def flush_linear_chunk() -> None:
            nonlocal state_frame
            if not linear_chunk:
                return
            spec = self._pipeline_spec_from_steps(linear_chunk, cv_mode=cv_mode)
            state_frame, chunk_trace = run_pipeline_on_frame_traced(
                state_frame,
                spec,
                panel=None,
            )
            for row in chunk_trace:
                row.setdefault("execution_mode", CVExecutionMode.PIPELINE.value)
                trace.append(row)
            linear_chunk.clear()

        for step in steps:
            if not step.enabled:
                continue
            if not step.supports_point_prompt:
                linear_chunk.append(step)
                continue

            flush_linear_chunk()
            state_frame, point_trace = self._run_point_prompt_step(
                state_frame,
                step,
                trace_index=len(trace) + 1,
                cv_mode=cv_mode,
            )
            trace.append(point_trace)

        flush_linear_chunk()
        return state_frame, trace

    def _run_point_prompt_step(
        self,
        frame: CVFrame,
        step: _ExecutablePlanStep,
        *,
        trace_index: int,
        cv_mode: AppMode,
    ) -> tuple[CVFrame, dict[str, Any]]:
        method = get_method_by_step_type(step.type, cv_mode=cv_mode)
        if method is None:
            raise ValueError(f"Unknown CV pipeline step_type: {step.type}")

        step_frame = frame.clone()
        if step_frame.base_image is None:
            step_frame.base_image = step_frame.working_image
        params = merge_params_with_defaults(
            step.type,
            dict(step.params or {}),
            cv_mode=cv_mode,
        )
        point = step_frame.get_point_prompt()
        descriptor = method.get_descriptor()

        t0 = time.perf_counter()
        result = method.run_node_result(
            step_frame,
            params,
            context=CVExecutionContext(
                mode=CVExecutionMode.POINT_PROMPT,
                panel=None,
                step_id=str(step.id or ""),
                step_type=step.type,
            ),
        )
        dt_ms = (time.perf_counter() - t0) * 1000
        next_frame = step_frame.apply_result(result, merge_metrics=True)
        next_frame.base_image = step_frame.base_image

        return next_frame, {
            "idx": trace_index,
            "id": step.id,
            "type": step.type,
            "family": str(
                getattr(
                    getattr(descriptor, "family", ""),
                    "value",
                    getattr(descriptor, "family", ""),
                )
                or ""
            ),
            "io": method.get_io_signature(),
            "execution_mode": CVExecutionMode.POINT_PROMPT.value,
            "point_prompt": point.as_tuple() if point is not None else None,
            "ms": round(dt_ms, 2),
            "mask_cov": round(_mask_coverage(next_frame.mask), 4),
            "qimg": getattr(result, "preview_qimg", None),
        }

    def _resolve_roi(
        self,
        plan: ActionCvPlan,
        point: Point | None,
        frame_width: int,
        frame_height: int,
        bundle: ActionBundle,
        diagnostics: list[ActionCvDiagnostic],
    ) -> Rect | None:
        roi = plan.roi
        if roi is None:
            if point is None:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="plan_roi_and_action_point_missing",
                        message=(
                            "Plan has no ROI and the action has no point for "
                            "default click ROI construction."
                        ),
                        severity="error",
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                    )
                )
                return None
            return build_click_roi(
                point,
                frame_width=frame_width,
                frame_height=frame_height,
                config=self.config.default_roi,
            )
        if roi.space != CAPTURE_FRAME_PX:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_roi_space_unsupported",
                    message=f"Plan ROI must use capture_frame_px, got {roi.space!r}.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                )
            )
            return None
        clamped = _clamp_rect(roi, frame_width, frame_height)
        if clamped != roi:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="plan_roi_clamped_to_frame",
                    message="Plan ROI extended outside the frame and was clamped.",
                    severity="warning",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    details={"requested": roi.to_dict(), "clamped": clamped.to_dict()},
                )
            )
        return clamped

    def _candidates_from_frame(
        self,
        frame: CVFrame,
        *,
        bundle: ActionBundle,
        plan: ActionCvPlan,
        run_id: str,
        roi: Rect,
        point: Point | None,
        frame_phase: str,
        frame_id: str,
        image_ref: str,
        source_label: str = "headless_pipeline",
    ) -> tuple[ActionTargetCandidate, ...]:
        raw: list[tuple[str, Rect, float, dict[str, Any]]] = []
        raw.extend(_boxes_from_contours(frame.contours, roi))
        raw.extend(_boxes_from_mask(frame.mask, roi, self.config.min_mask_area_px))
        raw.extend(_boxes_from_structured_payload(frame.elements, roi, "elements"))
        raw.extend(_boxes_from_structured_payload(frame.detections, roi, "detections"))
        if not raw and isinstance(frame.metrics, dict):
            raw.extend(_boxes_from_structured_payload(frame.metrics.get("elements"), roi, "elements"))
            raw.extend(_boxes_from_structured_payload(frame.metrics.get("detections"), roi, "detections"))

        deduped = _dedupe_boxes(raw)
        scored = [
            (source, bbox, max(score, _score_bbox(bbox, point, roi)), evidence)
            for source, bbox, score, evidence in deduped
        ]
        scored.sort(key=lambda item: item[2], reverse=True)

        candidates: list[ActionTargetCandidate] = []
        for index, (source, bbox, score, evidence) in enumerate(scored[: self.config.max_candidates]):
            candidates.append(
                ActionTargetCandidate(
                    candidate_id=(
                        f"cand_{_safe_name(bundle.action_id)}_"
                        f"{_safe_name(plan.plan_id or 'plan')}_{index + 1:03d}"
                    ),
                    action_id=bundle.action_id,
                    frame_phase=frame_phase,
                    bbox=bbox,
                    score=round(float(score), 4),
                    method=source,
                    evidence={
                        "run_id": run_id,
                        "plan_id": plan.plan_id,
                        "frame_id": frame_id,
                        "image_ref": image_ref,
                        "roi": roi.to_dict(),
                        "action_point": point.to_dict() if point is not None else None,
                        "distance_to_action_point_px": (
                            round(_distance_to_rect_center(point, bbox), 2)
                            if point is not None
                            else None
                        ),
                        "contains_action_point": (
                            _rect_contains_point(bbox, point)
                            if point is not None
                            else False
                        ),
                        **dict(evidence),
                    },
                    labels={
                        "source": source_label,
                        "target_kind": "unknown",
                    },
                )
            )
        return tuple(candidates)

    def _write_overlay(self, image, point: Point | None, candidates, path: Path) -> None:
        cv2, _np = _import_cv()
        assert cv2 is not None
        overlay = image.copy()
        colors = [(80, 220, 40), (0, 180, 255), (255, 140, 0), (210, 0, 255)]
        for index, candidate in enumerate(candidates):
            if candidate.bbox is None:
                continue
            x, y, w, h = _rect_to_ints(candidate.bbox)
            color = colors[index % len(colors)]
            cv2.rectangle(overlay, (x, y), (x + w, y + h), color, 2)
            cv2.putText(
                overlay,
                f"{index + 1}:{candidate.score:.2f}",
                (x, max(12, y - 4)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                color,
                1,
                cv2.LINE_AA,
            )
        if point is not None:
            cv2.circle(overlay, (int(round(point.x)), int(round(point.y))), 5, (0, 0, 255), -1)
        cv2.imwrite(str(path), overlay)

    def _write_candidate_bbox_mask(self, shape: tuple[int, int], candidates, path: Path) -> None:
        cv2, np = _import_cv()
        assert cv2 is not None and np is not None
        height, width = shape
        mask = np.zeros((height, width), dtype=np.uint8)
        for candidate in candidates:
            if candidate.bbox is None:
                continue
            x, y, w, h = _rect_to_ints(candidate.bbox)
            cv2.rectangle(mask, (x, y), (x + w, y + h), 255, -1)
        cv2.imwrite(str(path), mask)

    def _write_summary(
        self,
        bundle: ActionBundle,
        plan: ActionCvPlan,
        run: ActionCvRun,
        diagnostics: list[ActionCvDiagnostic],
    ) -> None:
        path = self.layout.diagnostics_dir / "plan_runs.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                payload = {"schema_version": 1, "runs": []}
        else:
            payload = {"schema_version": 1, "runs": []}
        payload.setdefault("runs", []).append(
            {
                "action_id": bundle.action_id,
                "plan_id": plan.plan_id,
                "run": run.to_dict(),
                "diagnostics": [
                    diagnostic.to_dict() for diagnostic in diagnostics
                ],
            }
        )
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _empty_result(
        bundle: ActionBundle,
        plan: ActionCvPlan,
        run_id: str,
        diagnostics: list[ActionCvDiagnostic],
    ) -> ActionCvPlanRunResult:
        run = ActionCvRun(
            run_id=run_id,
            action_id=bundle.action_id,
            plan_id=plan.plan_id,
            status="failed_retryable",
            diagnostics=tuple(diagnostics),
        )
        return ActionCvPlanRunResult(
            bundle=bundle,
            plan=plan,
            run=run,
            diagnostics=tuple(diagnostics),
        )


def _boxes_from_contours(contours: Any, roi: Rect) -> list[tuple[str, Rect, float, dict[str, Any]]]:
    cv2, _np = _import_cv()
    if cv2 is None or contours is None:
        return []
    boxes: list[tuple[str, Rect, float, dict[str, Any]]] = []
    for contour in contours if isinstance(contours, (list, tuple)) else []:
        try:
            x, y, w, h = cv2.boundingRect(contour)
            area = float(cv2.contourArea(contour))
        except Exception:
            continue
        if w <= 0 or h <= 0:
            continue
        boxes.append(
            (
                "pipeline_contours",
                Rect(roi.x + x, roi.y + y, w, h, CAPTURE_FRAME_PX),
                max(area, float(w * h)),
                {"payload_source": "contours"},
            )
        )
    return boxes


def _boxes_from_mask(mask: Any, roi: Rect, min_area_px: int) -> list[tuple[str, Rect, float, dict[str, Any]]]:
    cv2, np = _import_cv()
    if cv2 is None or np is None or mask is None:
        return []
    try:
        mask_u8 = np.asarray(mask)
        if mask_u8.ndim == 3:
            mask_u8 = cv2.cvtColor(mask_u8, cv2.COLOR_BGR2GRAY)
        mask_u8 = (mask_u8 > 0).astype(np.uint8) * 255
        num, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
            mask_u8,
            connectivity=8,
        )
    except Exception:
        return []
    boxes: list[tuple[str, Rect, float, dict[str, Any]]] = []
    for index in range(1, num):
        area = float(stats[index, cv2.CC_STAT_AREA])
        if area < min_area_px:
            continue
        x = int(stats[index, cv2.CC_STAT_LEFT])
        y = int(stats[index, cv2.CC_STAT_TOP])
        w = int(stats[index, cv2.CC_STAT_WIDTH])
        h = int(stats[index, cv2.CC_STAT_HEIGHT])
        boxes.append(
            (
                "pipeline_mask_components",
                Rect(roi.x + x, roi.y + y, w, h, CAPTURE_FRAME_PX),
                area,
                {"payload_source": "mask"},
            )
        )
    return boxes


def _boxes_from_structured_payload(
    payload: Any,
    roi: Rect,
    source: str,
) -> list[tuple[str, Rect, float, dict[str, Any]]]:
    if payload is None:
        return []
    items = payload if isinstance(payload, list) else [payload]
    boxes: list[tuple[str, Rect, float, dict[str, Any]]] = []
    for index, item in enumerate(items):
        bbox = _bbox_from_payload(item)
        if bbox is None:
            continue
        rect = Rect(roi.x + bbox.x, roi.y + bbox.y, bbox.width, bbox.height, CAPTURE_FRAME_PX)
        score = _payload_confidence(item)
        boxes.append(
            (
                f"pipeline_{source}",
                rect,
                score,
                {"payload_source": source, "payload_index": index},
            )
        )
    return boxes


def _bbox_from_payload(payload: Any) -> Rect | None:
    if not isinstance(payload, dict):
        return None
    raw = (
        payload.get("bbox")
        or payload.get("box")
        or payload.get("rect")
        or payload.get("geometry")
    )
    if isinstance(raw, dict):
        x = raw.get("x", raw.get("x1", 0))
        y = raw.get("y", raw.get("y1", 0))
        width = raw.get("width", raw.get("w"))
        height = raw.get("height", raw.get("h"))
        if width is None and "x2" in raw:
            width = float(raw.get("x2", 0)) - float(x or 0)
        if height is None and "y2" in raw:
            height = float(raw.get("y2", 0)) - float(y or 0)
        return Rect(float(x or 0), float(y or 0), float(width or 0), float(height or 0), CAPTURE_FRAME_PX)
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        x1, y1, x2, y2 = [float(value or 0) for value in raw[:4]]
        return Rect(x1, y1, max(0.0, x2 - x1), max(0.0, y2 - y1), CAPTURE_FRAME_PX)
    return None


def _payload_confidence(payload: Any) -> float:
    if not isinstance(payload, dict):
        return 0.4
    for key in ("score", "confidence", "conf"):
        if payload.get(key) is not None:
            try:
                return max(0.0, min(1.0, float(payload.get(key))))
            except Exception:
                return 0.4
    return 0.4


def _score_bbox(bbox: Rect, point: Point | None, roi: Rect) -> float:
    if point is None:
        return 0.45
    contains = _rect_contains_point(bbox, point)
    distance = _distance_to_rect_center(point, bbox)
    max_distance = max(1.0, math.hypot(roi.width, roi.height) / 2.0)
    distance_score = max(0.0, 1.0 - min(distance / max_distance, 1.0))
    area_ratio = min((bbox.width * bbox.height) / max(1.0, roi.width * roi.height), 1.0)
    size_score = max(0.0, min(1.0, 1.0 - abs(area_ratio - 0.12) / 0.9))
    return min(1.0, (0.35 if contains else 0.0) + 0.5 * distance_score + 0.15 * size_score)


def _mask_coverage(mask: Any) -> float:
    _cv2, np = _import_cv()
    if np is None or mask is None:
        return 0.0
    try:
        data = np.asarray(mask)
        if data.size <= 0:
            return 0.0
        if data.ndim == 3:
            data = data.max(axis=2)
        return float(np.count_nonzero(data) / max(1, data.size))
    except Exception:
        return 0.0


def _dedupe_boxes(
    boxes: list[tuple[str, Rect, float, dict[str, Any]]],
) -> list[tuple[str, Rect, float, dict[str, Any]]]:
    deduped: list[tuple[str, Rect, float, dict[str, Any]]] = []
    for source, rect, score, evidence in sorted(
        boxes,
        key=lambda item: item[1].width * item[1].height,
    ):
        if rect.width <= 0 or rect.height <= 0:
            continue
        if any(_iou(rect, existing) > 0.72 for _s, existing, _sc, _e in deduped):
            continue
        deduped.append((source, rect, score, evidence))
    return deduped


def _iou(a: Rect, b: Rect) -> float:
    x1 = max(a.x, b.x)
    y1 = max(a.y, b.y)
    x2 = min(a.right, b.right)
    y2 = min(a.bottom, b.bottom)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    intersection = (x2 - x1) * (y2 - y1)
    union = (a.width * a.height) + (b.width * b.height) - intersection
    return 0.0 if union <= 0 else float(intersection / union)


def _trace_payload(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Step rows and their typed output_payloads both carry live Qt previews;
    # the JSON trace keeps only whether a preview existed.
    def metadata(value):
        if isinstance(value, dict):
            row = {key: metadata(item) for key, item in value.items() if key not in {"qimg", "preview_qimg"}}
            if "qimg" in value or "preview_qimg" in value:
                row["has_preview"] = value.get("qimg") is not None or value.get("preview_qimg") is not None
            return row
        if isinstance(value, (list, tuple)):
            return [metadata(item) for item in value]
        return value

    return [metadata(dict(item)) for item in trace or []]


def _clamp_rect(rect: Rect, width: int, height: int) -> Rect:
    x = max(0.0, min(rect.x, max(0, width - 1)))
    y = max(0.0, min(rect.y, max(0, height - 1)))
    w = max(1.0, min(rect.width, width - x))
    h = max(1.0, min(rect.height, height - y))
    return Rect(x, y, w, h, rect.space)


def _resolve_frame_path(raw_path: str, session_dir: Path, layout: ActionCvArtifactLayout):
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.is_absolute():
        return path
    layout_path = layout.root / path
    if layout_path.exists():
        return layout_path
    return session_dir / path


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _rect_to_ints(rect: Rect) -> tuple[int, int, int, int]:
    return (
        int(round(rect.x)),
        int(round(rect.y)),
        max(1, int(round(rect.width))),
        max(1, int(round(rect.height))),
    )


def _rect_contains_point(rect: Rect, point: Point) -> bool:
    return (
        rect.space == point.space
        and rect.x <= point.x <= rect.right
        and rect.y <= point.y <= rect.bottom
    )


def _distance_to_rect_center(point: Point, rect: Rect) -> float:
    cx = rect.x + (rect.width / 2.0)
    cy = rect.y + (rect.height / 2.0)
    return math.hypot(point.x - cx, point.y - cy)


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value)
    return cleaned.strip("_") or "item"
def _import_cv():
    try:
        import cv2
        import numpy as np
    except Exception:
        return None, None
    return cv2, np
