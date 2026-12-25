from __future__ import annotations

import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)
from screen_selector.selector.application.sequence_canvas_dual_view import (
    SequenceCanvasDualViewPresenter,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


class _SourceService:
    def __init__(self):
        self.calls = []

    def build_live_packet(self, frame, sequence, *, color_space):
        self.calls.append((frame, sequence, color_space))
        ref = SourceFrameRef("asset-a", "revision-a", source_frame_ordinal=frame)
        return DecodedFramePacket(
            sequence_number=sequence,
            source_frame_ref=ref,
            timeline_placement=TimelinePlacement(
                "timeline-a",
                3,
                "clip-a",
                frame,
                ref,
            ),
            image=np.full((4, 6, 3), frame, dtype=np.uint8),
            color_space="RGB",
        )


class _Controller:
    SOURCE_PRESENTATION_ID = "source"

    def __init__(self):
        self.source = CanvasPresentationSpec(
            presentation_id="source",
            kind=CanvasPresentationKind.SOURCE,
            label="Current frame",
            canonical_source_ref="asset-a@revision-a",
            source_revision=7,
            context_revision=11,
        )

    def spec(self, presentation_id):
        return self.source if presentation_id == "source" else None


def test_sequence_dual_view_opens_exact_context_frame_and_restores_single():
    calls = []

    def open_comparison(presentations, **options):
        calls.append((tuple(presentations), options))
        return tuple(item.presentation_id for item in presentations)

    open_comparison.supports_atomic_artifact_materials = True
    source_service = _SourceService()
    presenter = SequenceCanvasDualViewPresenter(
        source_service=source_service,
        presentation_controller=_Controller(),
        open_canvas_comparison=open_comparison,
    )

    opened = presenter.show(
        frames=(4, 5),
        anchor_frame=5,
        timeline_id="timeline-a",
        timeline_revision=3,
    )

    assert source_service.calls == [(4, 0, "RGB")]
    assert opened == ("source", "sequence-input-context-frame")
    presentations, options = calls[-1]
    assert tuple(item.presentation_id for item in presentations) == opened
    assert options["layout"] == "split_vertical"
    material = options["artifact_materials"]["sequence:input:context-frame"]
    assert material.geometry == (6, 4)
    assert material.pixel_format == "rgb8"
    assert int(material.payload[0, 0, 0]) == 4

    # The application registers these materials with its default artifact
    # adapter. Resolve the published descriptor through that real consumer:
    # a producer-specific adapter name must not leave the second pane empty.
    from types import SimpleNamespace
    from PySide6.QtGui import QImage
    from screen_selector.selector.application.canvas.presentations.resolver import CanvasPresentationResolver
    from screen_selector.selector.domain.canvas_presentation import CanvasPresentationStatus
    from screen_selector.selector.domain.image_source import CanvasImageSource
    image = QImage(6, 4, QImage.Format.Format_RGB888)
    image.fill(0)
    canonical = SimpleNamespace(image_source=CanvasImageSource.from_qimage(image),
                                source_revision=7, context_revision=11)
    resolver = CanvasPresentationResolver(canonical)
    resolver.register_artifact_adapter("default", lambda spec: options["artifact_materials"].get(spec.artifact_ref))
    frame = resolver.resolve(presentations[1])
    assert frame.status is CanvasPresentationStatus.READY
    np.testing.assert_array_equal(frame.material_payload, np.full((4, 6, 3), 4, dtype=np.uint8))
    assert frame.display_payload.pixelColor(0, 0).red() == 4

    assert presenter.restore() == ("source",)
    assert calls[-1][1]["layout"] == "single"
