"""Bounded, read-only hover previews over the Capture-owned timeline."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QImage

from .metrics_binding import capture_frame_manager
from .stored_thumbnail_loader import StoredThumbnailLoader


@dataclass(frozen=True)
class _Request:
    frame: int
    width: int
    height: int
    key: tuple
    generation: int


class TimelineHoverPreviewSource(QObject):
    """One active decode/request, one latest target, and twelve scaled images.

    ``cancel`` revokes publication, not another consumer's Capture decode.
    A running local decode is allowed to finish without waiting on the GUI.
    No synchronous frame getter or preview-changing video request is used.
    """

    ready = Signal(int, QImage)
    failed = Signal(int, str)
    invalidated = Signal()
    CACHE_LIMIT = 12

    def __init__(self, frame_source, metrics_source=None, parent=None):
        super().__init__(parent)
        self._closed = False
        # Optional: frame index -> QRect of the frame image the preview shows.
        self.region_provider = None
        # Optional: frame index -> markup snapshot boxes painted over the preview.
        self.markup_provider = None
        self._generation = 0
        self._current = None
        self._active = None
        self._waiting = None
        self._cache = OrderedDict()
        self._connections = []
        self._loader = StoredThumbnailLoader(self)
        self._loader.ready.connect(self._decoded)
        self._pump_timer = QTimer(self)
        self._pump_timer.setSingleShot(True)
        self._pump_timer.timeout.connect(self._pump)
        self.set_sources(frame_source, metrics_source)

    def set_sources(self, frame_source, metrics_source=None):
        """Rebind explicitly when the presentation's Capture backend changes."""
        self._disconnect()
        self.invalidate()
        self._source = frame_source
        self._manager = capture_frame_manager(frame_source, metrics_source)
        self._preview_owner = self._manager or frame_source
        candidates = (frame_source, getattr(frame_source, "model", None), self._manager)
        self._request_owner = next((owner for owner in candidates if callable(
            getattr(owner, "request_timeline_thumbnail_frame", None))), None)
        event_owner = next((owner for owner in candidates if
                            getattr(owner, "external_frame_ready", None) is not None), None)
        self._connect(event_owner, "external_frame_ready", self._frame_ready)
        self._connect(event_owner, "external_frame_state_changed", self._frame_state)
        self._connect(self._preview_owner, "storage_frame_ready", self._frame_ready)
        self._connect(self._preview_owner, "timeline_revision_changed", self._revision_changed)
        self._connect(self._preview_owner, "frames_cleared", self.invalidate)

    def _connect(self, owner, name, slot):
        signal = getattr(owner, name, None)
        if signal is not None:
            signal.connect(slot)
            self._connections.append((signal, slot))

    def _disconnect(self):
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except RuntimeError:
                pass  # Capture's QObject may already have been destroyed.
        self._connections.clear()

    def _key(self, frame, width, height):
        owner = self._preview_owner
        mapping = getattr(owner, "timeline_mapping_service", None)
        if callable(mapping):
            placement = mapping().resolve_placement(frame)
            identity = (placement.timeline_id, placement.clip_id, placement.source_frame_ref)
        else:
            identity = (getattr(owner, "timeline_revision", 0),)
        return (id(owner), getattr(owner, "external_source_generation", 0),
                identity, frame, width, height)

    def _is_current_source(self, request):
        try:
            return (request.generation == self._generation
                    and request.key == self._key(request.frame, request.width, request.height))
        except (IndexError, LookupError, ValueError, RuntimeError):
            return False

    def request(self, frame_index: int, size: QSize):
        if self._closed:
            return
        frame, width, height = int(frame_index), max(1, size.width()), max(1, size.height())
        # The popup supplies screen-bounded geometry. Keep accidental oversized
        # callers from retaining unbounded buffers in this transient cache.
        width, height = min(1024, width), min(1024, height)
        try:
            request = _Request(frame, width, height, self._key(frame, width, height), self._generation)
        except (IndexError, LookupError, ValueError, RuntimeError) as exc:
            self.cancel()
            self.failed.emit(frame, str(exc))
            return
        if request == self._current:
            return
        self._current = request
        if self._active is not None and not self._is_current_source(self._active):
            self._active = self._waiting = None
            self._cache.clear()
        self._pump_timer.start(0)

    def cancel(self):
        self._current = None
        self._pump_timer.stop()
        if self._waiting == "storage":
            self._active = self._waiting = None

    def invalidate(self):
        self._generation += 1
        self.cancel()
        self._active = self._waiting = None
        self._cache.clear()
        self.invalidated.emit()

    @Slot(object)
    def _revision_changed(self, _payload):
        # Appending leaves previously captured frame references valid. Reorder,
        # replacement and deletion are checked against exact owner placements.
        for key in tuple(self._cache):
            try:
                valid = key == self._key(key[-3], key[-2], key[-1])
            except (IndexError, LookupError, ValueError, RuntimeError):
                valid = False
            if not valid:
                self._cache.pop(key, None)
        if self._current is not None and not self._is_current_source(self._current):
            self.invalidate()
        elif self._active is not None and not self._is_current_source(self._active):
            self._active = self._waiting = None
            self._pump_timer.start(0)

    @Slot()
    def _pump(self):
        request = self._current
        if self._closed or request is None:
            return
        if not self._is_current_source(request):
            self.invalidate()
            return
        image = self._cache.get(request.key)
        if image is not None:
            self._cache.move_to_end(request.key)
            self.ready.emit(request.frame, image)
            return
        if self._active is not None or self._loader.busy:
            return
        self._active = request
        self._load_active()

    def _load_active(self):
        request = self._active
        if request is None:
            return
        try:
            getter = getattr(self._preview_owner, "get_timeline_preview_source", None)
            if not callable(getter):
                raise RuntimeError("Source does not provide read-only timeline previews")
            source = getter(request.frame)
            if source is not None:
                self._waiting = None
                provider = self.region_provider
                region = provider(request.frame) if callable(provider) else None
                markup_provider = self.markup_provider
                markup = markup_provider(request.frame) if callable(markup_provider) else None
                size = QSize(request.width, request.height)
                if markup:
                    self._loader.submit(request, source, size, region=region, markup=markup)
                elif region is None:
                    self._loader.submit(request, source, size)
                else:
                    self._loader.submit(request, source, size, region=region)
                return
            video = getattr(self._preview_owner, "video_frame_request_for_index", None)
            if callable(video) and video(request.frame) is not None:
                self._waiting = "external"
                if self._request_owner is None or not self._request_owner.request_timeline_thumbnail_frame(request.frame):
                    raise RuntimeError("Capture did not admit the hover preview request")
                return
            if bool(getattr(self._preview_owner, "storage_pending", False)):
                self._waiting = "storage"
                return
            raise RuntimeError("Frame preview is unavailable")
        except Exception as exc:
            self._finish(request, None, exc)

    @Slot(int)
    def _frame_ready(self, frame):
        request = self._active
        if self._closed or request is None or request.frame != frame or self._waiting is None:
            return
        self._active = self._waiting = None
        self._pump_timer.start(0)

    @Slot(object)
    def _frame_state(self, payload):
        request = self._active
        if (self._closed or request is None or self._waiting != "external"
                or not isinstance(payload, dict) or payload.get("frame_index") != request.frame):
            return
        if payload.get("source_generation", request.key[1]) != request.key[1]:
            return
        if payload.get("state") in {"failed", "cancelled", "stale", "suppressed"}:
            self._finish(request, None, RuntimeError(str(payload.get("error") or payload["state"])))

    @Slot(object, object, object)
    def _decoded(self, request, image, error):
        self._finish(request, image, error)

    def _finish(self, request, image, error):
        if self._closed:
            return
        if self._active == request:
            self._active = self._waiting = None
        valid = self._is_current_source(request)
        if valid and isinstance(image, QImage) and not image.isNull():
            self._cache[request.key] = image
            self._cache.move_to_end(request.key)
            while len(self._cache) > self.CACHE_LIMIT:
                self._cache.popitem(last=False)
        if request == self._current:
            if not valid:
                self.invalidate()
            elif error is not None:
                self._current = None
                self.failed.emit(request.frame, str(error))
            elif image is not None:
                self.ready.emit(request.frame, image)
        elif self._current is not None:
            self._pump_timer.start(0)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.cancel()
        self._disconnect()
        self._cache.clear()
        self._active = self._waiting = None
        self._loader.close()
