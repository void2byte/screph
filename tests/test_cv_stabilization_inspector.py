from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.inspection.contracts import InspectionRequest
from screen_selector.cv.inspection.stabilization import (
    StabilizationEvidenceInspector,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionContext, TemporalRunSpec
from screen_selector.cv.temporal.execution_recipe import build_temporal_execution_recipe
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
)
from screen_selector.selector.application.canvas.presentations.resolver import (CanvasPresentationResolver)
from screen_selector.selector.application.stabilization_evidence import (
    build_stabilization_evidence_session,
    open_stabilization_evidence_session,
    stabilization_trajectory_from_observations,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource


class _Canonical(QObject):
    def __init__(self, width, height):
        super().__init__()
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(QColor(20, 30, 40))
        self.image_source = CanvasImageSource.from_qimage(image, source_ref="video-canvas")
        self.source_revision = 11
        self.context_revision = 13


def _sequence():
    base = np.zeros((90, 130, 3), np.uint8)
    rng = np.random.default_rng(201)
    for index in range(70):
        x, y = (int(value) for value in rng.integers((8, 8), (122, 82)))
        cv2.circle(base, (x, y), 2, (255, 255, 255), -1)
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(2)
    )
    moved = cv2.warpAffine(
        base, np.asarray(((1, 0, 3), (0, 1, -2)), np.float64), (130, 90)
    )
    processor = UavSparseStabilizationProcessor()
    params = {"min_tracks": 6, "min_inliers": 5, "min_overlap_ratio": 0.6}
    processor.open(TemporalExecutionContext("run", params))
    observations = []
    for index, image in enumerate((base, moved)):
        result = processor.process(DecodedFramePacket(index, refs[index], None, image, "BGR"))
        observations.extend(result if isinstance(result, tuple) else (result,))
    snapshot = TemporalInputSnapshot(
        "snapshot",
        tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs)),
    )
    spec = TemporalRunSpec(
        "run", processor.processor_id, snapshot, params, gap_policy="reset"
    )
    recipe = build_temporal_execution_recipe(
        spec,
        input_snapshot_hash="input-hash",
        execution_provenance={"implementation_id": "test.stabilizer"},
    )
    return base, moved, observations, recipe


def test_t7_session_uses_persisted_transform_without_reestimating_motion(monkeypatch):
    _base, moved, observations, recipe = _sequence()
    selected = observations[-1]

    def forbidden(*_args, **_kwargs):
        raise AssertionError("evidence must not run sparse tracking or RANSAC")

    monkeypatch.setattr("vision.cv_algorithms.sparse_motion.sparse_tracks_lk", forbidden)
    session = build_stabilization_evidence_session(
        run_id="run",
        observation=selected,
        source_image=moved,
        execution_recipe=recipe,
        execution_recipe_hash=recipe["recipe_hash"],
        trajectory=stabilization_trajectory_from_observations(observations),
        canonical_source_ref="video-canvas",
        source_revision=11,
        context_revision=13,
    )
    assert len(session.specs) == 4
    assert {spec.provenance["stabilization_role"] for spec in session.specs} == {
        "original", "stabilized", "tracks_and_valid_rect", "wipe"
    }
    original_spec = next(
        spec for spec in session.specs
        if spec.provenance["stabilization_role"] == "original"
    )
    stabilized_spec = next(
        spec for spec in session.specs
        if spec.provenance["stabilization_role"] == "stabilized"
    )
    original_cursor = dict(original_spec.provenance["linked_cursor_mapping"])
    stabilized_cursor = dict(stabilized_spec.provenance["linked_cursor_mapping"])
    assert original_cursor["group_ref"] == stabilized_cursor["group_ref"]
    assert original_cursor["canonical_to_presentation_matrix"][0][2] == 0.0
    assert stabilized_cursor["canonical_to_presentation_matrix"] == tuple(
        tuple(row) for row in selected.payload["correction_transform"]["matrix"]
    )
    assert original_cursor["valid_rect"] == selected.payload["valid_rect"]
    inspector = StabilizationEvidenceInspector(
        lambda presentation_id: dict(
            next(spec for spec in session.specs if spec.presentation_id == presentation_id).provenance
        )
    )
    report = inspector(InspectionRequest(session.primary_presentation_ids[1], 11, 13))
    assert report.summary["status"] == "valid"
    assert set(report.summary["available_views"]) >= {
        "side_by_side", "wipe", "tracks", "trajectory", "valid_rect"
    }
    assert report.provenance["derivation"].endswith("no_motion_reestimation")

    resolver = CanvasPresentationResolver(_Canonical(130, 90))
    resolver.register_artifact_adapter(
        "default", lambda spec: session.materials.get(spec.artifact_ref)
    )
    frames = {}
    for spec in session.specs:
        frames[spec.presentation_id] = resolver.resolve(spec, frame_lookup=frames.get)
    assert all(frame.status is CanvasPresentationStatus.READY for frame in frames.values())
    assert all(
        frame.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE
        for frame in frames.values()
    )
    assert next(
        frame for spec_id, frame in frames.items()
        if next(spec for spec in session.specs if spec.presentation_id == spec_id).kind
        is CanvasPresentationKind.PAIR_COMPOSITE
    ).material_payload is None


