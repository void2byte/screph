from __future__ import annotations

import cv2
import numpy as np
import pytest
from types import SimpleNamespace

from screen_selector.capture.application.temporal_reader import (
    ImageSequenceTemporalFrameReader,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureSourceFrameResolver,
    RegisteredTemporalSource,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal import TemporalProjectBinding, TemporalRunSpec
from screen_selector.cv.temporal.diagnostic_processor import (
    FrameDigestDiagnosticProcessor,
)
from screen_selector.cv.temporal.service import (
    TemporalRunService,
    stable_input_snapshot_hash,
)
from screen_selector.cv.temporal.project_query import (
    ProjectBoundTemporalRunQueryService,
    TemporalProjectScopeError,
)
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceScope,
)


def _fixture(tmp_path):
    frame_path = tmp_path / "frame.png"
    assert cv2.imwrite(
        str(frame_path),
        np.full((3, 4, 3), 80, dtype=np.uint8),
    )
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=(str(frame_path),),
    )
    ref = SourceFrameRef(
        source.asset_id,
        source.asset_revision_id,
        source_frame_ordinal=0,
    )
    snapshot = TemporalInputSnapshot(
        "snapshot-project-bound",
        (TemporalInputEntry(0, ref),),
        timeline_id="timeline-a",
        timeline_revision=7,
    )
    reader = ImageSequenceTemporalFrameReader(
        CaptureSourceFrameResolver((RegisteredTemporalSource(source),))
    )
    return snapshot, reader


def test_temporal_service_persists_project_binding_in_snapshot_and_recipe(tmp_path):
    snapshot, reader = _fixture(tmp_path)
    binding = TemporalProjectBinding("project-a.screph", 3)
    run_spec = TemporalRunSpec(
        "project-bound-run",
        FrameDigestDiagnosticProcessor.processor_id,
        snapshot,
        project_binding=binding,
    )
    store = TemporalRunStoreService(tmp_path / "runs")

    TemporalRunService(store).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id),
        processor=FrameDigestDiagnosticProcessor(),
    )

    query = store.query_service()
    stored_input = query.get_run_input_snapshot(run_spec.run_id)
    stored_config = query.get_run_config(run_spec.run_id)
    recipe_source = stored_config["execution_recipe"]["source"]

    assert stored_input["project_ref"] == "project-a.screph"
    assert stored_input["project_generation"] == 3
    assert stored_config["project_binding"] == binding.to_dict()
    assert recipe_source["project_ref"] == "project-a.screph"
    assert recipe_source["project_generation"] == 3

    detail = SequenceResultQueryAdapter(query).get_context_run_detail(
        SequenceContext(
            project_ref="project-a.screph",
            project_revision=3,
            timeline_id="timeline-a",
            timeline_revision=7,
            source_frame_count=1,
            scope=SequenceScope(0, 0, 0),
        ),
        run_spec.run_id,
    )
    assert detail.recipe_hash == stored_config["execution_recipe_hash"]
    assert detail.execution_scope == "offline_range"
    assert detail.runtime_id == "screph.cv.temporal.sequential.v1"


def test_project_binding_participates_in_input_identity_hash(tmp_path):
    snapshot, _reader = _fixture(tmp_path)
    first = TemporalRunSpec(
        "first",
        FrameDigestDiagnosticProcessor.processor_id,
        snapshot,
        project_binding=TemporalProjectBinding("project-a.screph", 1),
    )
    equivalent = TemporalRunSpec(
        "second",
        FrameDigestDiagnosticProcessor.processor_id,
        snapshot,
        project_binding=TemporalProjectBinding("project-a.screph", 1),
    )
    another_project = TemporalRunSpec(
        "third",
        FrameDigestDiagnosticProcessor.processor_id,
        snapshot,
        project_binding=TemporalProjectBinding("project-b.screph", 1),
    )

    assert stable_input_snapshot_hash(first) == stable_input_snapshot_hash(equivalent)
    assert stable_input_snapshot_hash(first) != stable_input_snapshot_hash(
        another_project
    )


def test_project_bound_query_filters_list_and_guards_every_run_lookup():
    records = tuple(
        SimpleNamespace(run_id=run_id)
        for run_id in ("current", "foreign", "legacy")
    )
    snapshots = {
        "current": {"project_ref": "project-a"},
        "foreign": {"project_ref": "project-b"},
        "legacy": {},
    }

    class _Query:
        def list_runs(self):
            return records

        def get_run_input_snapshot(self, run_id):
            return snapshots[run_id]

        def get_run_input_binding(self, run_id):
            return snapshots[run_id]

        def get_run(self, run_id):
            return next(item for item in records if item.run_id == run_id)

        def query_frame(self, run_id, frame_ref):
            return (run_id, frame_ref)

        def query_track_inventory(self, run_id):
            return (run_id,)

    query = ProjectBoundTemporalRunQueryService(
        _Query(),
        lambda: TemporalProjectBinding("project-a", 1),
    )

    assert [item.run_id for item in query.list_runs()] == ["current"]
    assert query.get_run("current").run_id == "current"
    assert query.query_frame("current", "frame") == ("current", "frame")
    assert query.query_track_inventory("current") == ("current",)
    with pytest.raises(TemporalProjectScopeError, match="another project"):
        query.get_run("foreign")
    with pytest.raises(TemporalProjectScopeError, match="no project binding"):
        query.query_frame("legacy", "frame")


def test_project_bound_query_rejects_foreign_project_generation():
    class _Query:
        def get_run_input_snapshot(self, _run_id):
            return {
                "project_ref": "project-a",
                "project_generation": 2,
            }

    query = ProjectBoundTemporalRunQueryService(
        _Query(),
        lambda: TemporalProjectBinding("project-a", 3),
    )

    with pytest.raises(TemporalProjectScopeError, match="project revision"):
        query.get_run_input_snapshot("run")
