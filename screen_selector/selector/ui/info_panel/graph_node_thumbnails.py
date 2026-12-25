"""Lazy, read-only graph crops from each subject's declared source material.

The graph schedules calls outside painting. This adapter never navigates Canvas,
uses a cover image, or loads the project's image inventory eagerly.
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
import json
from math import ceil, floor
from weakref import ref

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPainter, QPainterPathStroker

from project_core.paths import resolve_artifact_ref
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.availability import frame_geometry
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryKind
from screen_selector.selector.persistence.source_material_identity import (
    SourceMaterialIdentityError, decode_source_material, read_verified_source_material,
)
from screen_selector.selector.project_io.graph_view import GRAPH_THUMBNAIL_PENDING
from screen_selector.selector.ui.canvas.geometry_qt_adapter import geometry_to_painter_path


def _digest(value):
    return str(value or "").removeprefix("sha256:")


def _frame_token(payload):
    if not payload:
        return ""
    ref = SourceFrameRef.from_dict(payload)
    return f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}"


def subject_source_row(item, rows):
    """Resolve one declaration, requiring every declared identity to agree.

    Authored geometry may address the Capture asset rather than the saved PNG;
    file SHA and normalized preview SHA are distinct identities on that row.
    Feature source UUID/ref/file SHA further constrain the same declaration.
    """
    props = item.properties or {}
    source = getattr(item, "source", {}) or {}
    material_ref = str(props.get("geometry_source_ref") or "")
    frame_ref = str(props.get("geometry_source_frame_ref") or "")
    digest = _digest(props.get("geometry_source_sha256") or props.get("geometry_source_revision"))
    feature_ref = str(source.get("source_image_ref") or "")
    feature_id = str(source.get("source_image_id") or "")
    feature_sha = _digest(source.get("source_image_sha256"))
    if not (material_ref or frame_ref or feature_ref or feature_id) or not (digest or feature_sha):
        return None
    matches = []
    for row in rows:
        refs = {str(row.get(key) or "") for key in ("path", "artifact_ref", "ref")}
        frame_payload = row.get("source_frame_ref")
        if not frame_payload and row.get("source_frame_origin"):
            # Save retains the old PNG for objects that address that material.
            # Its provenance is not an active mapping for a Capture frame.
            if not (feature_id or feature_ref or feature_sha or (material_ref and material_ref in refs)):
                continue
            frame_payload = row["source_frame_origin"]
        try:
            frame = _frame_token(frame_payload)
        except (ValueError, TypeError):
            continue
        if frame:
            refs.add(frame.rpartition(":")[0])
        hashes = {_digest(row.get("sha256")), _digest(row.get("preview_image_sha256"))}
        if ((material_ref and material_ref not in refs)
                or (frame_ref and frame_ref != frame)
                or (digest and digest not in hashes)
                or (feature_id and feature_id != row.get("id"))
                or (feature_ref and feature_ref != row.get("path"))
                or (feature_sha and feature_sha != _digest(row.get("sha256")))):
            continue
        matches.append(row)
    return matches[0] if len(matches) == 1 else None


def _decode_material(path, row):
    encoded = read_verified_source_material(path, file_sha256=row["sha256"])
    image = decode_source_material(encoded,
        image_identity_sha256=str(row.get("preview_image_sha256") or ""))
    size = row.get("size_px") or {}
    if size and (size.get("w"), size.get("h")) != (image.width(), image.height()):
        raise SourceMaterialIdentityError("Declared source dimensions changed")
    return image


def _publish_decoded(provider_ref, epoch, key, future):
    provider = provider_ref()
    if provider is None:
        return
    try:
        image = future.result()
    except Exception:
        image = None
    try:
        provider._decoded.emit(epoch, key, image)
    except RuntimeError:
        # The QObject owner was destroyed while a bounded decode was finishing.
        pass


class GraphNodeThumbnailProvider(QObject):
    """GUI-thread adapter with an LRU bounded by both image count and bytes."""

    thumbnail_nodes_ready = Signal(object)
    pending_retry_requested = Signal()
    _decoded = Signal(int, object, object)

    def __init__(self, main_window, *, parent=None, max_sources=4, max_bytes=64 * 1024 * 1024,
                 max_thumbnails=1024, max_thumbnail_bytes=32 * 1024 * 1024):
        super().__init__(parent)
        self.main_window = main_window
        self.max_sources = max(0, int(max_sources))
        self.max_bytes = max(0, int(max_bytes))
        self.max_thumbnails = max(0, int(max_thumbnails))
        self.max_thumbnail_bytes = max(0, int(max_thumbnail_bytes))
        self._sources = OrderedDict()
        self._cached_bytes = 0
        self._thumbnails = OrderedDict()
        self._thumbnail_bytes = 0
        self._document = None
        self._epoch = 0
        self._queue = OrderedDict()
        self._waiting = {}
        self._overflow = False
        self._failed = OrderedDict()
        self._active = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-thumbnail")
        self._decoded.connect(self._accept_decoded, Qt.ConnectionType.QueuedConnection)
        self.destroyed.connect(
            lambda _obj=None, executor=self._executor: executor.shutdown(wait=False, cancel_futures=True)
        )

    def invalidate(self):
        self.cancel_pending()
        self._epoch += 1
        self._sources.clear()
        self._thumbnails.clear()
        self._failed.clear()
        self._cached_bytes = 0
        self._thumbnail_bytes = 0
        self._document = None

    def cancel_pending(self):
        """Replace viewport demand without discarding verified source images.

        The one running native decode may finish; only requests submitted after
        this boundary can publish node readiness or run next. Pan/focus/layout
        transitions use this same boundary as hiding the graph.
        """
        self._queue.clear()
        self._waiting.clear()
        self._overflow = False

    def close(self):
        self.invalidate()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def __call__(self, node_id: str):
        """Return QImage, unavailable None, or GRAPH_THUMBNAIL_PENDING."""
        canvas = self.main_window.canvas_controller
        item = canvas.elements_cache.get(str(node_id))
        if item is None:
            item = canvas.features_cache.get(str(node_id))
        if item is None:
            return None
        manager = canvas.data_manager
        document = (id(manager), canvas._project_generation, manager.current_project_dir,
                    manager.current_artifact_root_rel)
        if document != self._document:
            self.invalidate()
            self._document = document
        rows = manager.get_current_capture_context().get("source_images", [])
        row = subject_source_row(item, rows)
        if row is None:
            return None
        try:
            path, material_key = self._material_key(row, manager.current_project_dir)
            geometry = frame_geometry(item)
            point = getattr(item, "point", None)
            point_key = (point.x, point.y, str(getattr(point.space, "value", point.space))) if point is not None else None
            key = (material_key, geometry, point_key)
            cached = self._thumbnails.get(key)
            if cached is not None:
                self._thumbnails.move_to_end(key)
                return QImage(cached)
            image = self._source_image(row, path, material_key, str(node_id))
            if image is GRAPH_THUMBNAIL_PENDING or image is None:
                return image
            if geometry is not None:
                if (geometry.coordinate_space != "screenshot_raw_px"
                        or (geometry.source_size is not None
                            and geometry.source_size != (image.width(), image.height()))
                        or (geometry.source_revision and _digest(geometry.source_revision) not in
                            {_digest(row.get("sha256")), _digest(row.get("preview_image_sha256"))})):
                    return None
                return self._cache_thumbnail(key, _geometry_crop(image, geometry))
            if (point is not None and point_key[2] == "screenshot_raw_px"
                    and 0 <= point.x < image.width() and 0 <= point.y < image.height()):
                return self._cache_thumbnail(key, image.copy(int(point.x), int(point.y), 1, 1))
        except (OSError, ValueError, TypeError, RuntimeError, KeyError):
            # Missing, stale, ambiguous or invalid sources have no thumbnail.
            # In particular there is no fallback to the current Canvas pixels.
            return None
        return None

    @staticmethod
    def _material_key(row, project_dir):
        if not project_dir:
            raise SourceMaterialIdentityError("Source project is unavailable")
        path = resolve_artifact_ref(project_dir, row["path"], require_exists=True)
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
               json.dumps(row, sort_keys=True, separators=(",", ":")))
        return path, key

    def _cache_thumbnail(self, key, image):
        if image is None or image.isNull():
            return None
        cost = image.sizeInBytes()
        if self.max_thumbnails and cost <= self.max_thumbnail_bytes:
            while self._thumbnails and (len(self._thumbnails) >= self.max_thumbnails
                                       or self._thumbnail_bytes + cost > self.max_thumbnail_bytes):
                _, discarded = self._thumbnails.popitem(last=False)
                self._thumbnail_bytes -= discarded.sizeInBytes()
            self._thumbnails[key] = QImage(image)
            self._thumbnail_bytes += cost
        return image

    def _source_image(self, row, path, key, node_id):
        cached = self._sources.get(key)
        if cached is not None:
            self._sources.move_to_end(key)
            return cached
        if key in self._failed:
            return None
        if self._active != (self._epoch, key) and key not in self._queue:
            # Do not evict admitted jobs and announce them as ready: a visible
            # node would immediately retry and evict another job indefinitely.
            # Remember only capacity demand. Real completion asks the view to
            # retry its current pending entries, retaining all ready thumbnails.
            if len(self._queue) >= 24:
                self._overflow = True
                return GRAPH_THUMBNAIL_PENDING
            self._queue[key] = (path, deepcopy(row))
        waiting = self._waiting.setdefault(key, set())
        if node_id not in waiting and len(waiting) >= 192:
            self._overflow = True
            return GRAPH_THUMBNAIL_PENDING
        waiting.add(node_id)
        self._start_next()
        return GRAPH_THUMBNAIL_PENDING

    def _start_next(self):
        if self._active is not None or not self._queue:
            return
        key, (path, row) = self._queue.popitem(last=False)
        self._active = (self._epoch, key)
        future = self._executor.submit(_decode_material, path, row)
        future.add_done_callback(partial(_publish_decoded, ref(self), self._epoch, key))

    @Slot(int, object, object)
    def _accept_decoded(self, epoch, key, image):
        self._active = None
        if epoch != self._epoch:
            self._start_next()
            return
        nodes = self._waiting.pop(key, set())
        if image is None or not self._cache_image(key, image):
            self._failed[key] = None
            while len(self._failed) > 128:
                self._failed.popitem(last=False)
        retry_pending = self._overflow
        self._overflow = False
        # Reserve the next admitted job before capacity notifications can
        # synchronously feed new viewport requests back into the provider.
        self._start_next()
        self.thumbnail_nodes_ready.emit(list(nodes))
        if retry_pending:
            self.pending_retry_requested.emit()

    def _cache_image(self, key, image):
        cost = image.sizeInBytes()
        if self.max_sources and cost <= self.max_bytes:
            while self._sources and (len(self._sources) >= self.max_sources
                                     or self._cached_bytes + cost > self.max_bytes):
                _, discarded = self._sources.popitem(last=False)
                self._cached_bytes -= discarded.sizeInBytes()
            self._sources[key] = image
            self._cached_bytes += cost
            return True
        return False


def _geometry_crop(image, geometry):
    bounds = geometry.bounds
    if geometry.kind != GeometryKind.POLYLINE and (bounds.width <= 0 or bounds.height <= 0):
        return None
    x, y = max(0, floor(bounds.left)), max(0, floor(bounds.top))
    right = min(image.width(), max(x + 1, ceil(bounds.right)))
    bottom = min(image.height(), max(y + 1, ceil(bounds.bottom)))
    if right <= x or bottom <= y or bounds.right < 0 or bounds.bottom < 0:
        return None
    crop = image.copy(x, y, right - x, bottom - y)
    # Clip through the same GeometryV1 Qt adapter as Canvas. Native path drawing
    # avoids a Python point-in-polygon loop for every thumbnail pixel.
    if crop.width() > 220 or crop.height() > 70:
        crop = crop.scaled(220, 70, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    if geometry.kind != GeometryKind.RECT:
        sx, sy = crop.width() / (right - x), crop.height() / (bottom - y)
        local = geometry.transformed_to_bounds(GeometryBounds(
            (bounds.left - x) * sx, (bounds.top - y) * sy,
            (bounds.right - x) * sx, (bounds.bottom - y) * sy))
        path = geometry_to_painter_path(local)
        if local.kind == GeometryKind.POLYLINE and not local.closed:
            stroke = QPainterPathStroker()
            stroke.setWidth(1.0)
            path = stroke.createStroke(path)
        masked = QImage(crop.size(), QImage.Format.Format_RGBA8888)
        masked.fill(Qt.GlobalColor.transparent)
        painter = QPainter(masked)
        try:
            painter.setClipPath(path)
            painter.drawImage(0, 0, crop)
        finally:
            painter.end()
        crop = masked
    return crop
