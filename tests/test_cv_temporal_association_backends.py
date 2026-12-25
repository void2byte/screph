import pytest
import numpy as np

from screen_selector.cv.temporal import association as association_module

from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)
from screen_selector.cv.temporal.association import (
    DETECTION_OBSERVATION_OUTPUT_KIND,
    MOTION_REGION_BOTSORT_PROVIDER_ID,
    MOTION_REGION_BYTETRACK_PROVIDER_ID,
    MOTION_REGION_NORFAIR_PROVIDER_ID,
    MOTION_REGION_SEMANTIC_TYPE,
    Detection, DetectionFrame, DetectionSeriesTemporalProcessor,
    build_association_backend_registry,
    benchmark_association_backends,
)
from screen_selector.capture.application.temporal_reader import (
    CapturedFrameTemporalReader, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequencePresentationStatus,
    SequenceScope,
)
from screen_selector.cv.sequences.profile_projection import (
    GENERAL_TRACKING_PROFILE_ID,
    project_temporal_providers,
)
from screen_selector.cv.temporal import (
    TemporalProjectBinding,
    TemporalRunSpec,
)
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.cv.tracking import TrackingCandidateQueryService


requires_optional_association_backends = pytest.mark.skipif(
    any(
        association_module.util.find_spec(package_name) is None
        for package_name in ("norfair", "boxmot")
    ),
    reason="optional experimental Video CV association profile is not installed",
)


def _frame(sequence=0):
    return DetectionFrame(
        sequence,
        SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        (Detection((1, 2, 10, 10), 0.9, 0, "det_1"),),
        np.zeros((32, 32, 3), np.uint8),
    )


def test_missing_optional_association_backends_keep_default_registry_buildable(
    monkeypatch,
):
    monkeypatch.setattr(association_module.util, "find_spec", lambda _name: None)

    association_registry = build_association_backend_registry()
    backends = {
        item.backend_id: item for item in association_registry.descriptors()
    }
    assert all(not item.available for item in backends.values())
    assert {
        item.unavailable_code for item in backends.values()
    } == {"backend_missing_dependency"}
    assert all(item.repair_action for item in backends.values())

    provider_registry = build_default_temporal_provider_registry()
    providers = {
        item.provider_id: item for item in provider_registry.descriptors()
    }
    for provider_id in (
        MOTION_REGION_NORFAIR_PROVIDER_ID,
        MOTION_REGION_BYTETRACK_PROVIDER_ID,
        MOTION_REGION_BOTSORT_PROVIDER_ID,
    ):
        descriptor = providers[provider_id]
        assert descriptor.available is False
        assert descriptor.unavailable_code == "backend_missing_dependency"
        assert descriptor.repair_action.startswith("install_python_package:")


@requires_optional_association_backends
def test_norfair_and_boxmot_share_neutral_detection_series_contract():
    registry = build_association_backend_registry()
    descriptors = {item.backend_id: item for item in registry.descriptors()}
    assert descriptors["norfair.native"].available
    assert descriptors["boxmot.bytetrack"].available

    outputs = {}
    for backend_id in ("norfair.native", "boxmot.bytetrack", "boxmot.botsort"):
        session = registry.create(
            backend_id,
            {
                "distance_threshold": 100, "track_thresh": 0.1, "min_conf": 0.1,
                "track_high_thresh": 0.1, "new_track_thresh": 0.1,
            },
        )
        outputs[backend_id] = session.process(_frame())
        assert session.execution_provenance["method_id"] == "associate_detections"
        assert session.execution_provenance["implementation_version"]
        session.close("completed")

    assert outputs["norfair.native"][0].source_frame_ref == outputs["boxmot.bytetrack"][0].source_frame_ref
    assert outputs["norfair.native"][0].bbox == (1.0, 2.0, 10.0, 10.0)
    assert outputs["boxmot.bytetrack"][0].bbox == (1.0, 2.0, 10.0, 10.0)
    assert outputs["boxmot.botsort"][0].bbox == (1.0, 2.0, 10.0, 10.0)


