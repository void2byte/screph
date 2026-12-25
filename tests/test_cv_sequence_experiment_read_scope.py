"""Actual project reopen and revocation of bounded immutable run read rights."""

from dataclasses import replace
from concurrent.futures import CancelledError, ThreadPoolExecutor
import json
from threading import Event, get_ident
from time import perf_counter
from uuid import uuid4

import pytest

from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.experiment import SequenceExperimentAdapter
from screen_selector.cv.sequences.adapters.experiment_read import read_saved_experiment, read_saved_experiment_file
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.sequences.contracts import SequencePresentationStatus, SequenceScope
from screen_selector.cv.sequences.experiment_manifest import SequenceExperimentLibrary
from screen_selector.cv.temporal.contracts import TemporalProjectBinding
from screen_selector.cv.temporal.immutable_read import ImmutableTemporalReadAuthority
from screen_selector.cv.temporal.project_query import ProjectBoundTemporalRunQueryService, TemporalProjectScopeError
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.sequence_experiment_artifacts import SelectorSequenceExperimentPersistenceAdapter
from tests.test_canvas_object_display_mode import canvas as canvas_fixture, _source
from tests.test_cv_sequence_frame_experiment import _frame_experiment_fixture


@pytest.fixture
def reopened_experiment(qtbot, monkeypatch, tmp_path):
    original = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / "first")
    canvas = original.controller
    canvas.canvas_layer_controller = CanvasLayerController(canvas_view=canvas.view, canvas_controller=canvas, parent=original.window)
    canvas.set_image_source(_source())
    canvas.graph_manager.add_element(ScreenElement(1, 1, 4, 4, id="1", properties={
        "geometry_source_revision": canvas.geometry_source_revision_token(),
        "geometry_source_size_px": {"w": 160, "h": 100},
    }))
    project_path = tmp_path / "project.json"
    assert canvas.save_project(str(project_path))
    native = _frame_experiment_fixture(tmp_path / "runs", project_ref=project_path, project_revision=canvas._project_generation)
    library = SequenceExperimentLibrary(project_id=canvas.data_manager.current_project_id).with_manifest(native.manifest)
    canvas.data_manager.set_current_sequence_experiment_library_state(payload=library.to_dict())
    assert canvas.save_project(str(project_path))
    original.window.close()

    reopened = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / "second")
    current = reopened.controller
    current.canvas_layer_controller = CanvasLayerController(canvas_view=current.view, canvas_controller=current, parent=reopened.window)
    assert current.load_project(str(project_path))
    assert current._project_generation == 1 and native.context.project_revision == 0
    assert current.data_manager.current_project_id == library.project_id
    # Fresh store/query objects; the old owner and its generation are never reused.
    new_store = TemporalRunStoreService(native.owner_query.root)
    raw = new_store.query_service()
    query = ProjectBoundTemporalRunQueryService(raw, lambda: TemporalProjectBinding(
        current.current_project_file_path, current._project_generation))
    bridge = SequenceResultQueryAdapter(query, require_output_schema_presentation=True)
    persistence = SelectorSequenceExperimentPersistenceAdapter(current.data_manager,
        current_project_ref=lambda: current.current_project_file_path)
    context = replace(native.context, project_revision=1, timeline_id="current-other-timeline", timeline_revision=17,
        source_frame_count=1, scope=SequenceScope(0, 0, 0))
    native.current = current
    native.reopened_window = reopened.window
    native.raw = raw
    native.scoped = query
    native.bridge = bridge
    native.persistence = persistence
    native.live_context = context
    native.project_path = project_path
    return native


def _open_scope(state):
    return state.persistence.issue_experiment_read(state.live_context, state.manifest.experiment_id)


