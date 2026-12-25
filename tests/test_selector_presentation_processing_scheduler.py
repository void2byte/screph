from __future__ import annotations

import json
import threading

import numpy as np

from screen_selector.cv.async_ops.processing import CVApplyRequest, readonly_image_snapshot
from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVExecutionOwnerRequest,
)
from screen_selector.cv.panel.roles import CVExecutionResourceClass
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeBuilder,
    CVExecutionRecipeInput,
    CVRecipeInputSource,
)
from screen_selector.selector.application.canvas.presentations.cache import (CanvasPresentationCache)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
    CanvasPresentationResolveRequest,
    CanvasPresentationSpec,
)


def _apply_request(
    owner_id: str,
    *,
    live_preview: bool = False,
) -> CVApplyRequest:
    lineage = CVExecutionLineage("scheduler-source", 1, 1)
    recipe_input = CVExecutionRecipeInput(
        input_id="input",
        source=CVRecipeInputSource.CANONICAL_SOURCE,
        data_kind="image",
        source_ref="scheduler-source",
        source_revision=1,
        context_revision=1,
    )
    recipe = CVExecutionRecipeBuilder(
        descriptor_resolver=lambda _key: None,
        params_normalizer=lambda _key, params: dict(params),
    ).build_identity(
        recipe_id=f"{owner_id}:identity",
        cv_mode="general",
        lineage=lineage,
        input_contract=recipe_input,
    )
    return CVApplyRequest(
        image=readonly_image_snapshot(np.zeros((4, 4, 3), dtype=np.uint8)),
        mode="без обработки",
        ui_mode="no_processing",
        pipeline_runtime="",
        params_json="{}",
        settings_json="{}",
        owner_id=owner_id,
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        force_save=not live_preview,
        live_preview=live_preview,
        context_revision="ctx",
    )


def _owner(owner_id: str, request_revision: int = 1):
    token = CVExecutionContextToken(
        owner_id=owner_id,
        source_revision=1,
        context_revision=1,
        request_revision=request_revision,
        presentation_id=owner_id,
        material_revision=1,
    )
    return CVExecutionOwnerRequest(
        job_id=f"job:{owner_id}:{request_revision}",
        owner_id=owner_id,
        resource_class=CVExecutionResourceClass.CPU,
        context_token=token,
    )


def test_shared_scheduler_serializes_cpu_jobs_and_keeps_owner_callbacks_isolated(
    monkeypatch,
    qtbot,
):
    from screen_selector.cv.async_ops import scheduler as scheduler_module

    scheduler = CVExecutionScheduler()
    entered_a = threading.Event()
    release_a = threading.Event()
    starts = []
    results_a = []
    results_b = []

    def execute(_job_request, token, request):
        starts.append(request.owner_id)
        if request.owner_id == "presentation:a":
            entered_a.set()
            release_a.wait(timeout=2)
        token.checkpoint()
        return request.owner_id

    monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
    assert scheduler.submit(
        _owner("presentation:a"),
        _apply_request("presentation:a"),
        results_a.append,
        current_revision=lambda: "ctx",
    )
    assert entered_a.wait(timeout=2)
    assert scheduler.submit(
        _owner("presentation:b"),
        _apply_request("presentation:b"),
        results_b.append,
        current_revision=lambda: "ctx",
    )
    assert starts == ["presentation:a"]

    release_a.set()
    qtbot.waitUntil(lambda: len(results_a) == len(results_b) == 1, timeout=5000)
    assert starts == ["presentation:a", "presentation:b"]
    assert results_a[0].value == "presentation:a"
    assert results_b[0].value == "presentation:b"
    scheduler.shutdown()


def test_shared_scheduler_rejects_overlap_for_same_owner(monkeypatch, qtbot):
    from screen_selector.cv.async_ops import scheduler as scheduler_module

    scheduler = CVExecutionScheduler()
    entered = threading.Event()
    release = threading.Event()
    results = []

    def execute(_job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        token.checkpoint()
        return request.owner_id

    monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
    assert scheduler.submit(
        _owner("presentation:a"),
        _apply_request("presentation:a"),
        results.append,
        current_revision=lambda: "ctx",
    )
    assert entered.wait(timeout=2)
    assert not scheduler.submit(
        _owner("presentation:a", 2),
        _apply_request("presentation:a"),
        results.append,
        current_revision=lambda: "ctx",
    )
    release.set()
    qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
    scheduler.shutdown()


def test_shared_scheduler_commit_supersedes_same_owner_live_preview(
    monkeypatch,
    qtbot,
):
    from screen_selector.cv.async_ops import scheduler as scheduler_module

    scheduler = CVExecutionScheduler()
    entered = threading.Event()
    release = threading.Event()
    results = []

    def execute(_job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        token.checkpoint()
        return request

    monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
    assert scheduler.submit(
        _owner("main-roi"),
        _apply_request("main-roi", live_preview=True),
        results.append,
        current_revision=lambda: "ctx",
    )
    assert entered.wait(timeout=2)

    assert scheduler.submit(
        _owner("main-roi", 2),
        _apply_request("main-roi"),
        results.append,
        current_revision=lambda: "ctx",
    )
    assert not scheduler.submit(
        _owner("main-roi", 3),
        _apply_request("main-roi"),
        results.append,
        current_revision=lambda: "ctx",
    )

    release.set()
    qtbot.waitUntil(lambda: len(results) == 2, timeout=5000)

    assert results[0].status.value == "cancelled"
    assert results[1].status.value == "succeeded"
    assert results[1].value.force_save is True
    scheduler.shutdown()


def test_cache_lease_prevents_eviction_of_active_frame():
    cache = CanvasPresentationCache(max_entries=1, max_bytes=1024)
    first = CanvasPresentationSpec(
        presentation_id="first",
        kind="source",
        label="First",
        source_revision=1,
    )
    second = CanvasPresentationSpec(
        presentation_id="second",
        kind="source",
        label="Second",
        source_revision=1,
    )

    def put(spec):
        request = CanvasPresentationResolveRequest(
            spec.presentation_id,
            spec.source_revision,
            spec.context_revision,
            spec.content_revision,
            spec.descriptor_hash,
        )
        frame = CanvasPresentationFrame(
            spec.presentation_id,
            CanvasPresentationKind.SOURCE,
            spec.source_revision,
            spec.context_revision,
            spec.content_revision,
            material_payload=np.zeros((8, 8, 4), dtype=np.uint8),
        )
        cache.put(request, spec, frame)

    put(first)
    with cache.lease(first) as leased:
        assert leased is not None
        put(second)
        assert cache.get(first) is leased
        assert cache.get(second) is None
