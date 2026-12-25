from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage, QPixmap
import pytest

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationDisplayMode,
)
from screen_selector.selector.ui.canvas.rendering.presentation_surface import (CanvasPresentationSurface)
from screen_selector.selector.ui.canvas.rendering.raster_surface import (CanvasRasterSurface)


def _image(color: str, *, width: int = 4, height: int = 3) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    return image


def _frame(
    presentation_id: str,
    display: QImage,
    *,
    source_revision: int = 4,
    context_revision: int = 5,
    geometry: tuple[int, int] = (4, 3),
    status: str = "ready",
    kind: str = "processed_raster",
):
    return SimpleNamespace(
        presentation_id=presentation_id,
        source_revision=source_revision,
        context_revision=context_revision,
        geometry=geometry,
        status=SimpleNamespace(value=status),
        kind=SimpleNamespace(value=kind),
        material_payload={"id": presentation_id},
        display_payload=display,
        material_display_payload=display,
    )


def _surface(qapp):
    raster = CanvasRasterSurface()
    raster.set_base_pixmap(QPixmap.fromImage(_image("black")))
    changed = []
    return raster, CanvasPresentationSurface(
        raster,
        display_changed=lambda: changed.append(True),
    ), changed


def test_surface_mounts_matching_frame_and_composes_display_mode(qapp) -> None:
    raster, surface, changed = _surface(qapp)
    frame = _frame("processed", _image("white"))

    assert surface.mount(
        frame,
        source_revision=4,
        context_revision=5,
        pane_id="view_b",
    )
    assert surface.snapshot().presentation_id == "processed"
    assert raster.display_image.pixelColor(0, 0) == QColor("white")

    assert surface.set_display_mode(
        CanvasPresentationDisplayMode.INVERTED,
        pane_id="view_b",
    )
    assert raster.display_image.pixelColor(0, 0) == QColor("black")
    assert len(changed) == 2


@pytest.mark.parametrize(
    ("changes", "geometry"),
    (({"source_revision": 3}, (4, 3)), ({"context_revision": 3}, (4, 3)), ({}, (2, 2))),
)
def test_rejected_frame_does_not_replace_mounted_state(qapp, changes, geometry) -> None:
    raster, surface, _changed = _surface(qapp)
    accepted = _frame("accepted", _image("red"))
    assert surface.mount(
        accepted,
        source_revision=4,
        context_revision=5,
        pane_id="primary",
    )
    rejected = _frame("rejected", _image("blue"), geometry=geometry, **changes)

    assert not surface.mount(
        rejected,
        source_revision=4,
        context_revision=5,
        pane_id="primary",
    )
    assert surface.frame is accepted
    assert surface.presentation_id == "accepted"
    assert raster.display_image.pixelColor(0, 0) == QColor("red")


def test_matching_unready_frame_clears_display_but_retains_diagnostics(qapp) -> None:
    raster, surface, _changed = _surface(qapp)
    stale = _frame("stale", _image("red"), status="stale")

    assert not surface.mount(
        stale,
        source_revision=4,
        context_revision=5,
        pane_id="primary",
    )
    assert surface.frame is stale
    assert surface.presentation_id == "stale"
    assert surface.material_payload is None
    assert raster.display_image is None


def test_source_presentation_never_replaces_canonical_display(qapp) -> None:
    raster, surface, _changed = _surface(qapp)
    source = _frame("source", _image("white"), kind="source")

    assert surface.mount(
        source,
        source_revision=4,
        context_revision=5,
        pane_id="primary",
    )
    assert raster.display_transform_active is False
    assert raster.visible_display_image().pixelColor(0, 0) == QColor("black")


def test_reset_unmounts_identity_and_display(qapp) -> None:
    raster, surface, _changed = _surface(qapp)
    assert surface.mount(
        _frame("processed", _image("white")),
        source_revision=4,
        context_revision=5,
        pane_id="primary",
    )

    surface.reset()

    assert surface.frame is None
    assert surface.presentation_id == "source"
    assert surface.material_payload is None
    assert surface.display_payload is None
    assert raster.display_transform_active is False