@requires_optional_association_backends
def test_norfair_association_streams_track_observation_to_run_store(tmp_path):
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    snapshot = TemporalInputSnapshot("detections", (TemporalInputEntry(0, ref),))
    reader = CapturedFrameTemporalReader(
        lambda _ordinal, _color: np.zeros((32, 32, 3), np.uint8)
    )
    processor = DetectionSeriesTemporalProcessor(
        build_association_backend_registry(), "norfair.native",
        {ref: (Detection((1, 2, 10, 10), 0.9),)},
    )
    store = TemporalRunStoreService(tmp_path / "runs")

    outcome = TemporalRunService(store).execute(
        run_spec=TemporalRunSpec("mot_run", processor.processor_id, snapshot, {"distance_threshold": 100}),
        reader=reader, read_spec=TemporalReadSpec(snapshot, reader.implementation_id),
        processor=processor,
    )

    queried = store.query_service().query_frame("mot_run", ref)
    provenance = store.query_service().get_run_provenance("mot_run")
    inventory = store.query_service().query_track_inventory("mot_run")
    assert outcome.status.value == "completed"
    assert queried[0].output_kind == "track_observation"
    assert queried[0].payload["backend_id"] == "norfair.native"
    assert provenance["implementation_id"] == "norfair.native"
    assert inventory[0].track_id == queried[0].payload["track_id"]
    assert inventory[0].observation_count == 1


@requires_optional_association_backends
def test_ab_harness_keeps_same_inputs_and_does_not_select_winner():
    registry = build_association_backend_registry()
    report = benchmark_association_backends(
        registry,
        ("norfair.native", "boxmot.bytetrack"),
        (_frame(),),
        params_by_backend={
            "norfair.native": {"distance_threshold": 100},
            "boxmot.bytetrack": {"track_thresh": 0.1, "min_conf": 0.1},
        },
    )

    assert [item.backend_id for item in report] == ["norfair.native", "boxmot.bytetrack"]
    assert all(item.frame_count == 1 and item.observation_count == 1 for item in report)
    assert not hasattr(report, "selected_backend")


@requires_optional_association_backends
def test_product_motion_association_providers_are_explicit_and_profile_owned():
    registry = build_default_temporal_provider_registry()
    descriptors = {
        item.provider_id: item for item in registry.descriptors()
    }
    expected = {
        MOTION_REGION_NORFAIR_PROVIDER_ID: "norfair.native",
        MOTION_REGION_BYTETRACK_PROVIDER_ID: "boxmot.bytetrack",
        MOTION_REGION_BOTSORT_PROVIDER_ID: "boxmot.botsort",
    }

    for provider_id, backend_id in expected.items():
        descriptor = descriptors[provider_id]
        assert descriptor.available
        assert descriptor.method_id == "associate_detections"
        assert descriptor.output_kinds == (
            DETECTION_OBSERVATION_OUTPUT_KIND,
            "track_observation",
        )
        assert tuple(
            item.output_kind for item in descriptor.output_schemas
        ) == descriptor.output_kinds
        processor = registry.create(provider_id)
        assert processor.processor_id == provider_id
        assert processor.backend_id == backend_id

    cards = {
        item.provider_id: item
        for item in project_temporal_providers(registry.descriptors())
    }
    assert GENERAL_TRACKING_PROFILE_ID in cards[
        MOTION_REGION_NORFAIR_PROVIDER_ID
    ].profile_ids
    with pytest.raises(ValueError, match="Unsupported"):
        registry.create(
            MOTION_REGION_NORFAIR_PROVIDER_ID
        ).normalize_params(
            {"association_backend": "boxmot.bytetrack"}
        )
    with pytest.raises(TypeError, match="history must be an integer"):
        registry.create(
            MOTION_REGION_NORFAIR_PROVIDER_ID
        ).normalize_params({"history": 1.5})


