from __future__ import annotations

import gc
from time import perf_counter
import tracemalloc
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.geometry_edit_session import (
    ElementGeometrySnapshot,
)
from screen_selector.selector.application.selection_area_service import (
    SelectionAreaService,
)
from screen_selector.selector.application.undo.canvas.features import (CanvasFeatureStateCommand)
from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.canvas.geometry import (CanvasElementGeometryCommand)
from screen_selector.selector.application.undo.canvas.membership import (SelectionAreaMembershipProjectCommand)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area


class _UnrelatedParticipant:
    def __deepcopy__(self, _memo):
        raise AssertionError("bounded geometry history copied an unrelated element")


class _ScaleSettings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default


def test_geometry_history_scale_probe_is_bounded_on_100k_element_document() -> None:
    target = ScreenElement(0, 0, 20, 20, name="Target")
    target.id = "target"
    elements = {
        f"unrelated-{index}": _UnrelatedParticipant()
        for index in range(100_000)
    }
    elements[target.id] = target
    canvas = SimpleNamespace(elements_cache=elements, update_view=lambda: None)
    service = ProjectUndoService(project_generation=21)
    gateway = CanvasProjectMutationGateway(canvas, service)
    before = ElementGeometrySnapshot.capture(target)
    target.x1 = 12
    target.x2 = 32
    target.geometry_revision = before.geometry_revision + 1
    after = ElementGeometrySnapshot.capture(target)

    gc.collect()
    tracemalloc.start()
    started = perf_counter()
    assert gateway.record_geometry_applied(
        {target.id: before},
        {target.id: after},
        label="Scale probe",
    )
    elapsed_seconds = perf_counter() - started
    _current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    command = service.stack.command(0)
    assert isinstance(command, CanvasElementGeometryCommand)
    assert command.metadata.estimated_bytes < 1024
    assert peak_bytes < 1_000_000
    assert elapsed_seconds < 1.0


def test_feature_assignment_scale_probe_is_bounded_on_100k_element_document() -> None:
    elements = {
        f"unrelated-{index}": _UnrelatedParticipant()
        for index in range(100_000)
    }
    feature = SimpleNamespace(
        id="assigned-feature",
        owner_element_id="before",
        properties={"owner_assignment": "auto"},
    )
    canvas = SimpleNamespace(
        elements_cache=elements,
        features_cache={feature.id: feature},
        update_view=lambda: None,
    )
    service = ProjectUndoService(project_generation=22)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def assign() -> bool:
        feature.owner_element_id = "after"
        feature.properties = {"owner_assignment": "manual"}
        return True

    gc.collect()
    tracemalloc.start()
    started = perf_counter()
    assert gateway.run_feature_mutation(
        feature.id,
        assign,
        label="Scale assignment probe",
    )
    elapsed_seconds = perf_counter() - started
    _current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    command = service.stack.command(0)
    assert isinstance(command, CanvasFeatureStateCommand)
    assert command.metadata.estimated_bytes < 4096
    assert peak_bytes < 1_000_000
    assert elapsed_seconds < 1.0


@pytest.mark.parametrize(
    ("subject_count", "preview_budget_ms", "apply_budget_ms", "history_budget_s"),
    (
        (100, 750.0, 750.0, 2.0),
        (2_000, 3_000.0, 3_000.0, 5.0),
    ),
)
def test_selection_area_membership_query_commit_and_undo_scale_gate(
    subject_count: int,
    preview_budget_ms: float,
    apply_budget_ms: float,
    history_budget_s: float,
) -> None:
    source_revision = "capture:scale@presentation:1"
    source_size = {"w": 4096, "h": 4096}

    def element(element_id: str, *, area: bool = False) -> ScreenElement:
        created = ScreenElement(
            0 if area else 10,
            0 if area else 10,
            100 if area else 20,
            100 if area else 20,
            id=element_id,
            uuid_val=f"uuid-{element_id}",
            properties={
                "geometry_source_revision": source_revision,
                "geometry_source_size_px": dict(source_size),
            },
        )
        return mark_as_selection_area(created) if area else created

    graph = GraphManager()
    area = element("area", area=True)
    graph.add_element(area)
    for index in range(subject_count):
        graph.add_element(element(f"child-{index}"))
    membership = SelectionAreaService(
        graph_manager=graph,
        elements_map=graph.elements,
        features_map={},
        feature_profile_owner=SimpleNamespace(settings_manager=_ScaleSettings()),
        mutation_guard=lambda *_args, **_kwargs: True,
    )
    canvas = SimpleNamespace(
        graph_manager=graph,
        elements_cache=graph.elements,
        features_cache={},
        edges_map=graph.edge_objects,
        update_view=lambda: None,
    )
    history = ProjectUndoService(project_generation=23)
    gateway = CanvasProjectMutationGateway(canvas, history)

    preview_started = perf_counter()
    preview = membership.preview_area(area.id, reason="scale_gate")
    preview_elapsed_ms = (perf_counter() - preview_started) * 1000.0
    boundary = gateway.begin_selection_area_membership(preview)
    apply_started = perf_counter()
    report = membership.apply_membership_preview(preview, reason="scale_gate")
    apply_elapsed_ms = (perf_counter() - apply_started) * 1000.0
    history_started = perf_counter()
    assert gateway.record_selection_area_membership_applied(
        boundary,
        label="Membership scale gate",
    )
    history_record_seconds = perf_counter() - history_started
    undo_started = perf_counter()
    assert history.undo().ok
    undo_seconds = perf_counter() - undo_started
    redo_started = perf_counter()
    assert history.redo().ok
    redo_seconds = perf_counter() - redo_started

    metrics = preview.metrics
    assert metrics.source_subject_count == subject_count
    assert metrics.broad_phase_candidate_count == subject_count
    assert metrics.exact_predicate_count == subject_count
    assert metrics.exact_predicate_p95_ms < 5.0
    assert metrics.planned_mutation_count == subject_count
    assert metrics.preview_ms <= preview_elapsed_ms
    assert preview_elapsed_ms < preview_budget_ms
    assert report.metrics.mutation_count == subject_count
    assert report.metrics.preflight_ms < apply_budget_ms
    assert report.metrics.apply_ms < apply_budget_ms
    assert apply_elapsed_ms < apply_budget_ms
    assert history_record_seconds < history_budget_s
    assert undo_seconds < history_budget_s
    assert redo_seconds < history_budget_s
    command = history.stack.command(0)
    assert isinstance(command, SelectionAreaMembershipProjectCommand)
    assert command.metadata.estimated_bytes <= metrics.estimated_history_bytes
    assert len(area.children_ids) == subject_count
    assert len(graph.edge_objects) == subject_count
