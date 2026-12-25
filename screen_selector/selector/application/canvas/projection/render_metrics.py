"""Bounded runtime measurements for Canvas render publication stages."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

CANVAS_RENDER_BUDGETS_MS = {
    "visible_maps": 3.0,
    "edge_collection": 3.0,
    "edge_layout": 6.0,
    "feature_status": 8.0,
    "feature_semantics": 5.0,
    "feature_derivation": 15.0,
    "snapshot_build": 16.0,
    "snapshot_publish": 8.0,
    "frame_total": 16.7,
    "pane_apply": 4.0,
    "object_marquee_preview": 8.0,
}

# The small fixture is an interactive 100-object document. The large fixture is
# an explicit stress guardrail for 2000 objects, not a 60-FPS promise. Fan-out
# adds only the measured per-pane apply allowance; snapshot derivation itself is
# independent of pane count.
CANVAS_RENDER_FRAME_BUDGETS_MS = {
    "small": {1: 16.7, 2: 20.7, 3: 24.7, 4: 28.7},
    "large": {1: 250.0, 2: 254.0, 3: 258.0, 4: 262.0},
}
CANVAS_RENDER_LARGE_DOCUMENT_ITEMS = 2000
CANVAS_RENDER_SMALL_DOCUMENT_ITEMS = 100


@dataclass(frozen=True, slots=True)
class CanvasRenderMetricSample:
    stage: str
    duration_ms: float
    render_revision: int = 0
    pane_id: str = ""
    pane_count: int = 0
    element_count: int = 0
    feature_count: int = 0
    item_count: int = 0
    candidate_count: int = 0
    evaluated_count: int = 0
    accepted: bool = True
    cache_hit: bool = False


class CanvasRenderMetrics:
    """Keep a bounded, queryable profile without affecting render ownership."""

    def __init__(self, *, capacity: int = 512) -> None:
        normalized = int(capacity)
        if normalized <= 0:
            raise ValueError("Canvas render metric capacity must be positive")
        self._samples = deque(maxlen=normalized)

    @property
    def samples(self) -> tuple[CanvasRenderMetricSample, ...]:
        return tuple(self._samples)

    def record(
        self,
        stage: str,
        duration_ns: int,
        *,
        render_revision: int = 0,
        pane_id: str = "",
        pane_count: int = 0,
        element_count: int = 0,
        feature_count: int = 0,
        item_count: int = 0,
        candidate_count: int = 0,
        evaluated_count: int = 0,
        accepted: bool = True,
        cache_hit: bool = False,
    ) -> CanvasRenderMetricSample:
        normalized_stage = str(stage or "").strip()
        if not normalized_stage:
            raise ValueError("Canvas render metric stage is required")
        sample = CanvasRenderMetricSample(
            stage=normalized_stage,
            duration_ms=max(0, int(duration_ns)) / 1_000_000.0,
            render_revision=max(0, int(render_revision)),
            pane_id=str(pane_id or ""),
            pane_count=max(0, int(pane_count)),
            element_count=max(0, int(element_count)),
            feature_count=max(0, int(feature_count)),
            item_count=max(0, int(item_count)),
            candidate_count=max(0, int(candidate_count)),
            evaluated_count=max(0, int(evaluated_count)),
            accepted=bool(accepted),
            cache_hit=bool(cache_hit),
        )
        self._samples.append(sample)
        return sample

    def summary(self, stage: str) -> dict[str, float | int | str]:
        normalized = str(stage or "").strip()
        samples = tuple(item for item in self._samples if item.stage == normalized)
        durations = sorted(item.duration_ms for item in samples if item.accepted)
        rejected = sum(1 for item in samples if not item.accepted)
        if not durations:
            return {
                "stage": normalized,
                "count": len(samples),
                "accepted": 0,
                "rejected": rejected,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "max_ms": 0.0,
                "budget_ms": float(CANVAS_RENDER_BUDGETS_MS.get(normalized, 0.0)),
            }
        return {
            "stage": normalized,
            "count": len(samples),
            "accepted": len(durations),
            "rejected": rejected,
            "p50_ms": _percentile(durations, 0.50),
            "p95_ms": _percentile(durations, 0.95),
            "max_ms": durations[-1],
            "budget_ms": float(CANVAS_RENDER_BUDGETS_MS.get(normalized, 0.0)),
        }

    def profile(self) -> dict[str, dict[str, float | int | str]]:
        return {
            stage: self.summary(stage)
            for stage in sorted({item.stage for item in self._samples})
        }

    def scenario_summary(
        self,
        stage: str,
        *,
        pane_count: int,
        element_count: int,
        feature_count: int = 0,
    ) -> dict[str, float | int | str | bool]:
        """Summarize one reproducible pane/document-size fixture."""

        normalized_stage = str(stage or "").strip()
        panes = max(1, min(4, int(pane_count)))
        elements = max(0, int(element_count))
        features = max(0, int(feature_count))
        matching = tuple(
            sample
            for sample in self._samples
            if sample.stage == normalized_stage
            and sample.pane_count == panes
            and sample.element_count == elements
            and sample.feature_count == features
        )
        durations = sorted(sample.duration_ms for sample in matching if sample.accepted)
        rejected = sum(1 for sample in matching if not sample.accepted)
        cache_hits = sum(1 for sample in matching if sample.cache_hit)
        p95_ms = _percentile(durations, 0.95) if durations else 0.0
        budget_ms = canvas_render_budget_ms(
            normalized_stage,
            pane_count=panes,
            element_count=elements,
            feature_count=features,
        )
        return {
            "stage": normalized_stage,
            "pane_count": panes,
            "element_count": elements,
            "feature_count": features,
            "count": len(matching),
            "accepted": len(durations),
            "rejected": rejected,
            "cache_hits": cache_hits,
            "p50_ms": _percentile(durations, 0.50) if durations else 0.0,
            "p95_ms": p95_ms,
            "max_ms": durations[-1] if durations else 0.0,
            "budget_ms": budget_ms,
            "within_budget": bool(durations) and p95_ms <= budget_ms,
        }


def canvas_render_budget_ms(
    stage: str,
    *,
    pane_count: int,
    element_count: int,
    feature_count: int = 0,
) -> float:
    """Resolve the accepted p95 budget for a measured render scenario."""

    normalized_stage = str(stage or "").strip()
    panes = max(1, min(4, int(pane_count)))
    items = max(0, int(element_count), int(feature_count))
    if normalized_stage == "frame_total":
        profile = "small" if items <= CANVAS_RENDER_SMALL_DOCUMENT_ITEMS else "large"
        return float(CANVAS_RENDER_FRAME_BUDGETS_MS[profile][panes])
    if normalized_stage == "snapshot_publish":
        return float(
            CANVAS_RENDER_BUDGETS_MS["snapshot_publish"]
            + CANVAS_RENDER_BUDGETS_MS["pane_apply"] * (panes - 1)
        )
    if items > CANVAS_RENDER_SMALL_DOCUMENT_ITEMS:
        large_budgets = {
            "visible_maps": 20.0,
            "edge_collection": 30.0,
            "edge_layout": 120.0,
            "feature_status": 150.0,
            "feature_semantics": 80.0,
            "feature_derivation": 240.0,
            "snapshot_build": 250.0,
            "pane_apply": 4.0,
            "object_marquee_preview": 50.0,
        }
        if normalized_stage in large_budgets:
            return float(large_budgets[normalized_stage])
    return float(CANVAS_RENDER_BUDGETS_MS.get(normalized_stage, 0.0))


def _percentile(values: list[float], quantile: float) -> float:
    index = max(0, min(len(values) - 1, math.ceil(len(values) * quantile) - 1))
    return float(values[index])
