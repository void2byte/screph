from __future__ import annotations

from types import SimpleNamespace

import pytest

from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.application.canvas.projection.render_metrics import (CANVAS_RENDER_BUDGETS_MS, CANVAS_RENDER_FRAME_BUDGETS_MS, CanvasRenderMetrics, canvas_render_budget_ms)
from screen_selector.selector.domain.canvas_render_snapshot import (
    BorrowedCanvasRenderView,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.canvas_projection_state import (
    CanvasViewProjectionState,
)


class _ProjectionView:
    def __init__(self, pane_id: str) -> None:
        self.projection_pane_id = pane_id
        self.projection_read_only = False
        self.source_revision = -1
        self.context_revision = -1
        self.render_revision = -1
        self.applied = []

    def set_projection_identity(self, pane_id: str, *, read_only: bool) -> None:
        self.projection_pane_id = pane_id
        self.projection_read_only = bool(read_only)

    def set_projection_hub(self, _hub) -> None:
        pass

    def apply_source_projection(self, *_args, **kwargs) -> bool:
        self.source_revision = int(kwargs["source_revision"])
        self.context_revision = int(kwargs["context_revision"])
        return True

    def apply_render_snapshot(self, snapshot) -> bool:
        snapshot.render_kwargs()
        self.applied.append(snapshot.render_revision)
        self.render_revision = int(snapshot.render_revision)
        return True

    def projection_state(self) -> CanvasViewProjectionState:
        return CanvasViewProjectionState(
            pane_id=self.projection_pane_id,
            read_only=self.projection_read_only,
            source_revision=self.source_revision,
            context_revision=self.context_revision,
            render_revision=self.render_revision,
        )


def test_render_metrics_report_nearest_rank_percentiles_and_rejections() -> None:
    metrics = CanvasRenderMetrics(capacity=8)
    for duration_ms in (1, 2, 3, 4):
        metrics.record("pane_apply", duration_ms * 1_000_000)
    metrics.record("pane_apply", 0, accepted=False)

    summary = metrics.summary("pane_apply")

    assert summary == {
        "stage": "pane_apply",
        "count": 5,
        "accepted": 4,
        "rejected": 1,
        "p50_ms": 2.0,
        "p95_ms": 4.0,
        "max_ms": 4.0,
        "budget_ms": CANVAS_RENDER_BUDGETS_MS["pane_apply"],
    }


@pytest.mark.parametrize("pane_count", (1, 2, 3, 4))
@pytest.mark.parametrize("element_count", (100, 2000))
def test_projection_fanout_profile_is_reproducible_for_panes_and_document_sizes(
    pane_count: int,
    element_count: int,
) -> None:
    metrics = CanvasRenderMetrics(capacity=64)
    hub = CanvasProjectionHub(render_metrics=metrics)
    hub.publish_source(
        None,
        CanvasImageContext.empty(),
        source_revision=0,
        context_revision=0,
    )
    views = []
    for index in range(pane_count):
        view = _ProjectionView(f"view-{index}")
        views.append(view)
        hub.register_pane(view.projection_pane_id, view)
    elements = {
        f"element-{index}": SimpleNamespace(x=index, y=index)
        for index in range(element_count)
    }

    assert hub.publish(
        BorrowedCanvasRenderView(
            source_revision=0,
            context_revision=0,
            render_revision=1,
            elements=elements,
        )
    )
    assert not hub.publish(
        BorrowedCanvasRenderView(
            source_revision=0,
            context_revision=0,
            render_revision=1,
            elements=elements,
        )
    )

    pane_summary = metrics.summary("pane_apply")
    gate_summary = metrics.summary("publish_revision_gate")
    assert pane_summary["accepted"] == pane_count
    assert pane_summary["rejected"] == 0
    assert gate_summary["rejected"] == 1
    assert all(view.applied == [1] for view in views)
    assert metrics.samples[-1].element_count == element_count


@pytest.mark.parametrize("pane_count", (1, 2, 3, 4))
@pytest.mark.parametrize(
    ("element_count", "profile"),
    ((100, "small"), (2000, "large")),
)
def test_frame_budget_is_explicit_for_every_supported_benchmark_scenario(
    pane_count: int,
    element_count: int,
    profile: str,
) -> None:
    metrics = CanvasRenderMetrics(capacity=8)
    budget_ms = canvas_render_budget_ms(
        "frame_total",
        pane_count=pane_count,
        element_count=element_count,
    )
    assert budget_ms == CANVAS_RENDER_FRAME_BUDGETS_MS[profile][pane_count]
    assert canvas_render_budget_ms(
        "snapshot_publish",
        pane_count=pane_count,
        element_count=element_count,
    ) == 8.0 + 4.0 * (pane_count - 1)
    metrics.record(
        "frame_total",
        int(budget_ms * 0.9 * 1_000_000),
        pane_count=pane_count,
        element_count=element_count,
    )

    summary = metrics.scenario_summary(
        "frame_total",
        pane_count=pane_count,
        element_count=element_count,
    )

    assert summary["accepted"] == 1
    assert summary["budget_ms"] == budget_ms
    assert summary["within_budget"] is True


def test_scenario_summary_does_not_hide_rejected_or_over_budget_frames() -> None:
    metrics = CanvasRenderMetrics(capacity=8)
    metrics.record(
        "frame_total",
        20_000_000,
        pane_count=1,
        element_count=100,
    )
    metrics.record(
        "frame_total",
        0,
        pane_count=1,
        element_count=100,
        accepted=False,
    )

    summary = metrics.scenario_summary(
        "frame_total",
        pane_count=1,
        element_count=100,
    )

    assert summary["accepted"] == 1
    assert summary["rejected"] == 1
    assert summary["p95_ms"] == 20.0
    assert summary["within_budget"] is False


def test_scenario_summary_reports_cache_hits_without_hiding_misses() -> None:
    metrics = CanvasRenderMetrics(capacity=8)
    for cache_hit in (False, True, True):
        metrics.record(
            "feature_derivation",
            2_000_000,
            pane_count=3,
            element_count=100,
            feature_count=100,
            cache_hit=cache_hit,
        )

    summary = metrics.scenario_summary(
        "feature_derivation",
        pane_count=3,
        element_count=100,
        feature_count=100,
    )

    assert summary["count"] == 3
    assert summary["cache_hits"] == 2
    assert summary["accepted"] == 3


def test_object_marquee_budget_has_small_and_stress_guardrails() -> None:
    assert canvas_render_budget_ms(
        "object_marquee_preview",
        pane_count=1,
        element_count=100,
    ) == 8.0
    assert canvas_render_budget_ms(
        "object_marquee_preview",
        pane_count=1,
        element_count=2000,
    ) == 50.0
