"""Headless deterministic target-candidate generation for action bundles."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.coordinates import CAPTURE_FRAME_PX, Point, Rect
from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import (
    ActionBundle,
    ActionCvDiagnostic,
    ActionCvRun,
    ActionTargetCandidate,
)
from .roi import ActionRoiConfig, build_click_roi
@dataclass(frozen=True)
class ActionDeterministicConfig:
    roi: ActionRoiConfig = ActionRoiConfig()
    min_area_px: int = 24
    max_area_fraction: float = 0.85
    max_candidates: int = 5
    fallback_box_px: int = 48


@dataclass(frozen=True)
class ActionDeterministicRunResult:
    bundle: ActionBundle
    run: ActionCvRun
    diagnostics: tuple[ActionCvDiagnostic, ...]

    @property
    def candidates(self) -> tuple[ActionTargetCandidate, ...]:
        return self.run.candidates

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.bundle.action_id,
            "run": self.run.to_dict(),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class ActionDeterministicCandidateRunner:
    session_dir: Path
    layout: ActionCvArtifactLayout
    config: ActionDeterministicConfig = ActionDeterministicConfig()

    def run_bundles(
        self,
        bundles: tuple[ActionBundle, ...] | list[ActionBundle],
        *,
        write_artifacts: bool = False,
    ) -> tuple[ActionDeterministicRunResult, ...]:
        results = [
            self.run_bundle(bundle, write_artifacts=write_artifacts)
            for bundle in bundles
        ]
        if write_artifacts:
            self._write_summary(tuple(results))
        return tuple(results)

    def run_bundle(
        self,
        bundle: ActionBundle,
        *,
        write_artifacts: bool = False,
    ) -> ActionDeterministicRunResult:
        run_id = f"det_{_safe_name(bundle.action_id)}_000001"
        diagnostics: list[ActionCvDiagnostic] = []
        artifact_refs: dict[str, str] = {}

        frame = bundle.primary_frame()
        if frame is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="deterministic_frame_missing",
                    message="No action frame is available for deterministic CV.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                )
            )
            return self._empty_result(bundle, run_id, diagnostics)

        point = bundle.target_point(CAPTURE_FRAME_PX)
        if point is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="action_point_missing",
                    message="Deterministic action CV needs mouse coordinates.",
                    severity="warning",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame.frame_id,
                )
            )
            return self._empty_result(bundle, run_id, diagnostics)

        image_path = _resolve_frame_path(frame.path, self.session_dir, self.layout)
        if image_path is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="deterministic_frame_path_missing",
                    message="Primary action frame has no materialized image path.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame.frame_id,
                )
            )
            return self._empty_result(bundle, run_id, diagnostics)

        cv2, np = _import_cv()
        if cv2 is None or np is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="opencv_unavailable",
                    message="OpenCV and NumPy are required for deterministic CV.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame.frame_id,
                )
            )
            return self._empty_result(bundle, run_id, diagnostics)

        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="deterministic_image_load_failed",
                    message="OpenCV could not read the primary action frame image.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                    frame_id=frame.frame_id,
                    details={"path": str(image_path)},
                )
            )
            return self._empty_result(bundle, run_id, diagnostics)

        height, width = image.shape[:2]
        roi = build_click_roi(
            point,
            frame_width=width,
            frame_height=height,
            config=self.config.roi,
        )
        candidates, trace = self._detect_candidates(
            image,
            bundle=bundle,
            frame_phase=frame.phase,
            frame_id=frame.frame_id,
            image_ref=frame.path,
            point=point,
            roi=roi,
        )
        if not candidates:
            fallback = self._fallback_candidate(bundle, frame.phase, frame.frame_id, point, roi)
            candidates = (fallback,)
            trace["fallback_used"] = True

        run_dir = self.layout.run_dir(bundle.action_id)
        if write_artifacts:
            run_dir.mkdir(parents=True, exist_ok=True)
            candidates_path = run_dir / "candidates.jsonl"
            overlay_path = run_dir / "overlay.png"
            candidate_mask_path = run_dir / "candidate_bbox_mask.png"
            trace_path = run_dir / "method_trace.json"
            _write_jsonl(candidates_path, [candidate.to_dict() for candidate in candidates])
            self._write_overlay(image, point, candidates, overlay_path)
            self._write_candidate_bbox_mask(image.shape[:2], candidates, candidate_mask_path)
            trace_path.write_text(
                json.dumps(trace, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            artifact_refs.update(
                {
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
            plan_id="deterministic_click_roi_v1",
            status="needs_review" if candidates else "failed_final",
            candidates=tuple(candidates),
            artifact_refs=artifact_refs,
            diagnostics=tuple(diagnostics),
        )
        if write_artifacts:
            run_path = run_dir / "run-000001.json"
            run_path.write_text(
                json.dumps(run.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return ActionDeterministicRunResult(
            bundle=bundle,
            run=run,
            diagnostics=tuple(diagnostics),
        )

    def _detect_candidates(
        self,
        image,
        *,
        bundle: ActionBundle,
        frame_phase: str,
        frame_id: str,
        image_ref: str,
        point: Point,
        roi: Rect,
    ) -> tuple[tuple[ActionTargetCandidate, ...], dict[str, Any]]:
        cv2, np = _import_cv()
        assert cv2 is not None and np is not None

        x, y, w, h = _rect_to_ints(roi)
        crop = image[y : y + h, x : x + w]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (3, 3), 0)
        edges = cv2.Canny(blurred, 50, 150)
        kernel = np.ones((3, 3), dtype=np.uint8)
        edge_mask = cv2.dilate(edges, kernel, iterations=1)
        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        inv_otsu = cv2.bitwise_not(otsu)

        raw_boxes: list[tuple[str, Rect, float]] = []
        raw_boxes.extend(
            self._boxes_from_contours(edge_mask, roi, method="deterministic_edges")
        )
        raw_boxes.extend(
            self._boxes_from_components(otsu, roi, method="deterministic_components")
        )
        raw_boxes.extend(
            self._boxes_from_components(
                inv_otsu,
                roi,
                method="deterministic_components_inv",
            )
        )

        deduped = _dedupe_boxes(raw_boxes)
        scored = [
            (method, bbox, self._score_bbox(bbox, point, roi, area_hint))
            for method, bbox, area_hint in deduped
        ]
        scored = [item for item in scored if item[2] > 0.05]
        scored.sort(key=lambda item: item[2], reverse=True)
        candidates: list[ActionTargetCandidate] = []
        for index, (method, bbox, score) in enumerate(scored[: self.config.max_candidates]):
            candidates.append(
                ActionTargetCandidate(
                    candidate_id=f"cand_{_safe_name(bundle.action_id)}_{index + 1:03d}",
                    action_id=bundle.action_id,
                    frame_phase=frame_phase,
                    bbox=bbox,
                    score=round(float(score), 4),
                    method=method,
                    evidence={
                        "frame_id": frame_id,
                        "image_ref": image_ref,
                        "roi": roi.to_dict(),
                        "action_point": point.to_dict(),
                        "distance_to_action_point_px": round(
                            _distance_to_rect_center(point, bbox),
                            2,
                        ),
                        "contains_action_point": _rect_contains_point(bbox, point),
                    },
                    labels={
                        "source": "deterministic",
                        "target_kind": "unknown",
                    },
                )
            )
        trace = {
            "method": "deterministic_click_roi_v1",
            "roi": roi.to_dict(),
            "raw_box_count": len(raw_boxes),
            "deduped_box_count": len(deduped),
            "candidate_count": len(candidates),
            "fallback_used": False,
        }
        return tuple(candidates), trace

    def _boxes_from_contours(self, mask, roi: Rect, *, method: str):
        cv2, _np = _import_cv()
        assert cv2 is not None
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes: list[tuple[str, Rect, float]] = []
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < self.config.min_area_px:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            rect = Rect(roi.x + x, roi.y + y, w, h, CAPTURE_FRAME_PX)
            if self._accept_rect(rect, roi):
                boxes.append((method, rect, area))
        return boxes

    def _boxes_from_components(self, mask, roi: Rect, *, method: str):
        cv2, _np = _import_cv()
        assert cv2 is not None
        num, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
            mask,
            connectivity=8,
        )
        boxes: list[tuple[str, Rect, float]] = []
        for index in range(1, num):
            area = float(stats[index, cv2.CC_STAT_AREA])
            if area < self.config.min_area_px:
                continue
            x = int(stats[index, cv2.CC_STAT_LEFT])
            y = int(stats[index, cv2.CC_STAT_TOP])
            w = int(stats[index, cv2.CC_STAT_WIDTH])
            h = int(stats[index, cv2.CC_STAT_HEIGHT])
            rect = Rect(roi.x + x, roi.y + y, w, h, CAPTURE_FRAME_PX)
            if self._accept_rect(rect, roi):
                boxes.append((method, rect, area))
        return boxes

    def _accept_rect(self, rect: Rect, roi: Rect) -> bool:
        if rect.width < 3 or rect.height < 3:
            return False
        max_area = max(1.0, roi.width * roi.height * self.config.max_area_fraction)
        area = rect.width * rect.height
        return self.config.min_area_px <= area <= max_area

    def _score_bbox(
        self,
        bbox: Rect,
        point: Point,
        roi: Rect,
        area_hint: float,
    ) -> float:
        contains = _rect_contains_point(bbox, point)
        distance = _distance_to_rect_center(point, bbox)
        max_distance = max(1.0, math.hypot(roi.width, roi.height) / 2.0)
        distance_score = max(0.0, 1.0 - min(distance / max_distance, 1.0))
        area = max(area_hint, bbox.width * bbox.height)
        roi_area = max(1.0, roi.width * roi.height)
        area_ratio = min(area / roi_area, 1.0)
        size_score = 1.0 - abs(area_ratio - 0.08) / 0.8
        size_score = max(0.0, min(1.0, size_score))
        contains_bonus = 0.35 if contains else 0.0
        return min(1.0, contains_bonus + (0.5 * distance_score) + (0.15 * size_score))

    def _fallback_candidate(
        self,
        bundle: ActionBundle,
        frame_phase: str,
        frame_id: str,
        point: Point,
        roi: Rect,
    ) -> ActionTargetCandidate:
        size = max(8, int(self.config.fallback_box_px))
        half = size / 2.0
        x = max(roi.x, min(point.x - half, roi.right - size))
        y = max(roi.y, min(point.y - half, roi.bottom - size))
        bbox = Rect(x, y, size, size, CAPTURE_FRAME_PX)
        return ActionTargetCandidate(
            candidate_id=f"cand_{_safe_name(bundle.action_id)}_fallback",
            action_id=bundle.action_id,
            frame_phase=frame_phase,
            bbox=bbox,
            score=0.2,
            method="click_roi_fallback",
            evidence={
                "frame_id": frame_id,
                "roi": roi.to_dict(),
                "action_point": point.to_dict(),
                "contains_action_point": True,
            },
            labels={"source": "deterministic", "target_kind": "unknown"},
        )

    def _write_overlay(self, image, point: Point, candidates, path: Path) -> None:
        cv2, _np = _import_cv()
        assert cv2 is not None
        overlay = image.copy()
        colors = [(0, 220, 0), (0, 180, 255), (255, 120, 0), (200, 0, 255)]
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
        results: tuple[ActionDeterministicRunResult, ...],
    ) -> None:
        path = self.layout.diagnostics_dir / "deterministic_candidates.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "runs": [result.to_dict() for result in results],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    @staticmethod
    def _empty_result(
        bundle: ActionBundle,
        run_id: str,
        diagnostics: list[ActionCvDiagnostic],
    ) -> ActionDeterministicRunResult:
        run = ActionCvRun(
            run_id=run_id,
            action_id=bundle.action_id,
            plan_id="deterministic_click_roi_v1",
            status="failed_retryable",
            diagnostics=tuple(diagnostics),
        )
        return ActionDeterministicRunResult(
            bundle=bundle,
            run=run,
            diagnostics=tuple(diagnostics),
        )


def _import_cv():
    try:
        import cv2
        import numpy as np
    except Exception:
        return None, None
    return cv2, np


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


def _dedupe_boxes(
    boxes: list[tuple[str, Rect, float]],
) -> list[tuple[str, Rect, float]]:
    deduped: list[tuple[str, Rect, float]] = []
    for method, rect, area in sorted(
        boxes,
        key=lambda item: item[1].width * item[1].height,
    ):
        if any(_iou(rect, existing) > 0.72 for _m, existing, _a in deduped):
            continue
        deduped.append((method, rect, area))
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


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value)
    return cleaned.strip("_") or "item"
