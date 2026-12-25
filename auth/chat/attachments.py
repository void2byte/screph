"""Images of the loaded conversation, fetched one at a time through the chat helper."""

from __future__ import annotations

from collections import OrderedDict, deque
from typing import Callable

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QImage

from .images import decode_image

THUMBNAIL_BOUND = QSize(640, 400)
MAX_CACHED_BYTES = 48 * 1024 * 1024


class AttachmentLoader(QObject):
    """Memory-only cache. A download starts only while no other chat request runs."""

    loaded = Signal(str, QImage)
    failed = Signal(str)

    def __init__(self, session):
        super().__init__(session)
        self._controller = controller = session.controller
        self._data: OrderedDict[str, bytes] = OrderedDict()
        self._thumbnails: dict[str, QImage] = {}
        self._queue: deque[str] = deque()
        self._active = ""
        self._generation = 0
        controller.attachment_loaded.connect(self._received)
        controller.error_occurred.connect(self._error)
        # Queued: a message that waited for the same moment goes first.
        session.busy_changed.connect(self._pump, Qt.ConnectionType.QueuedConnection)

    def thumbnail(self, url: str) -> QImage | None:
        return self._thumbnails.get(url)

    def request(self, url: str) -> None:
        if not url or url == self._active or url in self._queue:
            return
        if url in self._thumbnails:
            self.loaded.emit(url, self._thumbnails[url])
            return
        self._queue.append(url)
        self._pump()

    def open_full(self, url: str, slot: Callable[[QImage], None]) -> bool:
        """Decode the received bytes at full size; False means they are not held any more."""
        data = self._data.get(url)
        if data is None:
            return False
        decode_image(data, lambda image: slot(image) if image is not None else None)
        return True

    def clear(self) -> None:
        """A different recipient must not see images of the previous conversation."""
        self._generation += 1
        self._queue.clear()
        self._active = ""
        self._data.clear()
        self._thumbnails.clear()

    def _pump(self, *_args) -> None:
        if self._active or not self._queue or not self._controller.idle:
            return
        self._active = self._queue.popleft()
        self._controller.download_attachment(self._active)

    def _received(self, url: str, data: bytes) -> None:
        if url != self._active:
            return
        generation = self._generation

        def decoded(image) -> None:
            if generation != self._generation:
                return
            if image is None:
                self.failed.emit(url)
                return
            self._store(url, data, image)
            self.loaded.emit(url, image)

        self._active = ""
        decode_image(data, decoded, bound=THUMBNAIL_BOUND)

    def _store(self, url: str, data: bytes, thumbnail: QImage) -> None:
        self._data[url] = data
        self._thumbnails[url] = thumbnail
        while len(self._data) > 1 and sum(map(len, self._data.values())) > MAX_CACHED_BYTES:
            old, _ = self._data.popitem(last=False)
            self._thumbnails.pop(old, None)

    def _error(self, op: str, _payload: dict) -> None:
        if op != "attachment.download" or not self._active:
            return
        url, self._active = self._active, ""
        self.failed.emit(url)