def test_real_save_close_new_load_reads_only_exact_saved_refs(reopened_experiment):
    state = reopened_experiment
    with pytest.raises(TemporalProjectScopeError, match="project revision"):
        state.scoped.get_run(state.manifest.baseline.run_id)
    scope = _open_scope(state)
    started = perf_counter()
    result = read_saved_experiment(scope, state.bridge)
    elapsed = perf_counter() - started
    print(f"readonly_open_seconds={elapsed:.4f}")
    assert result.status is SequencePresentationStatus.READY
    assert result.origin_context.project_revision == 0
    assert result.origin_context.source_frame_count == 13
    assert result.origin_context.scope.end_frame == 12
    assert result.origin_context.scope.anchor_frame == 9
    assert result.navigation_available is False
    boundary = next(item for item in result.sample_comparison.values if item.column.path == "boundary")
    assert boundary.baseline_value is False and boundary.candidate_value is True
    parameters = {row.name: (row.baseline_value, row.candidate_value) for row in result.parameters}
    assert parameters["threshold"] == (0.35, 0.35)
    assert parameters["minimum_gap"] == (8, 3)
    assert state.persistence.load(state.live_context).experiments == (state.manifest,)
    with pytest.raises(TemporalProjectScopeError):
        state.scoped.get_run(state.manifest.baseline.run_id)
    read_query = state.scoped.immutable_experiment_reader(scope.authority)
    with pytest.raises(LookupError, match="outside"):
        read_query.get_run("not-a-member")
    assert not hasattr(read_query, "list_runs")
    assert not hasattr(read_query, "build_runtime_evidence_ref")
    with pytest.raises(TypeError, match="authority"):
        state.scoped.immutable_experiment_reader(state.manifest)
    with pytest.raises(TypeError, match="owner"):
        ImmutableTemporalReadAuthority(object(), run_ids=("A", "B"), validate_current=lambda _: None, validate_run=lambda *_: None)


@pytest.mark.parametrize("change", ["generation", "uuid", "path", "library", "artifact"])
def test_scope_is_revoked_by_owner_or_library_change(reopened_experiment, change):
    state = reopened_experiment
    scope = _open_scope(state)
    if change == "generation":
        state.current.clear_all_data()
    elif change == "uuid":
        state.current.data_manager.current_project_id = str(uuid4())
    elif change == "path":
        state.current.current_project_file_path = str(state.project_path.with_name("save-as.json"))
    elif change == "library":
        state.current.data_manager.set_current_sequence_experiment_library_state(payload=SequenceExperimentLibrary(
            project_id=state.current.data_manager.current_project_id).to_dict())
    else:
        owner_state = state.current.data_manager.get_current_sequence_experiment_library_state()
        path = state.project_path.parent / state.current.data_manager.current_artifact_root_rel / owner_state["artifact_ref"]
        path.write_text("{}", encoding="utf-8")
    with pytest.raises((LookupError, ValueError, RuntimeError)):
        read_saved_experiment(scope, state.bridge)


@pytest.mark.parametrize("artifact", ["commit.json", "input_snapshot.json", "config_snapshot.json", "provenance.json"])
def test_missing_or_corrupt_run_cannot_turn_library_into_ready_result(reopened_experiment, artifact):
    state = reopened_experiment
    scope = _open_scope(state)
    path = state.raw.root / "runs" / state.manifest.candidate.run_id / artifact
    if artifact == "commit.json":
        path.unlink()
    else:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if artifact == "input_snapshot.json":
            payload["entries"][0]["source_frame_ref"]["asset_revision_id"] = "corrupted"
        elif artifact == "config_snapshot.json":
            payload["params"]["threshold"] = 0.99
        else:
            payload["output_schemas"][0]["schema_version"] = "corrupted.v9"
        path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises((LookupError, ValueError, RuntimeError, OSError)):
        read_saved_experiment(scope, state.bridge)
    assert state.persistence.load(state.live_context).experiments == (state.manifest,)


def _view_model(state):
    registry = build_default_temporal_provider_registry()
    model = SequenceWorkspaceViewModel(lambda: registry.descriptors, state.bridge,
        experiment_adapter=SequenceExperimentAdapter(state.bridge), experiment_persistence=state.persistence)
    # Empty catalog is sufficient for the history owner; no current producer is admitted.
    model._provider_descriptors = lambda: ()
    model.refresh(state.live_context)
    return model


