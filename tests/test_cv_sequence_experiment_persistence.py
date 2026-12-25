from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.cv.sequences.adapters.experiment import (
    SequenceExperimentAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequencePresentationStatus,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
    SequenceExperimentLibrary,
    SequenceExperimentManifest,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    SEQUENCE_EXPERIMENT_PROJECT_FIELD,
    SelectorSequenceExperimentPersistenceAdapter,
    load_sequence_experiment_project_artifact,
    write_sequence_experiment_project_artifact,
)
from tests.test_cv_sequence_compare import (
    _CompareQuery,
    _context,
    _pair_selection,
    _sample_presentation,
    _window_selection,
)
from tests.test_selector_cv_metadata_persistence import (
    _DummyCanvasController,
)
from tests.test_cv_sequence_frame_experiment import _frame_experiment_fixture


_PROJECT_ID = "00000000-0000-0000-0000-000000000050"


def _ready_manifest(
    *,
    project_ref: str = "project-a",
    created_at: datetime | None = None,
) -> SequenceExperimentManifest:
    context = replace(_context(), project_ref=project_ref)
    query = _CompareQuery()
    query.details = {
        run_id: replace(detail, project_ref=project_ref)
        for run_id, detail in query.details.items()
    }
    adapter = SequenceExperimentAdapter(
        query,
        clock=lambda: created_at
        or datetime(2026, 7, 29, 12, 0, tzinfo=timezone.utc),
    )
    baseline_ref = adapter.pin_baseline(context, "baseline")
    comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    selection = _pair_selection(context)
    query.presentations["baseline"] = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        comparison,
        selection,
        _sample_presentation(
            context,
            "candidate",
            offset=1.0,
        ),
    )
    assert sample is not None
    return adapter.build_manifest(
        context,
        baseline_ref,
        comparison,
        selection,
        sample,
    )


def test_ready_pair_comparison_builds_strict_exploratory_manifest():
    manifest = _ready_manifest()
    later = _ready_manifest(
        created_at=datetime(2026, 7, 29, 13, 0, tzinfo=timezone.utc)
    )

    assert manifest.experiment_id == later.experiment_id
    assert manifest.classification == "exploratory"
    assert manifest.qualification_status == "not_evaluated"
    assert manifest.qualification_record_ref == ""
    assert manifest.selected_input.input_kind == "pair"
    assert manifest.selected_input.view_kind == "plot"
    assert manifest.baseline.input_snapshot_hash == (
        manifest.candidate.input_snapshot_hash
    )
    assert SequenceExperimentManifest.from_mapping(
        manifest.to_dict()
    ) == manifest

    invalid = manifest.to_dict()
    invalid["qualification_status"] = "qualified"
    try:
        SequenceExperimentManifest.from_mapping(invalid)
    except ValueError as exc:
        assert "qualification_status" in str(exc)
    else:
        raise AssertionError("A plausible qualification fallback was accepted.")


def test_manifest_builder_rejects_partial_comparison():
    context = _context()
    query = _CompareQuery(candidate_next_cursor="more")
    adapter = SequenceExperimentAdapter(query)
    baseline_ref = adapter.pin_baseline(context, "baseline")
    comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    selection = _pair_selection(context)
    query.presentations["baseline"] = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        comparison,
        selection,
        _sample_presentation(
            context,
            "candidate",
            offset=1.0,
        ),
    )
    assert comparison.status is SequencePresentationStatus.PARTIAL
    assert sample is not None

    try:
        adapter.build_manifest(
            context,
            baseline_ref,
            comparison,
            selection,
            sample,
        )
    except ValueError as exc:
        assert "ready exact-input" in str(exc)
    else:
        raise AssertionError("A partial comparison was persisted.")


def test_ready_window_comparison_persists_exact_bounded_input():
    context = _context()
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(
        query,
        clock=lambda: datetime(
            2026,
            7,
            29,
            12,
            30,
            tzinfo=timezone.utc,
        ),
    )
    baseline_ref = adapter.pin_baseline(context, "baseline")
    comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    selection = _window_selection(context)
    baseline = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    candidate = _sample_presentation(
        context,
        "candidate",
        offset=0.5,
    )
    baseline = replace(
        baseline,
        output_presentation=replace(
            baseline.output_presentation,
            input_kind="window",
            input_start_frame=1,
            input_end_frame=3,
        ),
    )
    candidate = replace(
        candidate,
        output_presentation=replace(
            candidate.output_presentation,
            input_kind="window",
            input_start_frame=1,
            input_end_frame=3,
        ),
    )
    query.presentations["baseline"] = baseline
    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        comparison,
        selection,
        candidate,
    )
    assert sample is not None

    manifest = adapter.build_manifest(
        context,
        baseline_ref,
        comparison,
        selection,
        sample,
    )

    assert manifest.selected_input.input_kind == "window"
    assert (
        manifest.selected_input.start_frame,
        manifest.selected_input.end_frame,
        manifest.selected_input.anchor_frame,
    ) == (1, 3, 2)


