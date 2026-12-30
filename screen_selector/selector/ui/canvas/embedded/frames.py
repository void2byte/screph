"""Pictures of project frames for the small Canvases: read once, off the GUI thread, shared by all views."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
import logging
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, QPixmap

from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.persistence.source_material_identity import (
    image_identity, normalize_source_preview_image)
from ui_common.worker_result import WorkerResult

logger = logging.getLogger(__name__)
KEPT_BYTES = 64 * 1024 * 1024  # of pictures which no view shows now or has shown long ago


@dataclass(frozen=True)
class SharedImageSource(CanvasImageSource):
    """A source whose picture is already on the GUI side: every view draws the same pixels."""

    pixmap: QPixmap | None = None

    def to_pixmap(self) -> QPixmap:
        return self.pixmap if self.pixmap is not None else super().to_pixmap()


@dataclass(frozen=True)
class _Pixels:
    image: QImage
    pixmap: QPixmap
    digest: str

    @property
    def size(self) -> int:
        return 2 * self.image.sizeInBytes()


class _Read(QRunnable):
    def __init__(self, key: str, source: QImage | Path, deliver) -> None:
        super().__init__()
        self._key, self._source, self._result = key, source, WorkerResult(deliver)

    def run(self) -> None:
        try:
            read = QImage(str(self._source)) if isinstance(self._source, Path) else self._source
            opaque = not read.hasAlphaChannel()
            image = normalize_source_preview_image(read)
            drawn = image.convertToFormat(
                QImage.Format.Format_RGB32 if opaque else QImage.Format.Format_ARGB32_Premultiplied)
            self._result.deliver(self._key, image, drawn, image_identity(image))
        except Exception as error:  # the view says it in its place
            logger.warning("embedded_canvas.frame_not_read frame=%s", self._key, exc_info=True)
            self._result.deliver(self._key, None, None, str(error))


class EmbeddedFrames(QObject):
    """Frames by their address on the source, so that an edit of the timeline does not lose them."""

    changed = Signal(str)  # an address: its picture is here, or it cannot be shown

    def __init__(self, window) -> None:
        super().__init__(window)
        self._window = window
        self._pixels: OrderedDict[str, _Pixels] = OrderedDict()
        self._reading: set[str] = set()
        self._waiting: dict[int, str] = {}  # the frame on the timeline whose picture Capture is preparing
        self._problems: dict[str, str] = {}
        self._model = window.screen_capture_widget.controller.model
        self._manager = self._model.frame_manager
        self._manager.storage_frame_ready.connect(self._prepared)
        self._model.external_frame_ready.connect(self._prepared)

    def problem(self, address: str) -> str:
        return self._problems.get(address, "")

    def number(self, address: str) -> int | None:
        """Zero-based place on the timeline: under the playhead, otherwise the first one."""
        reference = parse_source_frame_ref(address)
        if reference is None:
            return None
        try:
            placed = [row.timeline_frame_index
                      for row in self._manager.timeline_mapping_service().project_source_ref(reference)]
        except (LookupError, ValueError):
            return None
        current = self._manager.current_frame
        return current if current in placed else min(placed, default=None)

    def source(self, address: str, digest: str = "") -> SharedImageSource | None:
        """The picture with the identity it has now; without one it is being read, see ``changed``.

        ``digest`` names an image outside of the timeline: the main Canvas has to show it at the first look.
        """
        shown = self._window.canvas_controller.image_source
        if shown is not None and (address and shown.frame_ref == address or not address and digest and
                                  shown.context.source_image_sha256.removeprefix("sha256:") == digest):
            pixels = self._keep(address or digest, _Pixels(
                shown.image, self._window.canvas_controller.base_pixmap,
                shown.context.source_image_sha256.removeprefix("sha256:")))
            return SharedImageSource(pixels.image, shown.context, shown.source_ref, shown.frame_ref,
                                     pixmap=pixels.pixmap)
        if (pixels := self._pixels.get(address or digest)) is not None:
            self._pixels.move_to_end(address or digest)
            return self._bound(address, pixels)
        if address:
            self._read(address)
        else:
            self._problems[address] = self.tr("Откройте это изображение на Canvas, чтобы увидеть его здесь.")
        return None

    def forget_problems(self) -> None:
        self._problems.clear()

    def clear(self) -> None:
        self._pixels.clear()
        self._waiting.clear()
        self._problems.clear()

    # -- reading

    def _read(self, address: str) -> None:
        if address in self._reading:
            return
        number = self.number(address)
        if number is None:
            self._fail(address, self.tr("Этого кадра нет на таймлайне открытого проекта."))
            return
        try:
            picture = self._manager.get_timeline_preview_source(number)
        except (LookupError, OSError, ValueError) as error:
            self._fail(address, str(error))
            return
        if picture is None:  # Capture is still writing or decoding it
            self._waiting[number] = address
            if self._manager.has_video_external_source():
                self._model.request_timeline_thumbnail_frame(number)
            return
        self._reading.add(address)
        # Detached before another thread reads it.
        QThreadPool.globalInstance().start(_Read(
            address, picture if isinstance(picture, Path) else picture.copy(), self._finish))

    @Slot(int)
    def _prepared(self, number: int) -> None:
        if (address := self._waiting.pop(int(number), None)) is not None:
            self._read(address)

    @Slot(object)
    def _finish(self, values) -> None:
        address, image, drawn, digest = values
        self._reading.discard(address)
        if image is None:
            self._fail(address, digest)
            return
        self._keep(address, _Pixels(image, QPixmap.fromImage(drawn), digest))
        self._problems.pop(address, None)
        self.changed.emit(address)

    def _fail(self, address: str, reason: str) -> None:
        self._problems[address] = reason
        self.changed.emit(address)

    def _keep(self, key: str, pixels: _Pixels) -> _Pixels:
        self._pixels[key] = pixels
        self._pixels.move_to_end(key)
        while len(self._pixels) > 1 and sum(row.size for row in self._pixels.values()) > KEPT_BYTES:
            self._pixels.popitem(last=False)
        return pixels

    def _bound(self, address: str, pixels: _Pixels) -> SharedImageSource:
        """As the preview of the main Canvas: what is drawn here belongs to this frame of the timeline."""
        number = self.number(address)
        metadata: dict = {}
        frame: Mapping = {}
        if number is not None:
            manager = self._manager
            frame = {"timeline_id": manager.timeline_id, "timeline_revision": manager.timeline_revision,
                     "frame_index": number, "source_ref": address.rpartition(":")[0], "frame_ref": address}
            metadata = {**manager.get_frame_metadata(number), "preview_timeline_context": frame,
                        "capture_timeline_placement":
                            manager.timeline_mapping_service().resolve_placement(number).to_dict()}
        context = self._window.canvas_controller.data_manager.build_capture_context(
            base_image=pixels.image, prepared_image_digest=pixels.digest, capture_metadata=metadata)
        if frame:
            context = {**context, "preview_timeline_context": frame}
        return SharedImageSource(pixels.image, CanvasImageContext.from_capture_context(context),
                                 address.rpartition(":")[0], address, pixmap=pixels.pixmap)


__all__ = ["EmbeddedFrames", "SharedImageSource"]
