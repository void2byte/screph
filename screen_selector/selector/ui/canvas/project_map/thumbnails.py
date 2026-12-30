"""Small images of map frames. Never reads files on the GUI thread, never seeks.

Sources, cheapest first: images the user has already seen on Canvas (also the
picture of the current frame while the map owns the camera), the timeline's own
thumbnail cache, and the timeline's read-only preview source. That source is
the one the timeline hover preview uses (``TimelineHoverPreviewSource``): it
decodes one frame at a time in a worker, checks the Capture placement and
source generation before and after, and needs no filmstrip. The map keeps its
own instance, so it never cancels the hover preview of the timeline.
"""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QObject, QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage

from screen_selector.cv.timeline.hover_preview_source import TimelineHoverPreviewSource
from screen_selector.selector.application.canvas.project_map.timeline import recording

_SEEN_LIMIT = 120
_SEEN_SIZE = QSize(320, 180)
_TIMELINE_LIMIT = 200    # or as many as the scene has frames
_SIZE = QSize(256, 144)  # about 150 KB each: both caches stay under 70 MB


class MapThumbnails(QObject):
    changed = Signal()

    def __init__(self, owner, view, parent):
        super().__init__(parent)
        self.owner, self.view = owner, view
        self._seen: OrderedDict = OrderedDict()      # Ref -> QImage
        self._timeline: OrderedDict = OrderedDict()  # Ref -> QImage
        # Two numbers per frame outlive its picture: a card that forgot its shape would change
        # the layout, and the layout would ask for other pictures.
        self._sizes: dict = {}                       # Ref -> pixels of the image Canvas has shown
        self._shapes: dict = {}                      # Ref -> pixels of the timeline's picture
        self._recordings: dict = {}                  # recording -> the last frame seen, else the first picture
        # Fitted into a wide box a tall frame is too small to be read. It is asked for again in a tall one.
        self._cramped: set = set()
        self._wanted: list = []                      # (Ref, placement index), nearest first
        self._asked = None                           # (Ref, index) the preview source works on
        self._asked_box = _SIZE
        self._limit = _TIMELINE_LIMIT
        self._host = None
        self._source: TimelineHoverPreviewSource | None = None

    def clear(self):
        for known in (self._seen, self._timeline, self._sizes, self._shapes, self._recordings, self._cramped):
            known.clear()
        self._wanted.clear()
        self._asked = None
        if self._source is not None:
            self._source.cancel()

    def close(self):
        self._wanted.clear()
        self._asked = None
        if self._source is not None:
            self._source.close()
            self._source = None

    def remember_current(self):
        """Keep a small copy of the image Canvas shows now (no file access)."""
        key = self.owner.current
        image = self.view.base_image
        if key is None or image is None or image.isNull():
            return
        size = (image.width(), image.height())
        # A width-only limit leaves very tall images effectively unbounded.
        box = _SEEN_SIZE if image.width() >= image.height() else _SEEN_SIZE.transposed()
        small = image.scaled(box.boundedTo(image.size()), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        self._seen[key] = small
        self._sizes[key] = self._recordings[recording(key)] = size
        self._seen.move_to_end(key)
        while len(self._seen) > _SEEN_LIMIT:
            self._seen.popitem(last=False)
        self.changed.emit()

    def image(self, key) -> QImage | None:
        return self._seen.get(key) or self._timeline.get(key)

    def source_size(self, key) -> tuple[int, int] | None:
        return self._sizes.get(key)

    def shape(self, key) -> tuple[int, int] | None:
        """Width and height in proportion to the frame: the timeline keeps the shape, not the size."""
        return self._sizes.get(key) or self._shapes.get(key)

    def likely_shape(self, key) -> tuple[int, int] | None:
        """The same, and until the picture arrives the shape of another frame of the same recording."""
        return self.shape(key) or self._recordings.get(recording(key))

    def want(self, rows: dict):
        """``rows`` maps frames to a placement index. Missing pictures load nearest first."""
        host = self.owner.capture.get_timeline_presentation_host()
        self._bind(host)
        # A scene does not throw out its own pictures, those of others leave the cache first.
        self._limit = max(_TIMELINE_LIMIT, len(rows))
        for key in rows.keys() & self._timeline.keys():
            self._timeline.move_to_end(key)
        playhead = self.owner.frames.current_frame
        found = False
        wanted = []
        for key, index in rows.items():
            if self._loaded(key):
                continue
            # A picture that is too small waits for a larger one, the timeline has nothing else for it.
            # A deferred filmstrip request also queues a decode on the GUI thread for
            # imported images. A cache miss belongs only to our preview worker.
            cached = host.peek_timeline_thumbnail(index, _SIZE.width(), _SIZE.height()) \
                if host is not None and key not in self._timeline else None
            if cached is not None and not cached.isNull():
                self._store(key, cached, _SIZE)
                found = True
            if not self._loaded(key):
                wanted.append((key, index))
        # A refreshed scene can still need the thumbnail currently being decoded.
        wanted.sort(key=lambda row: (row != self._asked, abs(row[1] - playhead)))
        self._wanted = wanted
        if found:
            self.changed.emit()
        if self._asked is None or self._asked not in wanted:
            self._asked = None
            self._next()

    @property
    def waiting(self):
        return len(self._wanted) > 1

    def prioritize(self, placements, viewport, sheet):
        """One source can appear on a card, as a cover and inside several groups."""
        if not self.waiting:
            return
        rank = {}
        for ref, rect in placements:
            if viewport.intersects(rect):
                rank[ref] = 0
            elif sheet.intersects(rect):
                rank.setdefault(ref, 1)
        first = int(self._asked is not None)
        self._wanted[first:] = sorted(self._wanted[first:], key=lambda row: rank.get(row[0], 2))

    def _bind(self, host):
        if host is self._host:
            return
        self._host = host
        self._asked = None
        if self._source is not None:
            self._source.close()
            self._source.deleteLater()
            self._source = None
        if host is None:
            return
        self._source = TimelineHoverPreviewSource(host.timeline_frame_source, host.timeline_metrics_source, parent=self)
        self._source.ready.connect(self._ready)
        self._source.failed.connect(self._failed)
        self._source.invalidated.connect(self._invalidated)

    def _next(self):
        if self._source is None:
            return
        while self._wanted:
            key, index = self._wanted[0]
            if self._loaded(key):
                self._wanted.pop(0)
                continue
            self._asked, self._asked_box = (key, index), self._box(key)
            self._source.request(index, self._asked_box)
            return
        self._asked = None
        self._source.cancel()

    def _loaded(self, key) -> bool:
        return key in self._seen or key in self._timeline and key not in self._cramped

    def _box(self, key) -> QSize:
        width, height = self.shape(key) or (1, 0)
        return _SIZE.transposed() if height > width else _SIZE

    def _store(self, key, image, box: QSize):
        self._timeline[key] = image
        self._shapes[key] = shape = (image.width(), image.height())
        self._recordings.setdefault(recording(key), shape)
        # The tall box is the last one: rounded to pixels, a frame almost square is tall in one box and not in the other.
        cramped = box == _SIZE and image.height() > image.width()
        (self._cramped.add if cramped else self._cramped.discard)(key)
        self._timeline.move_to_end(key)
        while len(self._timeline) > self._limit:
            self._timeline.popitem(last=False)

    @Slot(int, QImage)
    def _ready(self, frame, image):
        asked = self._asked
        if asked is None or asked[1] != frame:
            return
        if not image.isNull():
            self._store(asked[0], image, self._asked_box)
            self.changed.emit()
            if self._asked == asked and not self._loaded(asked[0]):
                self._next()   # the same frame once more, larger
                return
        self._skip(asked)

    @Slot(int, str)
    def _failed(self, frame, _error):
        asked = self._asked
        if asked is not None and asked[1] == frame:
            self._skip(asked)

    def _skip(self, asked):
        if self._wanted and self._wanted[0] == asked:
            self._wanted.pop(0)
        self._asked = None
        self._next()

    @Slot()
    def _invalidated(self):
        # The timeline changed (reorder, replacement): placements in the queue are stale.
        self._wanted.clear()
        self._asked = None