def test_project_artifact_roundtrip_rejects_content_hash_mismatch(tmp_path):
    artifact_root = tmp_path / "project_artifacts"
    library = SequenceExperimentLibrary(
        project_id=_PROJECT_ID
    ).with_manifest(_ready_manifest())
    project_ref = write_sequence_experiment_project_artifact(
        artifact_store=ArtifactStore(artifact_root),
        library_payload=library.to_dict(),
        project_id=_PROJECT_ID,
    )
    project_payload = {
        "project_info": {"project_id": _PROJECT_ID},
        SEQUENCE_EXPERIMENT_PROJECT_FIELD: project_ref,
    }

    loaded = load_sequence_experiment_project_artifact(
        project_payload=project_payload,
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
    )

    assert loaded.ok is True
    assert loaded.library == library
    artifact_path = artifact_root / SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
    payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    payload["revision"] += 1
    artifact_path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )

    corrupted = load_sequence_experiment_project_artifact(
        project_payload=project_payload,
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
    )

    assert corrupted.ok is False
    assert "content hash mismatch" in corrupted.error
    assert corrupted.library is None


class _ProjectOwner:
    def __init__(self, project_path: Path) -> None:
        self.current_project_dir = str(project_path.parent)
        self.current_artifact_root_rel = (
            f"{project_path.stem}_artifacts"
        )
        self.current_project_id = _PROJECT_ID
        self._state = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }
        self.autosave_calls = 0

    def get_current_sequence_experiment_library_state(self):
        return dict(self._state)

    def set_current_sequence_experiment_library_state(self, **state):
        self._state = dict(state)

    def trigger_auto_save(self):
        self.autosave_calls += 1


def test_selector_adapter_saves_idempotently_through_project_owner(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    owner = _ProjectOwner(project_path)
    adapter = SelectorSequenceExperimentPersistenceAdapter(
        owner,
        current_project_ref=lambda: str(project_path),
    )
    context = replace(_context(), project_ref=str(project_path))
    manifest = _ready_manifest(project_ref=str(project_path))

    empty = adapter.load(context)
    first = adapter.save(context, manifest)
    second = adapter.save(context, manifest)

    assert empty.status is SequencePresentationStatus.EMPTY
    assert first.status is SequencePresentationStatus.READY
    assert len(first.experiments) == 1
    assert len(second.experiments) == 1
    assert owner.autosave_calls == 2
    assert (
        tmp_path
        / "project_artifacts"
        / SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
    ).exists()

    stale_context = replace(context, project_revision=3)
    unavailable = adapter.save(stale_context, manifest)
    assert unavailable.status is SequencePresentationStatus.UNAVAILABLE
    assert unavailable.issue_codes == (
        "sequence_experiment_context_changed",
    )


def test_data_manager_save_load_carries_experiment_through_staging(tmp_path):
    project_path = tmp_path / "project.json"
    save_manager = DataManager(_DummyCanvasController())
    library = SequenceExperimentLibrary(
        project_id=save_manager.current_project_id
    ).with_manifest(_ready_manifest())
    save_manager.set_current_sequence_experiment_library_state(
        payload=library.to_dict()
    )

    assert save_manager.save_annotations(
        str(project_path),
        project_name="Sequence experiments",
    )
    project_payload = json.loads(
        project_path.read_text(encoding="utf-8")
    )
    project_ref = project_payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD]
    assert project_ref["experiment_count"] == 1
    assert project_ref["revision"] == 1

    load_manager = DataManager(_DummyCanvasController())
    load_manager.load_annotations(str(project_path))
    state = load_manager.get_current_sequence_experiment_library_state()

    assert state["error"] == ""
    assert SequenceExperimentLibrary.from_mapping(state["payload"]) == library


