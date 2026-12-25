from __future__ import annotations

import json
from types import SimpleNamespace

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.canvas import (
    SequenceCanvasPresentationAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceObservationProjection,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceScope,
    SequenceWorkspaceSnapshot,
)


class _Hub:
    source_revision = 7
    context_revision = 11

    def __init__(self, *, accept=True):
        self.accept = accept
        self.published = []
        self.cleared = []
        self.current_source_context = SimpleNamespace(
            raw_size_px={"w": 100, "h": 80}
        )
        self.current_source = SimpleNamespace(
            source_ref="asset-a@revision-a",
            frame_ref="asset-a@revision-a:5",
        )

    def publish_named_overlay(self, name, payload, **scope):
        self.published.append((name, payload, scope))
        return self.accept

    def clear_named_overlay(self, name, **scope):
        self.cleared.append((name, scope))
        return True


def _snapshot(payload, *, status=SequencePresentationStatus.READY):
    context = SequenceContext(
        project_ref="project-a",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=3,
        source_frame_count=20,
        scope=SequenceScope(0, 19, 5),
        context_revision=1,
    )
    observation = SequenceObservationProjection(
        observation_ref="run:5:5:0",
        source_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=5,
        ),
        sequence_number=5,
        output_kind="track_observation",
        empty=False,
        payload_preview=json.dumps(payload),
        entity_ref="track-1",
        state="tracked",
        confidence=0.875,
        spatial_geometry=payload,
    )
    presentation = SequenceResultPresentation(
        context_digest=context.digest,
        run_id="run",
        status=status,
        viewport_start=0,
        viewport_end=10,
        anchor_frame=5,
        active_samples=(
            SimpleNamespace(
                timeline_frame_index=5,
                sequence_number=5,
                observations=(observation,),
            ),
        ),
    )
    return SequenceWorkspaceSnapshot(
        context=context,
        profiles=(),
        methods=(),
        runs=(),
        selected_profile_id="sequences.general",
        selected_run_id="run",
        presentation=presentation,
    )


def test_sequence_canvas_adapter_publishes_explicit_bbox_and_vector():
    hub = _Hub()
    adapter = SequenceCanvasPresentationAdapter(hub)

    result = adapter.apply_snapshot(
        _snapshot(
            {
                "bbox": [10, 20, 30, 40],
                "coordinate_space": "canvas_image",
                "x": 10,
                "y": 20,
                "dx": 3,
                "dy": -2,
            }
        )
    )

    assert result.status == "published"
    assert result.published is True
    assert result.region_count == 1
    name, payload, scope = hub.published[-1]
    assert name == "temporal_cv"
    assert payload["regions"][0]["track_id"] == "track-1"
    assert payload["regions"][0]["confidence"] == 0.875
    assert payload["vectors"] == [{"x": 10.0, "y": 20.0, "dx": 3.0, "dy": -2.0}]
    assert scope == {
        "scope": "canonical",
        "source_revision": 7,
        "context_revision": 11,
    }


def test_sequence_canvas_adapter_publishes_bounded_polygon_outline():
    hub = _Hub()
    result = SequenceCanvasPresentationAdapter(hub).apply_snapshot(
        _snapshot(
            {
                "kind": "overlay",
                "coordinate_space": "canvas_image",
                "regions": [
                    {
                        "outline": [[10, 20], [40, 20], [35, 50], [12, 45]],
                        "track_id": "track-poly",
                    }
                ],
            }
        )
    )

    assert result.status == "published"
    assert result.region_count == 1
    region = hub.published[-1][1]["regions"][0]
    assert region["track_id"] == "track-poly"
    assert region["outline"] == [
        [10.0, 20.0],
        [40.0, 20.0],
        [35.0, 50.0],
        [12.0, 45.0],
    ]
    assert region["x"] == 10.0
    assert region["y"] == 20.0
    assert region["width"] == 30.0
    assert region["height"] == 30.0


def test_sequence_canvas_adapter_rejects_malformed_polygon_outline():
    hub = _Hub()
    result = SequenceCanvasPresentationAdapter(hub).apply_snapshot(
        _snapshot(
            {
                "kind": "overlay",
                "coordinate_space": "canvas_image",
                "regions": [
                    {
                        "bbox": [10, 20, 30, 30],
                        "outline": [[10, 20], ["bad", 20], [35, 50]],
                    }
                ],
            }
        )
    )

    assert result.status == "no_geometry"
    assert hub.published[-1][1]["regions"] == []