def test_t7_launcher_uses_existing_central_comparison_and_registers_materials():
    _base, moved, observations, recipe = _sequence()
    session = build_stabilization_evidence_session(
        run_id="run",
        observation=observations[-1],
        source_image=moved,
        execution_recipe=recipe,
        execution_recipe_hash=recipe["recipe_hash"],
        source_revision=11,
        context_revision=13,
    )

    class _Controller:
        def __init__(self):
            self.specs = {}
            self.materials = {}

        def spec(self, identity):
            return self.specs.get(identity)

        def register(self, spec):
            self.specs[spec.presentation_id] = spec

        def update(self, spec):
            self.specs[spec.presentation_id] = spec

        def register_artifact_material(self, ref, material):
            self.materials[ref] = material

    controller = _Controller()
    opened = {}

    def open_comparison(specs, **options):
        opened["ids"] = tuple(item.presentation_id for item in specs)
        opened["options"] = options
        return opened["ids"]

    ids = open_stabilization_evidence_session(
        session,
        presentation_controller=controller,
        open_canvas_comparison=open_comparison,
    )
    assert ids == session.primary_presentation_ids
    assert opened["options"]["layout"] == "split_vertical"
    assert set(controller.materials) == set(session.materials)


def test_invalid_frame_has_typed_unavailable_pane_and_stale_report():
    base, _moved, observations, recipe = _sequence()
    processor = UavSparseStabilizationProcessor()
    processor.open(TemporalExecutionContext("invalid", {"min_tracks": 6, "min_inliers": 5}))
    ref0 = SourceFrameRef("asset", "revision", source_frame_ordinal=10)
    ref1 = SourceFrameRef("asset", "revision", source_frame_ordinal=11)
    processor.process(DecodedFramePacket(0, ref0, None, base, "BGR"))
    invalid = processor.process(DecodedFramePacket(1, ref1, None, np.zeros_like(base), "BGR"))
    session = build_stabilization_evidence_session(
        run_id="run",
        observation=invalid,
        source_image=np.zeros_like(base),
        execution_recipe=recipe,
        execution_recipe_hash=recipe["recipe_hash"],
        source_revision=11,
        context_revision=13,
    )
    unavailable = next(spec for spec in session.specs if spec.presentation_id.endswith("stabilized"))
    assert unavailable.status is CanvasPresentationStatus.INVALID
    assert unavailable.issues[0].code in {"insufficient_tracks", "motion_estimation_failed"}
    report = StabilizationEvidenceInspector(
        lambda _identity: {
            **dict(unavailable.provenance),
            "_source_revision": 99,
            "_context_revision": 13,
            "_presentation_status": "ready",
        }
    )(InspectionRequest(unavailable.presentation_id, 11, 13))
    assert report.summary["status"] == "stale"
    assert report.diagnostics[0]["code"] == "stabilization_evidence_revision_stale"

    malformed = StabilizationEvidenceInspector(
        lambda _identity: {
            **dict(unavailable.provenance),
            "_source_revision": [],
            "_context_revision": 13,
            "_presentation_status": "ready",
        }
    )(InspectionRequest(unavailable.presentation_id, 11, 13))
    assert malformed.summary["status"] == "stale"
    assert malformed.diagnostics[0]["code"] == "stabilization_evidence_revision_stale"