def test_autosave_snapshot_carries_project_identity_and_experiment(tmp_path):
    project_path = tmp_path / "autosave_session.json"
    manager = DataManager(_DummyCanvasController())
    library = SequenceExperimentLibrary(
        project_id=manager.current_project_id
    ).with_manifest(_ready_manifest())
    snapshot = SimpleNamespace(
        canvas_controller=_DummyCanvasController(),
        current_project_id=manager.current_project_id,
        current_project_dir="",
        current_artifact_root_rel="",
        current_sequence_experiment_library_state={
            "payload": library.to_dict(),
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        },
        current_save_profile_payload={},
        current_cv_delivery_profile=manager.get_current_cv_delivery_profile(),
        current_cv_variant_library_state=manager.get_current_cv_variant_library_state(),
        current_capture_context={},
        prepared_capture_context={},
        project_timeline_state=None,
        timeline_selection_snapshot=None,
    )

    assert manager.save_annotations_from_snapshot(
        snapshot,
        str(project_path),
        project_name="Autosave Session",
    )
    payload = json.loads(project_path.read_text(encoding="utf-8"))

    assert payload["project_info"]["project_id"] == manager.current_project_id
    assert (
        payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD]["experiment_count"]
        == 1
    )


@pytest.fixture
def frame_publication(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    fixture = _frame_experiment_fixture(
        tmp_path, project_ref=str(project_path)
    )
    owner = _ProjectOwner(project_path)
    persistence = SelectorSequenceExperimentPersistenceAdapter(
        owner, current_project_ref=lambda: str(project_path)
    )
    return SimpleNamespace(
        context=fixture.context, manifest=fixture.manifest,
        project_path=project_path, owner=owner, persistence=persistence,
        artifact_path=tmp_path / "project_artifacts" / (
            SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
        ),
    )


@pytest.mark.parametrize("operation", ["write_json", "replace_json"])
def test_frame_v2_artifact_publication_failure_preserves_previous_state(
    frame_publication, monkeypatch, operation
):
    fixture = frame_publication
    manifest = fixture.manifest
    previous_bytes = None
    if operation == "replace_json":
        first = fixture.persistence.save(fixture.context, manifest)
        assert first.status is SequencePresentationStatus.READY
        previous_bytes = fixture.artifact_path.read_bytes()
        manifest = replace(
            manifest, evaluation_protocol_ref="protocol.frame.review.v1",
            experiment_id="",
        )
    previous_state = fixture.owner.get_current_sequence_experiment_library_state()
    previous_autosave_calls = fixture.owner.autosave_calls
    calls = []

    def fail_publication(_store, *args, **kwargs):
        calls.append((args, kwargs))
        raise OSError("injected FRAME publication failure")

    monkeypatch.setattr(ArtifactStore, operation, fail_publication)
    result = fixture.persistence.save(fixture.context, manifest)

    assert len(calls) == 1
    assert result.status is SequencePresentationStatus.FAILED
    assert result.issue_codes == ("sequence_experiment_library_write_failed",)
    assert "injected FRAME publication failure" in result.message
    assert fixture.owner.get_current_sequence_experiment_library_state() == previous_state
    assert fixture.owner.autosave_calls == previous_autosave_calls
    if previous_bytes is None:
        assert not fixture.artifact_path.exists()
    else:
        assert fixture.artifact_path.read_bytes() == previous_bytes
        assert fixture.persistence.load(fixture.context).experiments == (
            fixture.manifest,
        )


def test_frame_v2_autosave_failure_reports_partial_artifact_publication(
    frame_publication, monkeypatch
):
    fixture = frame_publication

    def fail_autosave():
        fixture.owner.autosave_calls += 1
        raise OSError("injected FRAME autosave failure")

    monkeypatch.setattr(fixture.owner, "trigger_auto_save", fail_autosave)
    result = fixture.persistence.save(fixture.context, fixture.manifest)

    assert result.status is SequencePresentationStatus.PARTIAL
    assert result.issue_codes == ("sequence_experiment_autosave_failed",)
    assert "injected FRAME autosave failure" in result.message
    assert result.artifact_ref == "experiments/sequence_experiments.v2.json"
    assert result.experiments == (fixture.manifest,)
    assert fixture.owner.autosave_calls == 1
    library = SequenceExperimentLibrary.from_mapping(json.loads(
        fixture.artifact_path.read_text(encoding="utf-8")
    ))
    assert library.schema_version == "sequence-experiment-library.v2"
    assert library.experiments == (fixture.manifest,)
    assert library.experiments[0].selected_input.input_kind == "frame"
    assert SequenceExperimentLibrary.from_mapping(
        fixture.owner.get_current_sequence_experiment_library_state()["payload"]
    ) == library
    assert SEQUENCE_EXPERIMENT_PROJECT_FIELD not in json.loads(
        fixture.project_path.read_text(encoding="utf-8")
    )
