"""PRES-01/02/07/08: owned evidence and consistent pane rejection status."""

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.presentations.capture import capture_pane
from screen_selector.selector.application.canvas.presentations.pane_projection import project_frame_to_pane
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame, CanvasPresentationKind, CanvasPresentationSpec,
    CanvasPresentationStatus,
)


def _material(kind):
    image = QImage(8, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30))
    spec = CanvasPresentationSpec("frame", kind, "Frame")
    frame = CanvasPresentationFrame(
        "frame", kind, 1, 2, 3, geometry=(8, 6),
        material_display_payload=image, material_revision=4,
        canvas_interaction_eligible=True,
    )
    return image, spec, frame


@pytest.mark.parametrize("kind", (CanvasPresentationKind.SOURCE, CanvasPresentationKind.DISPLAY_TRANSFORM))
def test_captured_pixels_are_owned_and_source_provenance_stays_distinct(kind):
    image, spec, frame = _material(kind)
    pane = SimpleNamespace(pane_id="view_b", canvas_view=SimpleNamespace())
    capture = capture_pane(pane, spec, frame)
    image.fill(QColor(99, 88, 77))
    assert capture.image.pixelColor(0, 0).getRgb()[:3] == (10, 20, 30)
    assert capture.pane_id == "view_b" and capture.material_revision == 4
    if kind is CanvasPresentationKind.SOURCE:
        assert capture.cv_metadata() == {}
    else:
        assert capture.cv_metadata()["source_kind"] == "canvas_presentation"


def test_missing_preview_does_not_substitute_result_or_canonical_pixels():
    _image, spec, frame = _material(CanvasPresentationKind.DISPLAY_TRANSFORM)
    pane = SimpleNamespace(
        pane_id="view_b", canvas_view=SimpleNamespace(), presentation_display_mode="blend"
    )
    assert capture_pane(pane, spec, frame) is None


def test_rejected_frame_badge_has_the_same_issue_and_never_replays_overlays():
    _image, _spec, frame = _material(CanvasPresentationKind.DISPLAY_TRANSFORM)
    status_updates, badges, availability, overlays = [], [], [], []
    view = SimpleNamespace(apply_presentation_frame=lambda _frame: False)
    pane = SimpleNamespace(
        pane_id="view_b", canvas_view=view,
        set_presentation_status=status_updates.append,
        set_status_badges=lambda labels, issues: badges.append((labels, issues)),
        set_presentation_display_available=availability.append,
    )
    hub = SimpleNamespace(
        clear_scoped_overlays_for_view=lambda _view: overlays.append("clear") or 1,
        replay_overlays_for_view=lambda _view: overlays.append("replay"),
    )
    status = project_frame_to_pane(pane, frame, projection_hub=hub)
    assert status is status_updates[-1]
    assert status.status is CanvasPresentationStatus.INVALID
    assert status.canvas_read_only and status.unmapped
    assert status.issues[0].code == "presentation_frame_rejected"
    assert badges[-1] == (status.badges, status.issues)
    assert availability == [False] and overlays == ["clear"]
