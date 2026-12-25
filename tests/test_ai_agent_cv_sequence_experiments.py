"""Finite experiment tools over real Sequence, OpenCV, store and artifact owners.

These are local owner checks, not native-model qualification.
"""
from dataclasses import replace
import pytest

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_sequence_schemas import sequence_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.cv.sequences.adapters.experiment import SequenceExperimentAdapter
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.selector.persistence.sequence_experiment_artifacts import SelectorSequenceExperimentPersistenceAdapter
from tests.test_ai_agent_cv_sequence import _ExecutionSource, _owners, _apply, _spec
from tests.test_cv_sequence_experiment_persistence import _ProjectOwner


class _LocalSource(_ExecutionSource):
    def freeze_replay_sources(self, snapshot, store, **bounds):
        from screen_selector.capture.application.frozen_source_catalog import ReplaySourceUnsupported
        raise ReplaySourceUnsupported("Synthetic local fixture has no durable replay catalog.")


def _read(adapter, name, **inputs):
    return adapter.apply(ActionRequest("cv.sequence." + name, inputs), _spec(name))


def _experiment_owners(qtbot, tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    query = store.query_service()
    panel, workspace, video, source = _owners(qtbot, source=_LocalSource(),
        run_service=TemporalRunService(store), query=query)
    owner = _ProjectOwner(tmp_path / "project.json")
    persistence = SelectorSequenceExperimentPersistenceAdapter(owner, current_project_ref=lambda: "project-a")
    query_port = SequenceResultQueryAdapter(query)
    # Compose the same real widget with synchronous bounded projection for this
    # local test; production keeps its existing asynchronous presenter.
    workspace._view_model = SequenceWorkspaceViewModel(video.controller.provider_registry.descriptors,
        query_port, experiment_adapter=SequenceExperimentAdapter(query_port),
        experiment_persistence=persistence, defer_presentation_queries=False)
    workspace.command_snapshot()
    adapter = CVAgentAdapter(panel)
    flow = next(item.provider_id for item in video.controller.provider_registry.descriptors()
                if item.method_id == "estimate_optical_flow")
    _apply(adapter, "select_frame", frame_index=2)
    _apply(adapter, "select_method", provider_id=flow)
    return adapter, workspace, video, source, owner


def test_real_runs_exact_pair_save_and_baseline_undo(qtbot, tmp_path):
    adapter, workspace, video, source, owner = _experiment_owners(qtbot, tmp_path)
    try:
        runs = []
        for _ in range(2):
            run = _apply(adapter, "run").output_payload["runtime_run_id"]
            qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
            runs.append(run)
        _apply(adapter, "select_run", runtime_run_id=runs[0])
        pinned = _apply(adapter, "pin_baseline")
        assert workspace.snapshot.baseline_ref.run_id == runs[0]
        _apply(adapter, "select_run", runtime_run_id=runs[1])
        compared = _read(adapter, "read_comparison")
        assert compared.status is ActionStatus.APPLIED, compared
        assert compared.output_payload["save_ready"], compared.output_payload
        assert compared.output_payload["selected_input"]["reference"]["timeline_frame_index"] == 1
        assert compared.output_payload["selected_input"]["target"]["timeline_frame_index"] == 2
        workspace._view_model._defer_presentation_queries = True
        reread = _read(adapter, "read_comparison")
        assert reread.output_payload["save_ready"]
        assert reread.output_payload["revision"] == compared.output_payload["revision"]
        saved = _apply(adapter, "save_experiment")
        assert saved.output_payload["qualification_status"] == "not_evaluated"
        library = _read(adapter, "read_experiments", limit=1).output_payload
        assert len(library["experiments"]) == 1
        manifest = library["experiments"][0]
        assert manifest["classification"] == "exploratory"
        assert manifest["baseline_run_id"] == runs[0]
        assert manifest["candidate_run_id"] == runs[1]
        qualification = _read(adapter, "read_qualification", experiment_id=manifest["experiment_id"])
        assert qualification.output_payload["qualification_status"] == "not_evaluated"
        assert qualification.output_payload["qualification"] is None
        assert owner.autosave_calls == 1
        assert tuple(tmp_path.glob("project_artifacts/**/*.json"))
        cleared = _apply(adapter, "clear_baseline")
        assert workspace.snapshot.baseline_ref is None
        restored = adapter.revert(cleared.output_payload["revert_token"])
        assert restored.status is ActionStatus.APPLIED, restored
        assert workspace.snapshot.baseline_ref.run_id == runs[0]
        assert workspace.snapshot.selected_run_id == runs[1]
        # A foreign change invalidates an earlier undo receipt.
        stale = adapter.revert(pinned.output_payload["revert_token"])
        assert stale.status is ActionStatus.BLOCKED
        assert source.current == 2
    finally:
        video.controller.shutdown()


def test_unknown_run_qualification_and_stale_preview_fail_closed(qtbot, tmp_path):
    adapter, workspace, video, _source, _owner = _experiment_owners(qtbot, tmp_path)
    try:
        unknown = adapter.preview(ActionRequest("cv.sequence.select_run", {
            "runtime_run_id": "another-project-run", "expected_revision": adapter.sequence.snapshot()[1]["revision"]}), _spec("select_run"))
        assert unknown.status is ActionStatus.BLOCKED
        assert _read(adapter, "read_qualification", experiment_id="foreign").status is ActionStatus.BLOCKED
        assert adapter.preview(ActionRequest("cv.sequence.save_experiment", {
            "expected_revision": adapter.sequence.snapshot()[1]["revision"]}), _spec("save_experiment")).status is ActionStatus.BLOCKED
        started = _apply(adapter, "run").output_payload
        qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
        _apply(adapter, "select_run", runtime_run_id=started["runtime_run_id"])
        revision = adapter.sequence.snapshot()[1]["revision"]
        request = ActionRequest("cv.sequence.pin_baseline", {"expected_revision": revision})
        preview = adapter.preview(request, _spec("pin_baseline"))
        assert preview.status is ActionStatus.PREVIEW
        workspace.pin_baseline()
        result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), _spec("pin_baseline"))
        assert result.status is ActionStatus.BLOCKED
    finally:
        video.controller.shutdown()


