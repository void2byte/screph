"""Record public Canvas paint styles by running the live Qt renderers.

Only paint values leave this adapter. Domain objects, identifiers, callbacks and
renderer implementation stay in the managed application process.
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QFontInfo, QFontMetricsF

from .exporter import WidgetExporter


def color(value):
    return value.name(QColor.NameFormat.HexRgb) + f"{value.alpha():02x}"


class PaintProbe(QPainter):
    """Observe the pens actually used, including layered selection underlays."""
    def __init__(self, image):
        super().__init__(image)
        self.layers = []
        self.labels = []

    def record(self):
        pen, brush = self.pen(), self.brush()
        if brush.style() not in (Qt.BrushStyle.NoBrush, Qt.BrushStyle.SolidPattern):
            raise ValueError("Canvas brush requires an explicit web adapter")
        self.layers.append({
            "stroke": color(pen.color()) if pen.style() != Qt.PenStyle.NoPen else "none",
            "fill": color(brush.color()) if brush.style() != Qt.BrushStyle.NoBrush else "none",
            "width": pen.widthF(), "cosmetic": pen.isCosmetic(),
            # Qt dash entries are in pen-width units; SVG uses user units.
            "dash": [value * pen.widthF() for value in pen.dashPattern()],
            "cap": {Qt.PenCapStyle.RoundCap: "round", Qt.PenCapStyle.FlatCap: "butt", Qt.PenCapStyle.SquareCap: "square"}[pen.capStyle()],
            "join": {Qt.PenJoinStyle.RoundJoin: "round", Qt.PenJoinStyle.BevelJoin: "bevel", Qt.PenJoinStyle.MiterJoin: "miter", Qt.PenJoinStyle.SvgMiterJoin: "miter"}[pen.joinStyle()],
        })

    def drawPath(self, path):
        self.record()
        super().drawPath(path)

    def drawRect(self, *args):
        self.record()
        super().drawRect(*args)

    def drawEllipse(self, *args):
        self.record()
        super().drawEllipse(*args)

    def drawText(self, *args):
        if isinstance(args[0], QRectF):
            font = QFontInfo(self.font())
            self.labels.append({"family": font.family(), "pixels": font.pixelSize(),
                "ascent": QFontMetricsF(self.font()).ascent(), "color": color(self.pen().color()),
                "inset": args[0].x() - 40})
        super().drawText(*args)


def capture_canvas_paint(view, directory):
    from screen_selector.selector.domain.models import ScreenElement
    from screen_selector.selector.domain.selection_area import mark_as_selection_area
    from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, ImagePrimitiveFeature

    assets = WidgetExporter(directory)
    styles, samples, label = {}, [], None
    for kind in ("element", "area", "feature"):
        for state in ("normal", "selected", "multi", "selected-multi", "hover"):
            for scale in (0.5, 1.0, 2.0):
                image = QImage(round(280 * scale), round(180 * scale), QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(QColor("#e7edf2"))
                painter = PaintProbe(image)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.scale(scale, scale)
                    selected, multi = "selected" in state, "multi" in state
                    if kind == "feature":
                        feature = ImagePrimitiveFeature(id="sample", name="1", kind=FeatureKind.REGION,
                            geometry=FeatureGeometry(type="rect", bbox={"x": 40, "y": 35, "w": 180, "h": 110}))
                        view.feature_renderer._draw_geometry(painter, feature, selected=selected, hovered=state == "hover", multi_selected=multi)
                    else:
                        element = ScreenElement(40, 35, 220, 145, id="sample", name="1")
                        if kind == "area":
                            mark_as_selection_area(element)
                        view.element_renderer.draw_elements(painter, {"sample": element}, "sample" if selected else None,
                            multi_selected_element_ids={"sample"} if multi else set(),
                            highlighted_element_ids={"sample"} if state == "hover" else set(), scale_factor=scale)
                    if not painter.layers:
                        raise AssertionError("Native Canvas renderer emitted no supported shapes")
                    layers = painter.layers
                    if kind == "element" and state == "normal" and scale == 1:
                        label = painter.labels[0]
                finally:
                    painter.end()
                key = f"{kind}.{state}"
                styles.setdefault(key, {})[str(scale)] = layers
                samples.append({"style": key, "scale": scale, "asset": assets.image(image)})
    image = QImage(80, 30, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = PaintProbe(image)
    try:
        view.element_renderer.draw_resize_handles(painter, {
            "corner": QRectF(5, 5, 8, 8), ("vertex", 0): QRectF(25, 5, 8, 8),
            ("vertex_active", 0): QRectF(45, 5, 8, 8)}, scale_factor=1)
        handles = dict(zip(("box", "vertex", "activeVertex"), painter.layers, strict=True))
    finally:
        painter.end()
    from screen_selector.selector.ui.canvas.rendering.view_aid_registry import _draw_region_draft, CanvasViewAidDrawContext
    drafts = {}
    for kind, target in (("element", "element"), ("feature", "feature_region")):
        image.fill(Qt.GlobalColor.transparent)
        painter = PaintProbe(image)
        try:
            _draw_region_draft(painter, {"target": target, "type": "rect",
                "bbox": {"x": 5, "y": 5, "w": 60, "h": 20}}, CanvasViewAidDrawContext(scale_factor=1))
            drafts[kind] = painter.layers
        finally:
            painter.end()
    result = {"format": "screph.canvas-paint.v1", "styles": styles, "handles": handles, "drafts": drafts, "label": label,
              "samples": samples, "assets": list(assets._assets.values())}
    (directory / "canvas-paint.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def canvas_paint_journey(ex):
    """Use the managed Selector, then verify its real selection and zoom states."""
    directory = ex.context.workspace_root / "qt-web-export" / "canvas"
    directory.mkdir(parents=True, exist_ok=False)
    first = ex.scene.add("ordinary", (50, 50, 240, 190), name="1")
    ex.scene.add("ordinary", (340, 100, 540, 270), name="2")
    ex.canvas.set_selection_subject(first)
    yield ex.settle()
    view = ex.selector.active_canvas_view
    capture_canvas_paint(view, directory)
    for scale in (0.5, 1.0, 2.0):
        view.set_scale_factor(scale)
        yield ex.settle()
        if view.selected_element_id != first.id:
            raise AssertionError("Native selection was not reflected by the paint view")
        ex.screenshot(f"selected-{scale}")
    (directory / "manifest.json").write_text(json.dumps({"format": "screph.qt-web-export.v1", "status": "passed",
        "scenes": [], "canvasPaint": "canvas-paint.json"}), encoding="utf-8")
    ex.final_evidence["canvas_paint"] = str(directory / "canvas-paint.json")
