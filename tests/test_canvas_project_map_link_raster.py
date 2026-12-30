"""An incremental layer must have exactly the pixels and hit paths of a fresh one."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter

from screen_selector.selector.application.canvas.project_map.model import Link, Ref
from screen_selector.selector.ui.canvas.project_map.overview_links import OverviewLinks
from screen_selector.selector.ui.canvas.project_map.sheets import MapDrawing, finish, sheet_pixmap
from screen_selector.selector.ui.canvas.project_map.style import LinkStyle


def _graph():
    refs = [Ref("frame", str(i)) for i in range(90)]
    style = LinkStyle(QColor(192, 34, 72, 152), 2.4, Qt.PenStyle.SolidLine, False, True)
    rows = []
    for i, ref in enumerate(refs):
        for j in range(i + 1, min(len(refs), i + 5)):
            link = Link("association", ref, refs[j])
            rows.append((frozenset((ref, refs[j])), link, 0, 0, style, i, j))
    return OverviewLinks(rows, list(range(len(rows))), [-1] * len(refs), {})


@pytest.mark.parametrize("shape", ["arcs", "straight"])
def test_local_strokes_match_full_repaint_after_move_hide_and_return(qapp, shape):
    look = SimpleNamespace(link_width=1.6, link_shape=shape, curvature=1.4)
    rects = [QRectF(40 + (i % 10) * 28, 20 + i // 10 * 34, 12, 14) for i in range(90)]
    graph = _graph()
    field = QRectF(-20, -35, 430, 425)

    def paint(links):
        pixmap = sheet_pixmap(field, 1)
        drawing = MapDrawing()
        drawing.camera = 18, QPointF()
        with QPainter(pixmap) as painter:
            painter.translate(-field.topLeft())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            finish(links.paint(painter, drawing, rects, field.adjusted(-10, -10, 10, 10), look, field=field))
        return pixmap.toImage(), drawing.groups

    _, groups = paint(graph)
    field = QRectF(0, 0, 365, 345)
    original = rects[44]
    for box in (original.translated(9.25, 4), None, original, original):
        rects[44] = box
        image, hits = paint(graph)
        expected, paths = paint(_graph())
        assert hits[0][0] is groups[0][0]
        assert hits == paths
        assert image == expected
    # More than a local change. Nothing from the previous geometry survives.
    rects.reverse()
    assert paint(graph) == paint(_graph())


def test_detail_candidates_keep_crossing_paths_and_reuse_endpoints_only_for_pan():
    graph = _graph()
    anchors = [QRectF(-300, -100, 10, 10) for _ in range(90)]
    anchors[0] = QRectF(-300, 50, 10, 10)
    anchors[1] = None
    points = {1: QPointF(400, 50)}
    shown = [True] * 90
    shown[2] = False
    drawing = MapDrawing()
    area = QRectF(0, 0, 100, 100)

    def candidates(view, field):
        actual = finish(graph.candidates(view, anchors, points, shown, field))
        expected = []
        for n, (a, b) in enumerate(graph.pairs):
            i, j = list(graph.nodes)[a], list(graph.nodes)[b]
            start = anchors[i].center() if anchors[i] is not None else points[i]
            end = anchors[j].center() if anchors[j] is not None else points[j]
            bounds = QRectF(start, end).normalized().adjusted(-90, -90, 90, 90)
            if shown[i] and shown[j] and bounds.intersects(field):
                expected.append(n)
        assert actual == expected
        return actual

    assert 0 in candidates(drawing, area)
    pan = drawing.for_pan()
    assert pan.link_centres is drawing.link_centres
    assert 0 not in candidates(pan, area.translated(700, 0))


def test_nearest_clouds_rescale_only_for_rigid_geometry():
    from screen_selector.selector.ui.canvas.project_map.layer import CanvasMapLayer

    positions = [(i % 7, i // 7) for i in range(70)] + [(0, 0)]
    layer = SimpleNamespace(_whole=True, _piles={}, _decks=SimpleNamespace(active=False),
                            _geometry_epoch=1, _shown_epoch=0, _tick=0, _cloud_distances=None, _p=positions)
    hubs = list(range(len(positions)))

    def check(scale):
        rects = [QRectF(x * scale, y * scale, 10, 10) for x, y in positions]
        if not layer._whole:
            rects[0].translate(1, 0)
        result = finish(CanvasMapLayer._nearest_clouds(layer, rects, hubs, scale))
        for i in hubs:
            distances = [(rects[i].center() - other.center()).manhattanLength() * 0.75 for other in rects]
            assert result[i] == pytest.approx(min(d for d in distances if d >= 1e-6))

    check(90)
    first = layer._cloud_distances
    check(140)
    assert first is layer._cloud_distances
    positions[1] = (0.25, 0)
    layer._geometry_epoch += 1
    check(90)
    assert first is not layer._cloud_distances
    layer._whole = False
    check(140)