def test_view_model_history_is_read_only_and_revokes_visible_result(reopened_experiment):
    state = reopened_experiment
    model = _view_model(state)
    before = model.snapshot()
    after = model.open_saved_experiment(state.manifest.experiment_id)
    assert after.experiment_read.status is SequencePresentationStatus.READY
    assert after.experiment_read.request_id
    assert (after.selection, after.baseline_ref, after.selected_run_id) == (before.selection, before.baseline_ref, before.selected_run_id)
    assert model.experiment_save_eligible is False
    state.current.clear_all_data()
    revoked = model.snapshot()
    assert revoked.experiment_read.status is SequencePresentationStatus.UNAVAILABLE
    assert revoked.experiment_read.request_id == after.experiment_read.request_id
    assert revoked.experiment_read.candidate_presentation is None


def test_late_read_cannot_publish_into_replaced_context(reopened_experiment, monkeypatch):
    from screen_selector.cv.sequences.adapters import experiment_read
    state = reopened_experiment
    model = _view_model(state)
    original = experiment_read.read_saved_experiment
    new_context = replace(state.live_context, context_revision=state.live_context.context_revision + 1)
    def changing_read(scope, query):
        result = original(scope, query)
        model.refresh(new_context)
        return result
    monkeypatch.setattr(experiment_read, "read_saved_experiment", changing_read)
    result = model.open_saved_experiment(state.manifest.experiment_id)
    assert result.context == new_context
    assert result.experiment_read is None


@pytest.mark.parametrize("change", ["binding", "library", "config", "viewport"])
def test_read_operation_rejects_changes_before_publication(reopened_experiment, monkeypatch, change):
    from screen_selector.cv.sequences.adapters import experiment_read

    state = reopened_experiment
    scope = _open_scope(state)
    original = experiment_read._read_projection

    def changed_after_read(manifest, query):
        result = original(manifest, query)
        if change == "binding":
            state.current.current_project_file_path = str(state.project_path.with_name("changed.json"))
        elif change == "library":
            state.current.data_manager.set_current_sequence_experiment_library_state(payload=SequenceExperimentLibrary(
                project_id=state.current.data_manager.current_project_id).to_dict())
        elif change == "config":
            path = state.raw._run_dir("B") / "config_snapshot.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["params"]["minimum_gap"] = 11
            path.write_text(json.dumps(payload), encoding="utf-8")
        else:
            # The selected frame 9 stays unchanged. Read-back must cover every
            # fetched viewport, not only the manifest's selected observation.
            path = next((state.raw._run_dir("B") / "chunks").glob("*.jsonl"))
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            rows[4]["payload"]["score"] = 0.123
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        return result

    monkeypatch.setattr(experiment_read, "_read_projection", changed_after_read)
    with pytest.raises((LookupError, ValueError, RuntimeError, OSError)):
        read_saved_experiment(scope, state.bridge)


def test_bounded_operation_does_not_leak_snapshots_or_live_capabilities(reopened_experiment):
    state = reopened_experiment
    scope = _open_scope(state)
    reader = state.scoped.immutable_experiment_reader(scope.authority)
    with reader.operation() as operation:
        config = operation.get_run_config("A")
        config["params"]["threshold"] = 0.9
        assert operation.get_run_config("A")["params"]["threshold"] == 0.35
        with pytest.raises(LookupError, match="outside"):
            operation.get_run("not-a-member")
        assert not hasattr(operation, "list_runs")
        assert not hasattr(operation, "build_runtime_evidence_ref")
    with pytest.raises(LookupError, match="closed"):
        operation.get_run("A")


