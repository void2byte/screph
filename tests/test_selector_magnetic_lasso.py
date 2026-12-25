from statistics import median

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (MagneticLassoBudget, MagneticLassoCancellation, MagneticLassoOptions, MagneticLassoPathUnavailable, MagneticLassoSession, MagneticLassoUnavailableCode)
from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    CreationSpec,
)
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftContext,
    RegionDraftOwnerToken,
    RegionDraftSource,
)


def _high_contrast_rectangle() -> QImage:
    image = QImage(90, 80, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(QRectF(30, 8, 42, 64), QColor("white"))
    painter.end()
    return image


def test_magnetic_lasso_follows_a_high_contrast_edge_near_the_cursor():
    session = MagneticLassoSession.begin(
        _high_contrast_rectangle(),
        QPointF(29, 12),
        MagneticLassoOptions(width=10, contrast=20, frequency=0),
    )

    session.update_preview(
        QPointF(36, 60),
        allow_auto_anchor=False,
    )

    points = session.points()
    middle_x = [point.x() for point in points[5:-5]]
    assert len(points) > 40
    assert 28 <= median(middle_x) <= 31
    assert abs(points[-1].x() - 29) <= 2
    assert abs(points[-1].y() - 60) <= 2


def test_magnetic_lasso_commits_and_undoes_fastening_points():
    session = MagneticLassoSession.begin(
        _high_contrast_rectangle(),
        QPointF(29, 12),
        MagneticLassoOptions(width=10, contrast=20, frequency=0),
    )
    session.commit_at(QPointF(35, 42))
    session.commit_at(QPointF(35, 66))

    assert len(session.anchor_points) == 3
    assert len(session.segments) == 2
    assert session.undo_anchor()
    assert len(session.anchor_points) == 2
    assert len(session.segments) == 1

    previous_width = session.detection_radius
    assert session.adjust_width(3) == previous_width + 3


def test_magnetic_lasso_preview_payload_exposes_anchors_and_detection_width():
    context = RegionDraftContext.create(
        spec=CreationSpec(CreationIntent.FEATURE_REGION, "magnetic_path"),
        owner=RegionDraftOwnerToken(
            pane_id="primary",
            interaction_lease_id=1,
            mode_revision=1,
            source_revision=1,
            context_revision=1,
            material_revision=1,
            tool_options_revision=1,
            coordinate_space_token="material@1",
        ),
        source_revision_token="source@1",
    )
    draft = RegionDraft.path(
        context,
        points=[QPointF(2, 3), QPointF(4, 5)],
        source=RegionDraftSource.MAGNETIC_LASSO,
        anchor_points=[QPointF(2, 3)],
        cursor_point=QPointF(4, 5),
        detection_radius=18,
    )

    payload = draft.preview_payload()

    assert payload["source"] == "magnetic_lasso"
    assert payload["anchors"] == ((2.0, 3.0),)
    assert payload["cursor"] == (4.0, 5.0)
    assert payload["detection_radius"] == 18.0


def test_magnetic_lasso_options_are_clamped_to_supported_ranges():
    options = MagneticLassoOptions(width=999, contrast=0, frequency=-5)

    assert options == MagneticLassoOptions(width=256, contrast=1, frequency=0)


@pytest.mark.parametrize(
    ("background", "foreground"),
    [
        (QColor(255, 0, 0), QColor(0, 130, 0)),  # Almost equal luminance.
        (QColor(0, 0, 0, 0), QColor(0, 0, 0, 255)),
    ],
    ids=["color", "alpha"],
)
def test_magnetic_lasso_snaps_start_and_tracks_color_and_alpha_edges(
    background, foreground
):
    image = QImage(100, 160, QImage.Format.Format_RGBA8888)
    image.fill(background)
    painter = QPainter(image)
    painter.fillRect(40, 0, 60, 160, foreground)
    painter.end()
    session = MagneticLassoSession.begin(
        image, QPointF(45, 10), MagneticLassoOptions(width=10)
    )

    points = session.update_preview(QPointF(47, 145), allow_auto_anchor=False)

    assert session.last_unavailable is None
    assert len(points) >= 135
    assert all(39 <= point.x() <= 40 for point in points)
    assert session.anchor_points[0] == points[0]
    assert session.cursor_point == QPointF(47, 145)


def test_magnetic_lasso_does_not_amplify_low_contrast_noise_into_an_edge():
    image = QImage(60, 60, QImage.Format.Format_RGB32)
    image.fill(QColor(100, 100, 100))
    painter = QPainter(image)
    painter.fillRect(30, 0, 30, 60, QColor(101, 101, 101))
    painter.end()

    with pytest.raises(MagneticLassoPathUnavailable) as captured:
        MagneticLassoSession.begin(image, QPointF(29, 20))

    assert (
        captured.value.unavailable.code is MagneticLassoUnavailableCode.EDGE_NOT_FOUND
    )


def test_magnetic_lasso_fastens_evenly_after_a_large_cursor_step():
    session = MagneticLassoSession.begin(
        _high_contrast_rectangle(),
        QPointF(29, 12),
        MagneticLassoOptions(width=10, frequency=100),
    )

    points = session.update_preview(QPointF(35, 62))

    assert session.last_unavailable is None
    assert len(session.anchor_points) >= 6
    assert all(8 <= len(segment) <= 10 for segment in session.segments)
    assert 1 < len(session.preview_points) < 9
    assert len({(point.x(), point.y()) for point in points}) == len(points)


def test_magnetic_lasso_keeps_clicked_closure_until_undo():
    session = MagneticLassoSession.begin(
        _high_contrast_rectangle(),
        QPointF(29, 20),
        MagneticLassoOptions(width=10, frequency=0),
    )
    for point in [
        (29, 60),
        (40, 71),
        (65, 71),
        (71, 60),
        (71, 20),
        (65, 8),
        (40, 8),
        (29, 20),
    ]:
        assert session.commit_at(QPointF(*point), close_radius=2)
    closed_points = tuple(session.points())

    assert session.close_requested
    assert closed_points[0] == closed_points[-1]
    assert session.update_preview(QPointF(1, 79)) == closed_points
    assert session.close_requested
    assert session.undo_anchor(close_radius=2)
    session.update_preview(QPointF(50, 8), close_radius=2, allow_auto_anchor=False)
    assert not session.close_requested
    assert tuple(session.points()) != closed_points


@pytest.mark.parametrize(
    ("budget", "cancellation", "expected"),
    [
        (
            MagneticLassoBudget(max_memory_bytes=90 * 80 - 1),
            None,
            MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED,
        ),
        (
            MagneticLassoBudget(),
            MagneticLassoCancellation(cancelled=True),
            MagneticLassoUnavailableCode.CANCELLED,
        ),
    ],
)
def test_magnetic_lasso_rejects_unavailable_edge_extraction(
    budget, cancellation, expected
):
    with pytest.raises(MagneticLassoPathUnavailable) as captured:
        MagneticLassoSession.begin(
            _high_contrast_rectangle(),
            QPointF(29, 12),
            budget=budget,
            cancellation=cancellation,
        )

    assert captured.value.unavailable.code is expected
