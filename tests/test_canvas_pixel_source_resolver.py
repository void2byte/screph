from types import SimpleNamespace

import numpy as np
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource


def _image(red):
    image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    image.fill(QColor(red, 20, 30, 255))
    return image


def _fixture():
    canonical = CanvasImageSource.from_qimage(_image(10), source_ref="fixture")
    material = _image(80)
    display = _image(210)
    frame = CanvasPresentationFrame(
        presentation_id="processed",
        kind=CanvasPresentationKind.DISPLAY_TRANSFORM,
        source_revision=4,
        context_revision=2,
        content_revision=1,
        material_payload=material,
        material_kind="image",
        pixel_format="rgba8",
        geometry=(4, 3),
        material_space="canvas_image",
        material_revision=7,
        display_payload=display,
        material_display_payload=display,
        sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
        canvas_interaction_eligible=True,
    )
    view = SimpleNamespace(
        presentation_frame=frame,
        visible_display_image=lambda: display,
    )
    resolver = CanvasPixelSourceResolver(source_provider=lambda: canonical)
    return resolver, view


def test_resolver_keeps_raw_material_and_display_layers_distinct():
    resolver, view = _fixture()

    raw = resolver.resolve(CanvasPixelLayer.RAW, canvas_view=view)
    material = resolver.resolve(CanvasPixelLayer.MATERIAL, canvas_view=view)
    display = resolver.resolve(CanvasPixelLayer.DISPLAY, canvas_view=view)

    assert raw.source.image.pixelColor(0, 0).red() == 10
    assert material.source.image.pixelColor(0, 0).red() == 80
    assert display.source.image.pixelColor(0, 0).red() == 210
    assert material.sampled_layer == "material:processed"
    assert display.sampled_layer == "display:processed"


def test_material_resolution_exposes_a_revision_bound_input_token():
    resolver, view = _fixture()

    token = resolver.resolve(
        CanvasPixelLayer.MATERIAL,
        canvas_view=view,
    ).input_token

    assert token.layer is CanvasPixelLayer.MATERIAL
    assert token.presentation_id == "processed"
    assert token.source_ref == "fixture"
    assert token.source_revision == 4
    assert token.context_revision == 2
    assert token.material_revision == 7


def test_material_resolution_never_falls_back_to_pair_display():
    resolver, view = _fixture()
    view.presentation_frame = CanvasPresentationFrame(
        presentation_id="pair",
        kind=CanvasPresentationKind.PAIR_COMPOSITE,
        source_revision=4,
        context_revision=2,
        content_revision=1,
        material_kind="pair_composite",
        geometry=(4, 3),
        display_payload=_image(180),
        canvas_interaction_eligible=True,
    )

    result = resolver.resolve(CanvasPixelLayer.MATERIAL, canvas_view=view)

    assert result.available is False
    assert result.error_code == "presentation_material_unavailable"


def test_material_resolution_converts_exact_identity_mapped_mask():
    resolver, view = _fixture()
    mask = np.zeros((3, 4), dtype=np.uint8)
    mask[1, 2] = 255
    view.presentation_frame = CanvasPresentationFrame(
        presentation_id="mask",
        kind=CanvasPresentationKind.MASK_OVERLAY,
        source_revision=4,
        context_revision=2,
        content_revision=1,
        material_payload=mask,
        material_kind="mask",
        pixel_format="u8",
        geometry=(4, 3),
        material_space="canvas_image",
        material_revision=5,
        display_payload=_image(100),
        canvas_interaction_eligible=True,
    )

    result = resolver.resolve(CanvasPixelLayer.MATERIAL, canvas_view=view)

    assert result.available is True
    assert result.material_kind == "mask"
    assert result.source.image.pixelColor(2, 1).red() == 255


def test_stale_material_fails_closed():
    resolver, view = _fixture()
    view.presentation_frame = CanvasPresentationFrame(
        presentation_id="stale",
        kind=CanvasPresentationKind.PROCESSED_RASTER,
        source_revision=4,
        context_revision=2,
        content_revision=1,
        status=CanvasPresentationStatus.STALE,
    )

    result = resolver.resolve(CanvasPixelLayer.MATERIAL, canvas_view=view)

    assert result.available is False
    assert result.error_code == "presentation_not_ready"
