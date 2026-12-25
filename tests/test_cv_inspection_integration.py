from pathlib import Path

import numpy as np
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.inspection.adapters import CanvasPresentationInspectionAdapter
from screen_selector.cv.inspection.contracts import InspectionRequest
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame, CanvasPresentationKind, CanvasPresentationSampleability,
)
from screen_selector.selector.domain.image_source import CanvasImageSource


def test_inspection_keeps_raw_material_and_display_semantics_distinct():
    image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30))
    source = CanvasImageSource.from_qimage(image, raw_array=np.full((3, 4), 7, dtype=np.uint8))
    material = np.ones((3, 4), dtype=np.uint8)
    frame = CanvasPresentationFrame(
        "mask", CanvasPresentationKind.MASK_OVERLAY, 1, 2, 0,
        material_payload=material, material_kind="mask", pixel_format="u8",
        geometry=(4, 3), display_payload=image,
        sampleability=CanvasPresentationSampleability.NOT_SAMPLEABLE,
    )
    report = CanvasPresentationInspectionAdapter(
        source_provider=lambda: source, frame_provider=lambda _id: frame,
    )(InspectionRequest("mask", 1, 2, point=(0, 0)))
    assert report.samples["raw"] == 7
    assert report.samples["material"] == 1
    assert report.samples["display"][:3] == [10, 20, 30]
    assert any(item["code"] == "mask_material_not_image_input" for item in report.diagnostics)


def test_evidence_console_source_contains_no_canvas_viewport():
    source = Path("screen_selector/selector/ui/image_inspection/compare_evidence_widget.py").read_text(encoding="utf-8")
    assert "CanvasWidget" not in source
    assert "ComparisonImageViewport" not in source
