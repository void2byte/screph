"""Connections between visible cards in the distant whole-project view."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion

from .sheets import sheet_pixmap

from .style import SPLIT_MARK


def _ends(boxes, control):
    """Clip centre-to-control segments at their boxes, as for a single map link."""
    centres, sizes = boxes[:, :2], boxes[:, 2:]
    delta = control - centres
    distance = np.abs(delta)
    ratios = np.divide(sizes, distance, out=np.ones_like(delta), where=distance > 1e-9)
    fraction = ratios.min(axis=1)
    # If the control point lies inside the card the curve starts at its centre.
    fraction[(distance <= sizes).all(axis=1)] = 0
    return centres + delta * fraction[:, None]


class _Ink:
    """One transparent layer of paths, never the pictures or their hit regions."""

    def __init__(self, field, boxes, paths, image, ids, curves):
        self.field = field
        self.boxes = boxes
        self.paths = paths
        self.image = image
        self.ids = ids
        self.curves = curves

    def repair(self, field, boxes, pairs, padding, ids, curves):
        """Locate changed strokes, then all strokes crossing their old or new pixels."""
        if not self.field.contains(field):
            return None
        moved = ~((boxes == self.boxes) | (np.isnan(boxes) & np.isnan(self.boxes))).all(axis=1)
        changed = moved[pairs].any(axis=1)
        if changed.sum() > len(pairs) // 10:
            return None
        damage = np.concatenate((self.curves[changed[self.ids]], curves[changed[ids]]))
        if not len(damage):
            return changed, set(), QRegion()
        # A few long links can have a combined bounding box the size of
        # the entire view. Use small tiles along those curves instead.
        tile = 32
        nx, ny = (int(field.width()) + tile - 1) // tile, (int(field.height()) + tile - 1) // tile

        def tiles(controls):
            # A quadratic and each of its subcurves are contained in the
            # hull of the endpoints and the intersection of their tangents.
            a, u, b = controls.transpose(1, 0, 2)
            step = 1 / 8
            t = np.linspace(0, 1, 9)[:, None, None]
            ab = (1 - t) * (u - a) + t * (b - u)
            ends = a + t * (u - a + ab)
            mid = ends[:-1] + step * ab[:-1]
            lo = np.minimum(np.minimum(ends[1:], ends[:-1]), mid) - padding
            hi = np.maximum(np.maximum(ends[1:], ends[:-1]), mid) + padding
            origin = field.left(), field.top()
            grid = np.floor((np.concatenate((lo, hi), axis=2) - origin * 2) / tile).astype(np.int32)
            grid[:, :, 2:] += 1
            np.clip(grid, 0, (nx, ny, nx, ny), out=grid)
            return grid.transpose(2, 0, 1)

        # Difference grid for marking rectangles, integral image for
        # testing the remaining curves without scanning each rectangle.
        a, b, c, d = tiles(damage)
        grid = np.zeros((ny + 1, nx + 1), np.int32)
        for x, y, value in ((a, b, 1), (c, b, -1), (a, d, -1), (c, d, 1)):
            np.add.at(grid, (y, x), value)
        dirty = grid.cumsum(0).cumsum(1)[:-1, :-1] > 0
        if dirty.sum() > nx * ny / 2:
            return None
        grid.fill(0)
        grid[1:, 1:] = dirty.cumsum(0).cumsum(1)
        a, b, c, d = tiles(curves)
        affected = (grid[d, c] + grid[b, a] > grid[d, a] + grid[b, c]).any(axis=0)
        region = QRegion()
        edges = np.diff(np.pad(dirty.astype(np.int8), ((0, 0), (1, 1))), axis=1)
        rows, left = np.nonzero(edges == 1)
        _, right = np.nonzero(edges == -1)
        for y, start, end in zip(rows.tolist(), left.tolist(), right.tolist()):
            region |= QRegion(start * tile, y * tile, (end - start) * tile, tile)
        return changed, set(ids[affected].tolist()), region.translated(field.topLeft().toPoint())


class OverviewLinks:
    """One stroke per direction and kind. Preserve the underlying pair for hover."""

    MAX_PIXELS = 2 * 1024 * 1024  # up to 8 MiB from the spare raster budget

    def __init__(self, rows, overview, hosts, tucked):
        self.rows = []
        self.nodes = {}
        pairs, known = [], set()
        for r in overview:
            pair, link, _, _, style, a, b = rows[r]
            a = hosts[a] if hosts[a] >= 0 else a
            b = hosts[b] if hosts[b] >= 0 else b
            a, b = tucked.get(a, a), tucked.get(b, b)
            key = a, b, link.kind, link.reason
            if a == b or key in known:
                continue
            known.add(key)
            pairs.append((self.nodes.setdefault(a, len(self.nodes)), self.nodes.setdefault(b, len(self.nodes))))
            self.rows.append((pair, link, style, SPLIT_MARK.get(link.kind)))
        self.pairs = np.array(pairs, dtype=np.intp).reshape(-1, 2)
        self._cacheable = 256 <= len(pairs) <= 8192 and not any(row[-1] for row in self.rows)
        self._ink = {}

        # At detailed scales anchors can be individual markers within a
        # picture. Index those original endpoints before grouping by host.
        self._indices = np.asarray(overview, dtype=np.intp)
        vertices, inverse = np.unique([rows[i][-2:] for i in overview], return_inverse=True)
        self._vertices = vertices.tolist()
        self._ends = inverse.reshape(-1, 2).T

    def candidates(self, drawing, rects, points, visible, area):
        """Reject pairs past the same edge using the single-stroke margin.

        Keep exact clipping, arrows, parallel offsets and hit paths in the
        stroke pass. A pan at a fixed scale only needs to change the bounds.
        """
        if drawing.link_centres is None:
            xy = np.full((len(self._vertices), 2), np.nan)
            for n, i in enumerate(self._vertices):
                if n % 64 == 0:
                    yield
                if visible[i]:
                    point = rects[i].center() if rects[i] is not None else points[i]
                    if point is not None:
                        xy[n] = point.toTuple()
            drawing.link_centres = xy
        a, b = drawing.link_centres[self._ends]
        left, top, right, bottom = area.adjusted(-90, -90, 90, 90).getCoords()
        keep = ((np.maximum(a, b) > (left, top)) & (np.minimum(a, b) < (right, bottom))).all(axis=1)
        return self._indices[keep].tolist()

    def _curves(self, boxes, area, look):
        # Here markup and folded cards have already been mapped to their visible
        # hosts. There are no parallel offsets, springs or arrows at this scale.
        a, b = boxes[self.pairs.T]
        left, top, right, bottom = area.adjusted(-90, -90, 90, 90).getCoords()
        lo, hi = (left, top), (right, bottom)
        keep = np.flatnonzero(((np.maximum(a[:, :2], b[:, :2]) > lo) &
                               (np.minimum(a[:, :2], b[:, :2]) < hi)).all(axis=1))
        a, b = a[keep], b[keep]
        mid = (a[:, :2] + b[:, :2]) * 0.5
        if look.link_shape == "straight":
            control = mid
        else:
            dx, dy = (b[:, :2] - a[:, :2]).T
            length = np.hypot(dx, dy)
            bend = 2 * look.curvature * np.minimum(0.13, 52 / np.maximum(length, 1))
            control = mid + np.column_stack((dy * bend, -dx * bend))
        start, end = _ends(a, control), _ends(b, control)
        left, top, right, bottom = area.getCoords()
        # Only a line with both ends outside the drawing can miss it.
        def inside(rectangles):
            x, y = rectangles[:, :2].T
            return (x >= left) & (x <= right) & (y >= top) & (y <= bottom)

        crosses = ~(inside(a) | inside(b))
        if look.link_shape == "straight":
            control = (start + end) * 0.5
        return keep, crosses, np.stack((start, control, end), axis=1)

    def paint(self, painter, drawing, rects, area, look, *, field=None):
        """Paint the same paths in scene order after a local or a global change."""
        boxes = np.array([rects[i].getRect() if rects[i] is not None else (np.nan,) * 4
                          for i in self.nodes]).reshape(-1, 4)
        boxes[:, 2:] *= 0.5
        boxes[:, :2] += boxes[:, 2:]
        paths = [None] * len(self.rows)
        scale = drawing.camera[0] if drawing.camera is not None else None
        cache = (field is not None and scale is not None and scale < 32 and self._cacheable
                 and painter.device().devicePixelRatioF() == 1 and field == QRectF(field.toAlignedRect())
                 and field.width() * field.height() <= self.MAX_PIXELS)
        key = scale, look.link_shape, look.link_width, look.curvature
        previous = self._ink.get(key) if cache else None
        ids, crosses, curves = self._curves(boxes, area, look)
        repair = None
        if previous is not None:
            repair = previous.repair(field, boxes, self.pairs, look.link_width + 2, ids, curves)
            yield
        hits, shown = [], []
        straight = look.link_shape == "straight"
        rows = zip(ids.tolist(), crosses.tolist(), *curves.reshape(-1, 6).T.tolist())
        for n, (index, outside, x, y, u, v, ex, ey) in enumerate(rows):
            if n % 64 == 0:
                yield
            path = None if repair is None or repair[0][index] else previous.paths[index]
            if path is None:
                path = QPainterPath()
                path.moveTo(x, y)
                if straight:
                    path.lineTo(ex, ey)
                else:
                    path.quadTo(u, v, ex, ey)
            if outside and not path.intersects(area):
                continue
            paths[index] = path
            if repair is None or index in repair[1]:
                shown.append((index, path))
            pair, link, _, _ = self.rows[index]
            hits.append((path, pair, link))
        if cache:
            image = sheet_pixmap(field, 1)
            ink = QPainter(image)
            try:
                ink.translate(-field.topLeft())
                ink.setRenderHint(QPainter.RenderHint.Antialiasing)
                yield from self._stroke(ink, shown, look)
                if repair is not None:
                    # Restore unchanged pixels *after* drawing. Clipping a
                    # translucent curve at the dirty edge changes its coverage.
                    ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                    ink.setClipRegion(QRegion(field.toRect()) - repair[2])
                    ink.drawPixmap(previous.field.topLeft(), previous.image)
            finally:
                ink.end()
            painter.drawPixmap(field.topLeft(), image)
            self._ink.pop(key, None)
            self._ink[key] = _Ink(field, boxes, paths, image, ids, curves)
            while len(self._ink) > 2 or sum(v.image.width() * v.image.height() for v in self._ink.values()) > self.MAX_PIXELS:
                del self._ink[next(iter(self._ink))]
        else:
            yield from self._stroke(painter, shown, look)
        drawing.groups, drawing.signals = hits, []
        drawing.group_bounds = drawing.overlay_paths = drawing.overlay_camera = None

    def _stroke(self, painter, paths, look):
        pens = {}
        current_pen = None
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for n, (index, path) in enumerate(paths):
            if n % 16 == 0:
                yield
            _, link, style, mark = self.rows[index]
            key = link.kind, link.reason
            pen = pens.get(key)
            if pen is None:
                color = QColor(style.color)
                color.setAlphaF(max(0.58, color.alphaF()))
                pen = QPen(color, (1.8 if style.strong else 1.0) * look.link_width)
                # At one pixel both ends meet a card, dot or name. Only
                # wider strokes need a rounded cap.
                pen.setCapStyle(Qt.PenCapStyle.FlatCap if pen.widthF() <= 1 else Qt.PenCapStyle.RoundCap)
                pens[key] = pen
            if pen is not current_pen:
                painter.setPen(pen)
                current_pen = pen
            painter.drawPath(path)
            if mark:
                middle = path.pointAtPercent(0.5)
                painter.setPen(pen.color())
                current_pen = None
                painter.drawText(QRectF(middle.x() - 12, middle.y() - 16, 24, 14), Qt.AlignmentFlag.AlignCenter, mark)