def test_experiment_tools_have_no_path_or_evaluation_authority():
    specs = {spec.kind: spec for spec in sequence_specs()}
    for name in ("select_run", "pin_baseline", "clear_baseline", "save_experiment"):
        assert specs["cv.sequence." + name].permission_required
    for name in ("read_comparison", "read_experiments", "read_qualification"):
        assert not specs["cv.sequence." + name].permission_required
        assert specs["cv.sequence." + name].input_schema["additionalProperties"] is False
    assert specs["cv.sequence.read_qualification"].input_schema["required"] == ["experiment_id"]


@pytest.mark.parametrize("failure", ["owner_write", "autosave"])
def test_experiment_save_reports_actual_owner_failure(qtbot, tmp_path, monkeypatch, failure):
    adapter, workspace, video, _source, owner = _experiment_owners(qtbot, tmp_path)
    try:
        runs = []
        for _ in range(2):
            started = _apply(adapter, "run").output_payload
            qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
            runs.append(started["runtime_run_id"])
        _apply(adapter, "select_run", runtime_run_id=runs[0])
        _apply(adapter, "pin_baseline")
        _apply(adapter, "select_run", runtime_run_id=runs[1])
        def fail(*_args, **_kwargs):
            raise OSError("injected project owner failure")
        monkeypatch.setattr(owner, "set_current_sequence_experiment_library_state" if failure == "owner_write"
                            else "trigger_auto_save", fail)
        request = ActionRequest("cv.sequence.save_experiment", {
            "expected_revision": adapter.sequence.snapshot()[1]["revision"]})
        preview = adapter.preview(request, _spec("save_experiment"))
        assert preview.status is ActionStatus.PREVIEW
        result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), _spec("save_experiment"))
        output = result.output_payload
        if failure == "owner_write":
            assert result.status is ActionStatus.BLOCKED
            assert output["library_status"] == "failed" and output["artifact_written"] is False
            assert "sequence_experiment_library_write_failed" in output["issue_codes"]
        else:
            assert result.status is ActionStatus.APPLIED
            assert output["library_status"] == "partial" and output["artifact_written"] and output["autosave_pending"]
            assert "sequence_experiment_autosave_failed" in output["issue_codes"]
    finally:
        video.shutdown()
