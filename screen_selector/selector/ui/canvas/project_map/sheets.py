"""Cooperative painting of off-screen map sheets on the GUI thread."""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Generator

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPen, QPixmap, QPolygonF

from screen_selector.selector.application.canvas.project_map.model import Ref
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM

from .detail import DetailTransitions


class MarkerPoints:
    """Project markup inside a frame only when a marker or a link actually needs it."""

    def __init__(self, rects, positions, folded):
        self.rects = rects
        self.positions = positions
        self.folded = folded
        self._points = {}

    def __getitem__(self, i):
        pos = self.positions[i]
        if pos is None:
            return None
        known = self._points.get(i)
        if known is not None:
            return known
        frame, fx, fy = pos
        rect = self.rects[frame]
        if rect is None or frame in self.folded:
            return None
        x, y, w, h = rect.getRect()
        self._points[i] = point = QPointF(x + fx * w, y + fy * h)
        return point


class MapDrawing:
    """All projections and hit regions belonging to one raster, independent of a pending one."""

    def __init__(self):
        self.camera = None
        self.viewport = None
        self.aimed = None
        self.picture_epoch = None
        self.hover = None, ()
        self.arranged: tuple | None = None   # names and link ends of the whole map at one zoom
        self.drawn: tuple | None = None      # places of nodes and links in the last picture of the whole map
        self.pile_spread: dict = {}
        self.crowded: set = set()   # hubs whose neighbours, not the zoom, keep their pictures folded
        self.draw_refs: list = []
        self.picture_indices: list[int] | None = None
        self.pile_turn: dict = {}
        self.large: set = set()     # frames at a size one works with
        self.chip_cells: dict = {}
        self.details = DetailTransitions()
        self.title_hits: dict[Ref, QRectF] = {}
        self.dots: dict[Ref, QPointF] = {}   # nodes left without a name and a picture
        self.plates: set[Ref] = set()   # names that must be shown and found no free place
        self.picture_alpha: dict[Ref, float] = {}
        self.marker_titles: list = []
        self.overlay_paths = None
        self.overlay_camera = None
        self.geometry_cache = None
        self.link_centres = None
        self.cards: dict[Ref, QRectF] = {}
        self.markers: dict[Ref, QPointF] = {}
        self.groups: list = []   # drawn path, endpoint pair and representative relation
        self.group_bounds = None
        self.accent_groups: list = []   # the same for the links that only what is chosen brings out
        self.signals: list = []

    def for_pan(self):
        """Share only completed geometry and placement. Painting writes new hits and paths."""
        other = MapDrawing()
        other.aimed = self.aimed
        other.arranged = self.arranged
        other.picture_indices = self.picture_indices
        other.geometry_cache = self.geometry_cache
        other.link_centres = self.link_centres
        other.chip_cells, other.large = self.chip_cells, self.large
        other.pile_spread, other.pile_turn, other.crowded = self.pile_spread, self.pile_turn, self.crowded
        other.title_hits, other.dots = self.title_hits.copy(), self.dots.copy()
        other.plates, other.picture_alpha = self.plates.copy(), self.picture_alpha.copy()
        return other


def finish(steps):
    """Immediate projection for interaction, overlays and small live scenes."""
    try:
        while True:
            next(steps)
    except StopIteration as result:
        return result.value