def test_sequence_canvas_adapter_clears_when_geometry_is_not_available():
    hub = _Hub()
    adapter = SequenceCanvasPresentationAdapter(hub)

    result = adapter.apply_snapshot(_snapshot({"confidence": 0.4}))

    assert result.status == "no_geometry"
    assert result.published is True
    assert result.region_count == 0
    assert hub.published[-1][1]["regions"] == []

    cleared = adapter.apply_snapshot(
        _snapshot({"confidence": 0.4}, status=SequencePresentationStatus.EMPTY)
    )
    assert cleared.status == "cleared"
    assert hub.cleared[-1][0] == "temporal_cv"

    stale = adapter.apply_snapshot(
        _snapshot({"confidence": 0.4}, status=SequencePresentationStatus.STALE)
    )
    assert stale.status == "cleared"
    assert hub.cleared[-1][0] == "temporal_cv"


def test_sequence_canvas_adapter_fails_closed_on_stale_canvas_revision():
    hub = _Hub(accept=False)
    adapter = SequenceCanvasPresentationAdapter(hub)

    result = adapter.apply_snapshot(
        _snapshot(
            {
                "bbox": {"x": 1, "y": 2, "w": 3, "h": 4},
                "coordinate_space": "canvas_image",
            }
        )
    )

    assert result.status == "cleared"
    assert result.published is False
    assert "stale" in result.reason


def test_source_image_geometry_requires_exact_canvas_dimensions():
    geometry = {
        "kind": "bbox_xywh",
        "coordinate_space": "source_image_px",
        "bbox": [1, 2, 3, 4],
        "contract": {
            "image_size_px": {"width": 100, "height": 80},
        },
    }
    matching_hub = _Hub()
    matching = SequenceCanvasPresentationAdapter(
        matching_hub
    ).apply_snapshot(_snapshot(geometry))
    assert matching.status == "published"
    assert matching.region_count == 1

    mismatched_hub = _Hub()
    mismatched_hub.current_source_context = SimpleNamespace(
        raw_size_px={"w": 99, "h": 80}
    )
    mismatched = SequenceCanvasPresentationAdapter(
        mismatched_hub
    ).apply_snapshot(_snapshot(geometry))
    assert mismatched.status == "no_geometry"
    assert mismatched.region_count == 0

    wrong_frame_hub = _Hub()
    wrong_frame_hub.current_source = SimpleNamespace(
        source_ref="asset-a@revision-a",
        frame_ref="asset-a@revision-a:6",
    )
    wrong_frame = SequenceCanvasPresentationAdapter(
        wrong_frame_hub
    ).apply_snapshot(_snapshot(geometry))
    assert wrong_frame.status == "no_geometry"
    assert wrong_frame.region_count == 0


def test_sequence_canvas_adapter_projects_bounded_overlay_collections():
    hub = _Hub()
    geometry = {
        "kind": "overlay",
        "coordinate_space": "canvas_image",
        "regions": [
            {
                "bbox": [4, 5, 20, 10],
                "track_id": "track-2",
                "state": "occluded",
                "confidence": 0.4,
            }
        ],
        "vectors": [{"x": 1, "y": 2, "dx": 3, "dy": 4}],
    }

    result = SequenceCanvasPresentationAdapter(hub).apply_snapshot(
        _snapshot(geometry)
    )

    assert result.status == "published"
    assert result.region_count == 1
    payload = hub.published[-1][1]
    assert payload["regions"][0]["track_id"] == "track-2"
    assert payload["regions"][0]["state"] == "occluded"
    assert payload["vectors"] == [
        {"x": 1.0, "y": 2.0, "dx": 3.0, "dy": 4.0}
    ]


def test_sequence_canvas_adapter_optionally_tracks_anchor_and_context_frames():
    class _DualViewPresenter:
        def __init__(self):
            self.shown = []
            self.restore_count = 0

        def show(self, **request):
            self.shown.append(request)

        def restore(self):
            self.restore_count += 1

    presenter = _DualViewPresenter()
    adapter = SequenceCanvasPresentationAdapter(
        _Hub(),
        dual_view_presenter=presenter,
    )
    snapshot = _snapshot({"confidence": 0.4})

    assert adapter.set_dual_view_enabled(True, snapshot) is True
    assert presenter.shown == [
        {
            "frames": (4, 5),
            "anchor_frame": 5,
            "timeline_id": "timeline-a",
            "timeline_revision": 3,
        }
    ]
    adapter.apply_snapshot(snapshot)
    assert len(presenter.shown) == 1

    assert adapter.set_dual_view_enabled(False, snapshot) is True
    assert presenter.restore_count == 1

    adapter.clear(reason="inactive tab", restore_layout=True)
    assert presenter.restore_count == 1