def test_file_worker_uses_immutable_request_without_gui_owner_callbacks(reopened_experiment, monkeypatch):
    state = reopened_experiment
    main_thread = get_ident()
    checked = []
    original = state.persistence._verified_read_library

    def gui_only():
        assert get_ident() == main_thread, "DataManager access escaped the GUI thread"
        checked.append(get_ident())
        return original()

    monkeypatch.setattr(state.persistence, "_verified_read_library", gui_only)
    model = _view_model(state)
    request = model.prepare_saved_experiment_read(state.manifest.experiment_id)
    assert request is not None
    assert not hasattr(request, "authority") and not hasattr(request.source, "_validate_current")
    assert request.source.run_ids == ("A", "B")
    assert model.snapshot().experiment_read.status is SequencePresentationStatus.LOADING
    assert model.snapshot().experiment_read.request_id == request.request_id
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(read_saved_experiment_file, request, Event()).result(timeout=10)
    assert result.request_id == ""
    published = model.complete_saved_experiment_read(
        request.request_id, replace(result, request_id="worker-supplied-id"))
    assert published.experiment_read.status is SequencePresentationStatus.READY
    assert published.experiment_read.request_id == request.request_id
    assert checked and set(checked) == {main_thread}


@pytest.mark.parametrize("change", ["binding", "library", "new_request", "cancel", "invalidate"])
def test_file_worker_late_delivery_checks_gui_identity(reopened_experiment, monkeypatch, change):
    from screen_selector.cv.sequences.adapters import experiment_read

    state = reopened_experiment
    model = _view_model(state)
    request = model.prepare_saved_experiment_read(state.manifest.experiment_id)
    entered, release = Event(), Event()
    original = experiment_read._read_projection

    def slow_read(manifest, query):
        entered.set()
        assert release.wait(5)
        return original(manifest, query)

    monkeypatch.setattr(experiment_read, "_read_projection", slow_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(read_saved_experiment_file, request, Event())
        assert entered.wait(5)
        try:
            if change == "binding":
                state.current.current_project_file_path = str(state.project_path.with_name("changed.json"))
            elif change == "library":
                state.current.data_manager.set_current_sequence_experiment_library_state(payload=SequenceExperimentLibrary(
                    project_id=state.current.data_manager.current_project_id).to_dict())
            elif change == "new_request":
                replacement = model.prepare_saved_experiment_read(state.manifest.experiment_id)
                assert replacement.request_id != request.request_id
                assert model.snapshot().experiment_read.request_id == replacement.request_id
            elif change == "cancel":
                model.cancel_saved_experiment_read()
            else:
                model.invalidate_context()
        finally:
            release.set()
        result = future.result(timeout=10)
    snapshot = model.complete_saved_experiment_read(request.request_id, result)
    if change == "invalidate":
        assert snapshot is None
    else:
        expected = {"new_request": SequencePresentationStatus.LOADING, "cancel": SequencePresentationStatus.CANCELLED}
        assert snapshot.experiment_read.status is expected.get(change, SequencePresentationStatus.UNAVAILABLE)
        assert snapshot.experiment_read.request_id == (
            replacement.request_id if change == "new_request" else request.request_id)
        assert snapshot.experiment_read.candidate_presentation is None


def test_file_worker_honors_cancel_before_read(reopened_experiment):
    state = reopened_experiment
    request = _view_model(state).prepare_saved_experiment_read(state.manifest.experiment_id)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        read_saved_experiment_file(request, cancel)


def test_gui_rejects_worker_result_with_another_run_identity(reopened_experiment):
    state = reopened_experiment
    model = _view_model(state)
    request = model.prepare_saved_experiment_read(state.manifest.experiment_id)
    result = read_saved_experiment_file(request, Event())
    wrong = replace(result, candidate_presentation=replace(result.candidate_presentation, run_id="outside"))
    snapshot = model.complete_saved_experiment_read(request.request_id, wrong)
    assert snapshot.experiment_read.status is SequencePresentationStatus.UNAVAILABLE
    assert snapshot.experiment_read.request_id == request.request_id
    assert snapshot.experiment_read.candidate_presentation is None


@pytest.mark.parametrize("outcome", ["prepare_error", "worker_cancelled"])
def test_terminal_opening_keeps_public_identity_and_retry_allocates_new_one(
        reopened_experiment, monkeypatch, outcome):
    state = reopened_experiment
    model = _view_model(state)
    if outcome == "prepare_error":
        def unavailable(*_args):
            raise LookupError("saved_read_unavailable")
        monkeypatch.setattr(state.persistence, "issue_experiment_read", unavailable)
    ids = []
    for _ in range(2):
        request = model.prepare_saved_experiment_read(state.manifest.experiment_id)
        if outcome == "prepare_error":
            assert request is None
            snapshot = model.snapshot()
            assert snapshot.experiment_read.status is SequencePresentationStatus.UNAVAILABLE
        else:
            opening_id = model.snapshot().experiment_read.request_id
            snapshot = model.complete_saved_experiment_read(request.request_id, cancelled=True)
            assert snapshot.experiment_read.status is SequencePresentationStatus.CANCELLED
            assert snapshot.experiment_read.request_id == opening_id == request.request_id
        assert snapshot.experiment_read.request_id
        ids.append(snapshot.experiment_read.request_id)
    assert ids[0] != ids[1]
    assert model.clear_saved_experiment().experiment_read is None


def test_reopened_library_row_loads_real_file_worker_into_widget(reopened_experiment, qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QSignalSpy
    from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
    from screen_selector.cv.sequences.adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
    from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace

    state = reopened_experiment
    source = CaptureSequenceContextAdapter(
        project_ref=lambda: state.current.current_project_file_path,
        project_revision=lambda: state.current._project_generation,
        timeline_state=lambda: {"frame_count": 1, "current_frame": 0,
            "source_generation": 0,
            "timeline_id": state.live_context.timeline_id, "timeline_revision": 17},
        frame_count=lambda: 1, current_frame=lambda: 0,
        freeze_range=lambda *_: state.frozen,
    )
    model = _view_model(state)
    widget = SequenceWorkspace(context_adapter=source, view_model=model,
        authoring_adapter=SequenceCVAuthoringAdapter(source, lambda _: None))
    qtbot.addWidget(widget)
    widget.refresh_from_host()
    before = widget.snapshot
    playhead = QSignalSpy(widget.playhead_requested)
    gui_thread = get_ident()
    verify = state.persistence._verified_read_library

    def gui_only():
        assert get_ident() == gui_thread
        return verify()

    monkeypatch.setattr(state.persistence, "_verified_read_library", gui_only)
    assert widget.experiment_table.rowCount() == 1
    widget.experiment_table.cellDoubleClicked.emit(0, 0)
    assert widget.snapshot.experiment_read.status is SequencePresentationStatus.LOADING
    first_id = widget.snapshot.experiment_read.request_id
    assert first_id
    qtbot.waitUntil(lambda: widget.snapshot.experiment_read.status is SequencePresentationStatus.READY, timeout=10000)
    assert widget.snapshot.experiment_read.status is SequencePresentationStatus.READY
    assert widget.snapshot.experiment_read.request_id == first_id
    # Reopening the same durable record must be observable through public state.
    widget.experiment_table.cellDoubleClicked.emit(0, 0)
    second_id = widget.snapshot.experiment_read.request_id
    assert second_id and second_id != first_id
    assert widget.snapshot.experiment_read.status is SequencePresentationStatus.LOADING
    qtbot.waitUntil(lambda: widget.snapshot.experiment_read.status is SequencePresentationStatus.READY, timeout=10000)
    assert widget.snapshot.experiment_read.request_id == second_id
    values = {widget.experiment_read_parameters.item(row, 0).data(Qt.ItemDataRole.UserRole):
              tuple(widget.experiment_read_parameters.item(row, column).text() for column in (1, 2))
              for row in range(widget.experiment_read_parameters.rowCount())}
    assert values["threshold"] == ("0.35", "0.35")
    assert values["minimum_gap"] == ("8", "3")
    assert widget.snapshot.selection == before.selection
    assert widget.snapshot.selected_run_id == before.selected_run_id
    assert playhead.count() == 0
    widget.experiment_read_clear_button.click()
    assert widget.experiment_read_panel.isHidden()