def sheet_pixmap(rect, ratio):
    pixmap = QPixmap(round(rect.width() * ratio), round(rect.height() * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


@dataclass(slots=True)
class SheetJob:
    """A private back buffer. Only the completed raster and drawing are published together.

    The painter belongs exclusively to the offscreen pixmap, never a widget. Close it
    before discarding the buffer, including on cancellation between two batches.
    """

    key: tuple
    scale: float
    origin: QPointF
    pixmap: QPixmap
    sheet: QRectF
    drawing: MapDrawing
    aimed: tuple | None
    reveal: bool = True
    painter: QPainter | None = None
    steps: Generator | None = None
    work: float = 0.0
    visited: bool = False

    @classmethod
    def start(cls, layer, key, scale, origin, sheet, *, placement=None, reveal=True):
        drawing = placement.for_pan() if placement is not None else MapDrawing()
        drawing.camera = scale, origin
        drawing.hover = layer._hover, layer._hover_links
        job = cls(key, scale, origin, sheet_pixmap(sheet, layer.devicePixelRatioF()), sheet, drawing, layer._aimed, reveal)
        job.painter = QPainter(job.pixmap)
        job.painter.translate(-sheet.topLeft())
        job.steps = layer._render_steps(job.painter, sheet)
        return job

    @property
    def ready(self):
        return self.steps is None

    def focus(self, crop):
        """Until placement finishes only geometry exists. Shrink the pending paint to the actual view."""
        if self.drawing.drawn is not None or self.ready or crop.isEmpty() or crop == self.sheet:
            return
        # The suspended renderer holds the same rectangle and painter. It has
        # not set any brush, clip or render hints at this stage.
        self.sheet.setRect(*crop.getRect())
        self.painter.end()
        self.pixmap = sheet_pixmap(crop, self.pixmap.devicePixelRatioF())
        self.painter.begin(self.pixmap)
        self.painter.translate(-crop.topLeft())

    def covers(self, key, origin, view):
        return self.key == key and self.sheet.adjusted(-1, -1, 1, 1).contains(view.translated(self.origin - origin))

    def keeps_picture(self, aimed, ix):
        if self.aimed == aimed:
            return True
        # A different aim is immaterial if the ordinary collision pass
        # already kept this picture. Never reuse a forced placement.
        if self.aimed is not None or self.drawing.geometry_cache is None:
            return False
        hub, picture = aimed
        cloud = self.drawing.chip_cells.get(ix.get(hub))
        return cloud is not None and any(ref == picture and alpha > 0.5 for _, ref, _, alpha in cloud[1])

    def advance(self, budget):
        if self.ready:
            return True
        start = perf_counter()
        deadline = start + budget
        try:
            while True:
                next(self.steps)
                if perf_counter() >= deadline:
                    return False
        except StopIteration:
            self.steps = None
            self.painter.end()
            return True
        finally:
            self.work += perf_counter() - start

    def close(self):
        try:
            if not self.ready:
                self.steps.close()
        finally:
            if not self.ready:
                self.painter.end()
            self.drawing.camera = None


class ZoomNeighbours:
    """Recently visited scales and any missing neighbours of a stationary whole map."""

    MAX_PIXELS = 14 * 1024 * 1024  # 56 MiB plus 8 MiB for overview strokes
    HISTORY = 3  # the previous pair of levels and a jump elsewhere on the map

    def __init__(self, layer):
        self.layer = layer
        self.levels: dict[float, SheetJob] = {}
        self.timer = QTimer(layer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._prepare)

    def clear(self, *, keep_key=None):
        self.timer.stop()
        for scale, job in tuple(self.levels.items()):
            if job.key != keep_key:
                self.levels.pop(scale).close()

    def pictures_changed(self):
        # An unfinished projection has no pixels from the old thumbnails.
        # Keep its placement work through the bursts of arrivals at startup.
        for scale, job in tuple(self.levels.items()):
            if job.drawing.picture_epoch is not None:
                self.levels.pop(scale).close()

    @staticmethod
    def _pixels(pixmap):
        return pixmap.width() * pixmap.height()

    def adjacent(self, scale):
        factor = CANVAS_ZOOM.wheel_factor
        return self.layer._clamp_free(scale * factor), self.layer._clamp_free(scale / factor)

    def pause(self, job):
        """Can this job be resumed on the opposite stroke of the wheel?"""
        layer = self.layer
        if (job.key != layer._content_key() or layer._cache is None
                or job.drawing.picture_epoch not in (None, layer._picture_epoch)
                or not job.ready and job.scale not in self.adjacent(layer._cache[1])):
            return False
        self.store(job)
        return True

    def take(self, key, scale, origin):
        """Continue even a partly drawn notch in the foreground, if its crop fits."""
        self.timer.stop()
        job = self.levels.pop(scale, None)
        if job is None:
            return None
        view = self.layer._sheet(scale, origin, 0)
        if (job.key != key or job.drawing.picture_epoch not in (None, self.layer._picture_epoch)
                or not job.keeps_picture(self.layer._aimed, self.layer._ix)):
            job.close()
            return None
        if job.ready and job.covers(key, origin, view):
            job.drawing.camera = scale, job.origin
            return job
        crop = self.layer._sheet(scale, origin, self.layer.ZOOM_MARGIN).translated(job.origin - origin)
        if job.drawing.drawn is None:
            job.focus(crop)
            return job
        if job.covers(key, origin, view):
            return job
        # Even outside the old pixels all node positions, captions and link
        # anchors at this level are exact in the previous coordinate system.
        job.close()
        return SheetJob.start(self.layer, key, scale, job.origin, crop, placement=job.drawing)

    def remember(self, cache, drawing):
        """Revisiting a scale after a jump or a burst can use the last sharp crop as well."""
        key, scale, origin, pixmap, _ = cache
        if (drawing.geometry_cache is None or drawing.geometry_cache[0][:3] != (scale, origin.x(), origin.y())
                or self._pixels(pixmap) > self.MAX_PIXELS):
            return
        self.clear(keep_key=key)
        self.store(SheetJob(*cache, drawing, drawing.aimed, visited=True))

    def store(self, job):
        """Keep recent levels and interrupted work within the same raster budget."""
        previous = self.levels.pop(job.scale, None)
        if previous is not None:
            previous.close()
        self.levels[job.scale] = job
        # A speculative crop never evicts a level the user actually saw.
        remaining, visited = self.MAX_PIXELS, 0
        newest = reversed(tuple(self.levels.items()))
        for level, job in sorted(newest, key=lambda item: not item[1].visited):
            cost = self._pixels(job.pixmap)
            if (job.visited and visited == self.HISTORY) or cost > remaining:
                self.levels.pop(level).close()
                continue
            remaining -= cost
            visited += int(job.visited)

    def schedule(self):
        if not self.timer.isActive():
            # Let Qt present the sharp frame and service input before
            # allocating another projection for a speculative level.
            self.timer.start(32)

    def _prepare(self):
        layer = self.layer
        if (not layer.isVisible() or not layer._free or not layer._whole or layer._decks.active
                or layer._camera_or_nodes_moving() or layer._drag or layer._sheet_job or layer._zoom_rest.isActive()
                or layer._fresh_pictures or layer._cache is None):
            return
        key = layer._content_key()
        if layer._cache[:2] != (key, layer._scale):
            return
        targets = self.adjacent(layer._scale)
        for scale, job in tuple(self.levels.items()):
            if job.key != key or scale == layer._scale or (scale not in targets and not job.visited):
                self.levels.pop(scale).close()
        for scale in targets:
            if scale == layer._scale:
                continue
            origin = layer._neighbour_origin(scale)
            job = self.levels.get(scale)
            if job is not None and (not job.covers(key, origin, layer._sheet(scale, origin, 0))
                                    or not job.keeps_picture(layer._aimed, layer._ix)):
                self.levels.pop(scale).close()
                job = None
            if job is None:
                sheet = layer._sheet(scale, origin, layer.SHEET_MARGIN / 2)
                used = sum(self._pixels(item.pixmap) for item in self.levels.values())
                ratio = layer.devicePixelRatioF()
                if sheet.isEmpty() or used + round(sheet.width() * ratio) * round(sheet.height() * ratio) > self.MAX_PIXELS:
                    continue
                job = SheetJob.start(layer, key, scale, origin, sheet)
                self.levels[scale] = job
            if not job.ready:
                if layer._arrivals.isActive() and job.drawing.drawn is not None:
                    return
                try:
                    layer._paint_batch(job, 0.003)
                except Exception as error:
                    layer.paint_failed(error)
                    self.clear()
                    return
                self.timer.start(0)
                return


class AccentLinks:
    """One viewport of selected paths. Yield only between complete strokes.

    The pixmap has no active painter between frames. Each published prefix
    owns exactly the curves that can be picked on screen.
    """

    def __init__(self, key, area, ratio):
        self.key = key
        self.area = area
        self.image = sheet_pixmap(area, ratio)
        self.presented = 0.0
        self.hits = []
        self.painter = QPainter()
        self.steps = None

    def advance(self):
        if self.steps is None:
            return
        painter = self.painter
        painter.begin(self.image)
        try:
            painter.translate(-self.area.topLeft())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            deadline = perf_counter() + 0.004
            for _ in self.steps:
                if perf_counter() >= deadline:
                    break
            else:
                self.steps = None
        finally:
            painter.end()


class Silhouettes:
    """Low-contrast shapes for a strip reached before its detailed sheet."""

    def __init__(self, layer):
        # The projection contains *all* cards, including the ones culled
        # from a neighbourhood's raster. Keep their actual depth and shape.
        self.scale, self.origin = layer._cache[1:3]
        boxes, dots = [], []
        for i, rect in enumerate(layer.drawing.geometry_cache[1][0]):
            if rect is None or i in layer._decks.deck_of:
                continue
            if layer._node_kind[i] == "frame" or i in layer._decks.members:
                boxes.append(rect)
            else:
                cloud = layer.drawing.chip_cells.get(i)
                if cloud is not None:
                    boxes.extend(card for card, _, _, opacity in cloud[1] if opacity > 0.5)
                point = rect.center()
                dots.append((point.x(), point.y()))
        self.cards = boxes
        self.bounds = np.array([box.getCoords() for box in boxes]).reshape(-1, 4).T
        self.points = np.array(dots).reshape(-1, 2).T

    def paint(self, painter, region, origin, scale, palette):
        factor = scale / self.scale
        shift = origin - self.origin * factor
        clip = QRectF(region.boundingRect()).adjusted(-4, -4, 4, 4).translated(-shift)
        x1, y1, x2, y2 = (c / factor for c in clip.getCoords())
        left, top, right, bottom = self.bounds
        visible = (left < x2) & (right > x1) & (top < y2) & (bottom > y1)
        x, y = self.points
        dots = (x1 <= x) & (x <= x2) & (y1 <= y) & (y <= y2)
        painter.save()
        painter.setClipRegion(region, Qt.ClipOperation.IntersectClip)
        painter.translate(shift)
        painter.scale(factor, factor)
        painter.setOpacity(painter.opacity() * 0.26)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.window)
        if visible.any():
            painter.drawRects([self.cards[i] for i in np.flatnonzero(visible)])
        if dots.any():
            painter.setPen(QPen(palette.text, 6 / factor, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPoints(QPolygonF([QPointF(x[i], y[i]) for i in np.flatnonzero(dots)]))
        painter.restore()
