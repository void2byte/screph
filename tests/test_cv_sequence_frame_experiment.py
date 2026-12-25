"""FRAME A/B evidence from real native execution and committed temporal runs."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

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
    MediaSourceSpec,
    SOURCE_KIND_IMAGE_FOLDER,
)
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import (
    TemporalRunIndexUnavailableError,
    TemporalRunStoreService,
)
from screen_selector.cv.sequences.adapters.experiment import SequenceExperimentAdapter
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequencePresentationStatus,
    SequenceScope,
    SequenceSelection,
    SequenceTimelineSampleRef,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SequenceExperimentLibrary,
    SequenceExperimentManifest,
    SequenceExperimentRunRef,
)
from screen_selector.cv.temporal.contracts import (
    TemporalProjectBinding,
    TemporalRunSpec,
)
from screen_selector.cv.temporal.processors.scene_boundary import (
    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
    NativeSceneDifferenceProcessor,
)
from screen_selector.cv.temporal.service import TemporalRunService


def _frame_experiment_fixture(
    tmp_path, *, project_ref=None, project_revision=1,
    entries_transform=None, build_manifest=True,
):
    """Reusable real store fixture; no demo package or test query authority."""
    image_root = tmp_path / "inputs"
    image_root.mkdir(parents=True)
    paths = []
    for index in range(13):
        level = 0 if index < 4 or index >= 9 else 255
        path = image_root / f"frame_{index:02d}.png"
        assert cv2.imwrite(str(path), np.full((12, 16, 3), level, np.uint8))
        paths.append(path)
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(image_root),
        asset_id="frame-test-asset",
        asset_revision_id="frame-test-revision",
        clip_id="frame-test-clip",
        resolved_frame_paths=tuple(str(path) for path in paths),
    )
    refs = tuple(
        SourceFrameRef(source.asset_id, source.asset_revision_id,
                       source_frame_ordinal=index)
        for index in range(13)
    )
    entries = tuple(
        TemporalInputEntry(index, ref, TimelinePlacement(
            "scene-timeline", 1, source.clip_id, index, ref
        ))
        for index, ref in enumerate(refs)
    )
    if entries_transform is not None:
        entries = entries_transform(entries)
    frozen = TemporalInputSnapshot("frame-test-frozen", entries, "scene-timeline", 1)
    context = SequenceContext(
        project_ref=str(project_ref or tmp_path / "project.json"),
        project_revision=project_revision,
        timeline_id="scene-timeline", timeline_revision=1,
        source_frame_count=13, scope=SequenceScope(0, 12, 9),
        source_snapshot_ref=frozen.snapshot_id,
    )
    store = TemporalRunStoreService(tmp_path / "temporal")
    owner_query = store.query_service()
    query = SequenceResultQueryAdapter(
        owner_query, require_output_schema_presentation=True
    )
    service = TemporalRunService(store)
    registry = build_default_temporal_provider_registry()
    details = {}
    for run_id, gap in (("A", 8), ("B", 3)):
        reader = ImageSequenceTemporalFrameReader(
            CaptureSourceFrameResolver((RegisteredTemporalSource(source),))
        )
        spec = TemporalRunSpec(
            run_id, NativeSceneDifferenceProcessor.processor_id, frozen,
            {"threshold": 0.35, "minimum_gap": gap},
            project_binding=TemporalProjectBinding(
                context.project_ref, project_revision
            ),
        )
        outcome = service.execute(
            run_spec=spec, reader=reader,
            read_spec=TemporalReadSpec(frozen, reader.implementation_id),
            processor=registry.create(NativeSceneDifferenceProcessor.processor_id),
        )
        assert outcome.status.value == "completed"
        owner_query.validate_terminal_commit(
            run_id, required_indexes=("result_catalog", "frame_locations")
        )
        details[run_id] = query.get_context_run_detail(context, run_id)
    selection = SequenceSelection(
        context.digest, 1, "B", 9, output_kind="scene_boundary",
        input_ref=SequenceTimelineSampleRef(
            context.digest, context.timeline_id, context.timeline_revision, 9
        ),
    )
    presentation = query.query_context_presentation(context, "B", selection=selection)
    adapter = SequenceExperimentAdapter(
        query, clock=lambda: datetime(2026, 10, 8, 12, tzinfo=timezone.utc)
    )
    baseline = adapter.pin_baseline(context, "A")
    comparison = adapter.compare_runs(context, baseline, "B")
    sample = adapter.compare_selected_input(
        context, baseline, comparison, selection, presentation
    )
    manifest = (
        adapter.build_manifest(context, baseline, comparison, selection, sample)
        if build_manifest else None
    )
    return SimpleNamespace(
        context=context, query=query, owner_query=owner_query, adapter=adapter,
        store=store, frozen=frozen, paths=tuple(paths), details=details,
        baseline=baseline, comparison=comparison, selection=selection,
        presentation=presentation, sample=sample, manifest=manifest,
        manifests=(manifest,) if manifest is not None else (),
    )


@pytest.fixture
def frame_experiment(tmp_path):
    return _frame_experiment_fixture(tmp_path)


def _build(fixture, **changes):
    arguments = dict(
        context=fixture.context, baseline_ref=fixture.baseline,
        run_comparison=fixture.comparison, selection=fixture.selection,
        sample_comparison=fixture.sample,
    )
    arguments.update(changes)
    return fixture.adapter.build_manifest(**arguments)


def _mutate_document(fixture, name, mutation):
    path = fixture.owner_query._run_dir("B") / name
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutation(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_native_frame_comparison_preserves_score_and_boolean_boundary(frame_experiment):
    fixture = frame_experiment
    assert fixture.comparison.status is SequencePresentationStatus.READY
    assert fixture.sample.status is SequencePresentationStatus.READY
    values = {item.column.path: item for item in fixture.sample.values}
    assert values["score"].baseline_value == values["score"].candidate_value == 1.0
    assert values["score"].delta == 0.0
    assert values["boundary"].baseline_value is False
    assert values["boundary"].candidate_value is True
    assert values["boundary"].delta is None
    for run_id, boundaries in (("A", [4]), ("B", [4, 9])):
        projections = fixture.owner_query.project_to_timeline(
            run_id, timeline_id=fixture.context.timeline_id,
            timeline_revision=fixture.context.timeline_revision,
            start_frame=0, end_frame=12, require_indexed=True,
        )
        assert [item.timeline_frame_index for item in projections
                if item.observations[0].payload["boundary"]] == boundaries
        assert len(projections) == 13
        schema = fixture.query.get_context_output_schemas(fixture.context, run_id)[0]
        assert schema.schema_version == NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION
        assert schema.alignment.value == "frame"
        assert fixture.details[run_id].implementation_id == "screph.native.scene_difference"
        assert fixture.details[run_id].runtime_id


def test_native_frame_manifest_roundtrip_resolves_exact_frozen_input(frame_experiment):
    fixture = frame_experiment
    manifest = fixture.manifest
    assert manifest.selected_input.input_kind == "frame"
    assert (manifest.selected_input.start_frame, manifest.selected_input.end_frame,
            manifest.selected_input.anchor_frame) == (9, 9, 9)
    identities = tuple(
        fixture.query.validate_context_experiment_run(
            fixture.context, run_ref, selected_frame=9, output_kind="scene_boundary"
        )
        for run_ref in (manifest.baseline, manifest.candidate)
    )
    assert identities == ((9, fixture.frozen.entries[9].source_frame_ref),) * 2
    assert SequenceExperimentManifest.from_mapping(manifest.to_dict()) == manifest
    library = SequenceExperimentLibrary(project_id="frame-project").with_manifest(manifest)
    assert SequenceExperimentLibrary.from_mapping(library.to_dict()) == library


@pytest.mark.parametrize("change", ["source", "index", "order", "hash"])
def test_builder_rejects_changed_frozen_input(frame_experiment, change):
    fixture = frame_experiment
    if change == "hash":
        _mutate_document(fixture, "run_record.json",
                         lambda payload: payload.update(input_snapshot_hash="0" * 64))
    else:
        def mutate(payload):
            if change == "source":
                ref = payload["entries"][9]["source_frame_ref"]
                ref["asset_revision_id"] = "changed-source-revision"
                payload["entries"][9]["timeline_placement"]["source_frame_ref"] = deepcopy(ref)
            elif change == "index":
                payload["entries"][9]["timeline_placement"]["timeline_frame_index"] = 8
            else:
                payload["entries"][8], payload["entries"][9] = (
                    payload["entries"][9], payload["entries"][8]
                )
        _mutate_document(fixture, "input_snapshot.json", mutate)
    with pytest.raises(ValueError):
        _build(fixture)


def test_builder_rejects_missing_terminal_commit(frame_experiment):
    fixture = frame_experiment
    (fixture.owner_query._run_dir("B") / "commit.json").unlink()
    with pytest.raises(TemporalRunIndexUnavailableError, match="not committed"):
        _build(fixture)


def test_validation_rejects_wrong_origin_project_generation(frame_experiment):
    fixture = frame_experiment
    with pytest.raises(ValueError, match="project/timeline"):
        fixture.query.validate_context_experiment_run(
            replace(fixture.context, project_revision=fixture.context.project_revision + 1),
            fixture.manifest.candidate, selected_frame=9, output_kind="scene_boundary",
        )


@pytest.mark.parametrize("kind", ["pair", "window"])
def test_historical_validation_rejects_selection_endpoint_outside_frozen_input(frame_experiment, kind):
    from screen_selector.cv.sequences.adapters.experiment_validation import validate_manifest_run

    fixture = frame_experiment
    # A self-consistent manifest digest does not prove that a referenced
    # endpoint exists in the persisted input snapshot.
    selected = replace(fixture.manifest.selected_input, input_kind=kind,
                       start_frame=0, end_frame=99, anchor_frame=99)
    manifest = replace(fixture.manifest, selected_input=selected, experiment_id="")
    with pytest.raises(ValueError, match="frozen input endpoint"):
        validate_manifest_run(fixture.owner_query, manifest, "B")


@pytest.mark.parametrize("change", ["duplicate", "source", "sequence"])
def test_owner_validation_rejects_selected_observation_identity(
    frame_experiment, monkeypatch, change
):
    fixture = frame_experiment
    original = fixture.owner_query.project_to_timeline

    def corrupt_projection(run_id, **kwargs):
        projections = original(run_id, **kwargs)
        if run_id != "B":
            return projections
        projection = projections[0]
        observation = projection.observations[0]
        if change == "duplicate":
            observations = (observation, observation)
        elif change == "source":
            observations = (replace(
                observation, source_frame_ref=fixture.frozen.entries[4].source_frame_ref
            ),)
        else:
            observations = (replace(observation, sequence_number=4),)
        return (replace(projection, observations=observations),)

    # Inject a broken projection at the store seam; commit/config/snapshot
    # validation still reads the actual files through the production owner.
    monkeypatch.setattr(fixture.owner_query, "project_to_timeline", corrupt_projection)
    with pytest.raises(ValueError, match="observation|output observation"):
        _build(fixture)


def test_builder_rejects_changed_persisted_output_schema(frame_experiment):
    fixture = frame_experiment
    def mutate(payload):
        payload["output_schemas"][0]["schema_version"] = "changed.scene.v1"
    _mutate_document(fixture, "provenance.json", mutate)
    with pytest.raises(ValueError, match="schema"):
        _build(fixture)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": "wrong.scene.schema.v1"},
        {"boundary": "true"},
        {"units": {"score": "px"}},
        {"coordinate_space": "source_image_px"},
        {"clock_domain": "wall_clock"},
    ],
    ids=["schema", "boolean", "units", "coordinates", "clock"],
)
def test_builder_rejects_selected_observation_contract_mismatch(
    frame_experiment, change
):
    fixture = frame_experiment
    chunk = next((fixture.owner_query._run_dir("B") / "chunks").glob("*.jsonl"))
    rows = [json.loads(line) for line in chunk.read_text(encoding="utf-8").splitlines()]
    assert rows[9]["sequence_number"] == 9
    rows[9]["payload"].update(change)
    chunk.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    with pytest.raises(
        (ValueError, TypeError),
        match="schema|presentation|payload|contract|field|boolean",
    ):
        _build(fixture)


def test_owner_allows_repeated_source_at_different_clip_and_index(tmp_path):
    def reuse_source(entries):
        items = list(entries)
        duplicate = items[9].source_frame_ref
        items[8] = replace(
            items[8], source_frame_ref=duplicate,
            timeline_placement=replace(
                items[8].timeline_placement, source_frame_ref=duplicate,
                clip_id="reused-source-clip",
            ),
        )
        return tuple(items)
    fixture = _frame_experiment_fixture(
        tmp_path, entries_transform=reuse_source
    )
    assert fixture.sample.status is SequencePresentationStatus.READY
    assert fixture.manifest.selected_input.anchor_frame == 9
    assert fixture.frozen.entries[8].source_frame_ref == (
        fixture.frozen.entries[9].source_frame_ref
    )
    assert fixture.frozen.entries[8].timeline_placement.timeline_frame_index == 8
    assert fixture.frozen.entries[8].timeline_placement.clip_id != (
        fixture.frozen.entries[9].timeline_placement.clip_id
    )
    assert _build(fixture) == fixture.manifest


def test_owner_rejects_duplicate_selected_timeline_placement(tmp_path):
    def duplicate_placement(entries):
        items = list(entries)
        items[8] = replace(
            items[8], timeline_placement=replace(
                items[8].timeline_placement, timeline_frame_index=9,
                clip_id="duplicate-selected-clip",
            ),
        )
        return tuple(items)
    fixture = _frame_experiment_fixture(
        tmp_path, entries_transform=duplicate_placement, build_manifest=False
    )
    detail = fixture.details["B"]
    run_ref = SequenceExperimentRunRef(
        run_id=detail.run_id, processor_id=detail.processor_id,
        input_snapshot_hash=detail.input_snapshot_hash,
        config_hash=detail.config_hash, recipe_hash=detail.recipe_hash,
        implementation_id=detail.implementation_id, runtime_id=detail.runtime_id,
        authored_recipe_digest=detail.authored_recipe_digest,
        compiled_plan_digest=detail.compiled_plan_digest,
    )
    with pytest.raises(ValueError, match="unique frozen input entry"):
        fixture.query.validate_context_experiment_run(
            fixture.context, run_ref, selected_frame=9,
            output_kind="scene_boundary",
        )
    with pytest.raises(ValueError):
        _build(fixture)