@requires_optional_association_backends
def test_motion_detector_association_reaches_workspace_candidate_set(
    tmp_path,
):
    refs = tuple(
        SourceFrameRef(
            "motion-asset",
            "motion-revision",
            source_frame_ordinal=index,
        )
        for index in range(4)
    )
    entries = tuple(
        TemporalInputEntry(
            index,
            ref,
            TimelinePlacement(
                "timeline-a",
                4,
                "clip-a",
                index,
                ref,
            ),
        )
        for index, ref in enumerate(refs)
    )
    snapshot = TemporalInputSnapshot(
        "motion-snapshot",
        entries,
        "timeline-a",
        4,
    )

    def resolve_frame(ordinal, _color_space):
        image = np.zeros((120, 160, 3), np.uint8)
        if ordinal > 0:
            image[
                20:45,
                20 + ordinal * 3:45 + ordinal * 3,
            ] = 255
            image[
                70:100,
                100 - ordinal * 3:130 - ordinal * 3,
            ] = 255
        return image

    registry = build_default_temporal_provider_registry()
    processor = registry.create(MOTION_REGION_NORFAIR_PROVIDER_ID)
    reader = CapturedFrameTemporalReader(resolve_frame)
    store = TemporalRunStoreService(tmp_path / "runs")
    outcome = TemporalRunService(store).execute(
        run_spec=TemporalRunSpec(
            "motion-association-run",
            processor.processor_id,
            snapshot,
            {
                "history": 10,
                "reference_frames": 1,
                "minimum_area": 4,
                "morphology_kernel": 1,
                "var_threshold": 8,
                "distance_threshold": 40,
            },
            project_binding=TemporalProjectBinding("project-a", 2),
            capability_plan={"ready": True},
        ),
        reader=reader,
        read_spec=TemporalReadSpec(
            snapshot,
            reader.implementation_id,
        ),
        processor=processor,
    )

    raw_query = store.query_service()
    assert outcome.status.value == "completed"
    detected = tuple(
        item
        for ref in refs
        for item in raw_query.query_frame(
            "motion-association-run",
            ref,
        )
        if (
            item.output_kind == DETECTION_OBSERVATION_OUTPUT_KIND
            and not item.empty
        )
    )
    tracked = tuple(
        item
        for ref in refs
        for item in raw_query.query_frame(
            "motion-association-run",
            ref,
        )
        if item.output_kind == "track_observation" and not item.empty
    )
    assert detected
    assert tracked
    assert {item.source_frame_ref for item in tracked}.issubset(
        {item.source_frame_ref for item in detected}
    )
    assert all(
        item.payload["schema_version"]
        == "screph.temporal.detection_observation.bbox.v1"
        and item.payload["producer_id"]
        == "screph.opencv.motion_mog2.v1"
        and item.payload["semantic_type_ref"]
        == MOTION_REGION_SEMANTIC_TYPE
        for item in detected
    )
    assert all(
        item.payload["backend_id"] == "norfair.native"
        and item.payload["detection_producer_id"]
        == "screph.opencv.motion_mog2.v1"
        for item in tracked
    )

    query = SequenceResultQueryAdapter(raw_query)
    context = SequenceContext(
        project_ref="project-a",
        project_revision=2,
        timeline_id="timeline-a",
        timeline_revision=4,
        source_frame_count=4,
        scope=SequenceScope(0, 3, 2),
        context_revision=1,
        source_snapshot_ref=snapshot.snapshot_id,
    )
    model = SequenceWorkspaceViewModel(
        registry.descriptors,
        query,
        tracking_candidate_adapter=TrackingCandidateQueryService(query),
    )
    model.refresh(context)
    workspace = model.select_profile(GENERAL_TRACKING_PROFILE_ID)

    assert workspace.selected_run_id == "motion-association-run"
    assert workspace.tracking_candidates is not None
    assert (
        workspace.tracking_candidates.status
        is SequencePresentationStatus.READY
    )
    assert workspace.tracking_candidates.rows
    assert len(workspace.tracking_candidates.rows) >= 2
    assert all(
        row.entity_type == MOTION_REGION_SEMANTIC_TYPE
        and row.semantic_type_available
        for row in workspace.tracking_candidates.rows
    )
    assert workspace.presentation is not None
    assert workspace.presentation.output_presentation is not None
    assert (
        workspace.presentation.output_presentation.output_kind
        == DETECTION_OBSERVATION_OUTPUT_KIND
    )
