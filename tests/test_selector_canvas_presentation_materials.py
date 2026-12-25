import numpy as np
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.presentations.resolver import (CanvasPresentationResolver)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial, CanvasPresentationDisplayMode,
    CanvasPresentationFrame, CanvasPresentationKind,
    CanvasPresentationSampleability, CanvasPresentationSpec, CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)


class _Canonical(QObject):
    def __init__(self):
        super().__init__()
        image = QImage(9, 7, QImage.Format.Format_RGBA8888)
        image.fill(QColor(80, 100, 120))
        self.image_source = CanvasImageSource.from_qimage(image)
        self.source_revision = 4
        self.context_revision = 5


def _spec(kind, artifact_ref):
    return CanvasPresentationSpec(
        presentation_id=f"{kind}-{artifact_ref}", kind=kind, label=kind,
        source_revision=4, context_revision=5, artifact_ref=artifact_ref,
    )


def test_roi_sized_artifact_fails_closed_and_mask_is_not_image_input():
    resolver = CanvasPresentationResolver(_Canonical())
    materials = {
        "roi": CanvasArtifactMaterial(QImage(3, 3, QImage.Format.Format_RGBA8888), "image", "rgba8", (3, 3), "roi", source_revision=4, context_revision=5),
        "mask": CanvasArtifactMaterial(np.ones((7, 9), dtype=np.uint8), "mask", "u8", (9, 7), "canvas_image", source_revision=4, context_revision=5),
    }
    resolver.register_artifact_adapter("default", lambda spec: materials[spec.artifact_ref])
    roi = resolver.resolve(_spec("raster_artifact", "roi"))
    wrong = resolver.resolve(_spec("raster_artifact", "mask"))
    overlay = resolver.resolve(_spec("mask_overlay", "mask"))
    assert roi.status is CanvasPresentationStatus.INVALID
    assert roi.issues[0].code == "artifact_geometry_unmapped"
    assert wrong.status is CanvasPresentationStatus.INVALID
    assert wrong.issues[0].code == "artifact_not_image"
    assert overlay.status is CanvasPresentationStatus.READY
    assert overlay.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE


def test_pair_compositor_exposes_diff_as_display_only():
    canonical = _Canonical()
    resolver = CanvasPresentationResolver(canonical)
    source = CanvasPresentationSpec(presentation_id="a", kind="source", label="A", source_revision=4, context_revision=5)
    transformed = CanvasPresentationSpec(
        presentation_id="b", kind="display_transform", label="B", source_revision=4, context_revision=5,
        display_options={"channel": "gray", "low": 20, "high": 200},
    )
    frames = {"a": resolver.resolve(source), "b": resolver.resolve(transformed)}
    pair = CanvasPresentationSpec(
        presentation_id="diff", kind="pair_composite", label="Diff", source_revision=4, context_revision=5,
        display_options={"presentation_ids": ["a", "b"], "mode": "absolute_diff"},
    )
    frame = resolver.resolve(pair, frame_lookup=frames.get)
    assert frame.status is CanvasPresentationStatus.READY
    assert frame.material_payload is None
    assert frame.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE
    assert frame.provenance["diff_policy"] == "rgb_per_channel"


def test_display_transform_uses_exact_processed_upstream_not_canonical_source():
    canonical = _Canonical()
    resolver = CanvasPresentationResolver(canonical)
    processed_image = QImage(9, 7, QImage.Format.Format_RGBA8888)
    processed_image.fill(QColor(220, 40, 20, 255))
    processed = CanvasPresentationFrame(
        presentation_id="processed",
        kind=CanvasPresentationKind.PROCESSED_RASTER,
        source_revision=4,
        context_revision=5,
        content_revision=1,
        material_payload=processed_image,
        material_kind="image",
        pixel_format="rgba8",
        geometry=(9, 7),
        material_revision=8,
        display_payload=processed_image,
        material_display_payload=processed_image,
        sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
        canvas_interaction_eligible=True,
        applied_pipeline_revision=3,
    )
    spec = CanvasPresentationSpec(
        presentation_id="processed-levels",
        kind="display_transform",
        label="Processed levels",
        source_revision=4,
        context_revision=5,
        display_options={"channel": "red", "low": 0, "high": 255},
        upstream_presentation_ids=("processed",),
    )

    frame = resolver.resolve(spec, frame_lookup=lambda _key: processed)

    assert frame.status is CanvasPresentationStatus.READY
    assert frame.material_payload is processed_image
    assert frame.material_revision == 8
    assert frame.applied_pipeline_revision == 3
    assert frame.provenance["display_transform_input_presentation_id"] == "processed"
    assert frame.display_payload.pixelColor(0, 0).red() == 220


def test_explicitly_mapped_artifact_is_canvas_read_only():
    resolver = CanvasPresentationResolver(_Canonical())
    image = np.zeros((7, 9, 3), dtype=np.uint8)
    material = CanvasArtifactMaterial(
        image,
        "image",
        "rgb8",
        (9, 7),
        "registered_px",
        source_revision=4,
        context_revision=5,
    )
    resolver.register_artifact_adapter("default", lambda _spec: material)
    spec = CanvasPresentationSpec(
        presentation_id="mapped",
        kind="raster_artifact",
        label="Mapped",
        source_revision=4,
        context_revision=5,
        artifact_ref="mapped",
        source_space="registered_px",
        presentation_space="canvas_image",
        mapping_ref="frame_transform_2d:known",
    )
    frame = resolver.resolve(spec)
    assert frame.status is CanvasPresentationStatus.READY
    assert frame.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE
    assert frame.canvas_interaction_eligible is False


def test_bgr_artifact_display_respects_declared_pixel_format():
    resolver = CanvasPresentationResolver(_Canonical())
    image = np.zeros((7, 9, 3), dtype=np.uint8)
    image[0, 0] = (10, 20, 240)
    material = CanvasArtifactMaterial(
        image,
        "image",
        "bgr8",
        (9, 7),
        "canvas_image",
        source_revision=4,
        context_revision=5,
    )
    resolver.register_artifact_adapter("default", lambda _spec: material)

    frame = resolver.resolve(_spec("raster_artifact", "bgr"))

    color = frame.display_payload.pixelColor(0, 0)
    assert (color.red(), color.green(), color.blue()) == (240, 20, 10)


def test_mask_presentation_visualizations_do_not_mix_in_source(qtbot):
    canonical = _Canonical()
    resolver = CanvasPresentationResolver(canonical)
    mask = np.zeros((7, 9), dtype=np.uint8)
    mask[3, 8] = 255
    material = CanvasArtifactMaterial(
        mask,
        "mask",
        "u8",
        (9, 7),
        "canvas_image",
        source_revision=4,
        context_revision=5,
    )
    resolver.register_artifact_adapter("default", lambda _spec: material)
    frame = resolver.resolve(_spec("mask_overlay", "mask"))
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.apply_source_projection(
        canonical.image_source,
        canonical.image_source.context,
        source_revision=4,
        context_revision=5,
    )

    assert view.apply_presentation_frame(frame)
    result = view.display_pixmap.toImage()
    assert result.pixelColor(0, 0).getRgb()[:3] == (0, 0, 0)
    assert result.pixelColor(8, 3).getRgb()[:3] == (255, 255, 255)

    view.set_presentation_display_mode(CanvasPresentationDisplayMode.INVERTED)
    inverted = view.display_pixmap.toImage()
    assert inverted.pixelColor(0, 0).getRgb()[:3] == (255, 255, 255)
    assert inverted.pixelColor(8, 3).getRgb()[:3] == (0, 0, 0)

    view.set_presentation_display_mode(CanvasPresentationDisplayMode.FALSE_COLOR)
    false_color = view.display_pixmap.toImage()
    assert false_color.pixelColor(0, 0).getRgb()[:3] != (80, 100, 120)
    assert false_color.pixelColor(8, 3).getRgb()[:3] != (80, 100, 120)
    assert false_color.pixelColor(0, 0) != false_color.pixelColor(8, 3)
