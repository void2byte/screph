"""Images that a person chose, pasted or dropped, as objects of one message."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Callable
from uuid import uuid4

from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtGui import QImage

from feedback.draft import AttachedObject
from feedback.media_contract import (MAX_MEDIA, MAX_MEDIA_BYTES, MAX_PIXELS, MAX_SIDE, USER_IMAGE_KIND,
                                     USER_IMAGE_POLICY, USER_IMAGE_SCHEMA)
from ui_common.context_picker.contracts import Observation, Rect, TargetRef

from .media_io import MediaIO
from .media_jobs import StoreUserImage

OWNER = "user-image"


@dataclass(eq=False)
class _Request:
    source: str | QImage
    insert: Callable[[tuple[AttachedObject, ...]], object]
    # False once the message no longer needs this image: it was sent, cleared or changed.
    wanted: Callable[[], bool]
    replaces_file: bool = False
    observation_id: str = ""


class UserImages(QObject):
    """One image at a time is copied without its metadata, reduced and stored."""

    busy_changed = Signal(bool)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self._queue: deque[_Request] = deque()
        self._active: _Request | None = None
        self._cancelled = self._closed = False
        # The refused file and what was in the message then; it is tried again once that changes.
        self._refused_file = None
        self._io = MediaIO(self)
        self._io.finished.connect(self._stored)

    @property
    def busy(self) -> bool:
        return self._active is not None

    def add(self, sources, insert) -> None:
        self._enqueue([_Request(source, insert, lambda: True) for source in sources])

    def take_file(self, path: str, insert, wanted) -> None:
        """Move the single plain file of the draft among its objects."""
        if self._attempt(path) == self._refused_file or any(
                item.replaces_file and item.source == path
                for item in (self._active, *self._queue) if item is not None):
            return
        draft = self.workspace.draft
        self._enqueue([_Request(path, insert, lambda: draft.image_file_path == path and wanted(), True)])

    def cancel(self) -> None:
        self._queue.clear()
        self._cancelled = self._active is not None

    def close(self) -> None:
        self.cancel()
        self._closed = True
        self._io.close()

    def _enqueue(self, requests) -> None:
        if self._closed or not requests:
            return
        self._queue.extend(requests)
        if self._active is None:
            self._next()
            self.busy_changed.emit(self.busy)

    def _next(self) -> None:
        self._active, self._cancelled = None, False
        while self._queue and self._active is None:
            request = self._queue.popleft()
            draft = self.workspace.draft
            if not request.wanted():
                continue
            if self.workspace.free_places < 1 or len(draft.media) >= MAX_MEDIA:
                self._queue.clear()
                self._refuse(request, self.tr("Достигнут лимит вложений. Удалите объект или изображение."))
                return
            request.observation_id = uuid4().hex
            self._active = request
            if isinstance(request.source, QImage):
                self._decoded(request.source)
            else:
                from auth.chat.images import decode_image

                decode_image(request.source, self._decoded, bound=QSize(MAX_SIDE, MAX_SIDE))

    def _decoded(self, image) -> None:
        if self._closed:
            return
        if image is None or self._cancelled:
            self._finish(None)
            return
        media = self.workspace.draft.media
        # A large image leaves space for the next ones; the last place may take all of it.
        free = MAX_MEDIA - len(media)
        share = 1 if free == 1 else max(2, min(free, 1 + len(self._queue)))
        self._io.submit(0, StoreUserImage(
            image, self._active.observation_id,
            (MAX_PIXELS - sum(item.width * item.height for item in media)) // share,
            (MAX_MEDIA_BYTES - sum(item.byte_length for item in media)) // share))

    def _stored(self, _token, descriptor) -> None:
        if not self._closed:
            self._finish(descriptor)

    def _finish(self, descriptor) -> None:
        request = self._active
        if not self._cancelled and request.wanted():
            if descriptor is None:
                self._refuse(request, self.tr(
                    "Не удалось добавить изображение. Проверьте, что это PNG, JPG, GIF, WEBP или BMP, "
                    "и что в сообщении не слишком много изображений."))
            else:
                self._attach(request, descriptor)
        self._next()
        if not self.busy:
            self.busy_changed.emit(False)

    def _attach(self, request, descriptor) -> None:
        workspace, identity = self.workspace, request.observation_id
        observation = Observation(
            identity, TargetRef("visual", OWNER, "region:" + identity), OWNER,
            datetime.now(timezone.utc).isoformat(), self.tr("Изображение"),
            Rect(0, 0, descriptor.width, descriptor.height),
            json.dumps({"schema": USER_IMAGE_SCHEMA, "capture_kind": USER_IMAGE_KIND,
                        "privacy_policy": USER_IMAGE_POLICY}), level="visual")
        try:
            workspace.draft.add_observations((observation,), media=(descriptor,))
        except ValueError:
            self._refuse(request, self.tr("Достигнут лимит вложений. Удалите объект или изображение."))
            return
        request.insert((workspace.draft.attached(identity),))
        inserted = workspace._all_linked((identity,))
        if request.replaces_file:
            if inserted:
                workspace.draft.set_image_file_path("")
            else:  # The file stays in the message, so the image must not be there twice.
                workspace.draft.remove(identity)
                self._refused_file = self._attempt(request.source)

    def _attempt(self, path):
        draft = self.workspace.draft
        return path, len(draft.observations), len(draft.media)

    def _refuse(self, request, message) -> None:
        if request.replaces_file:
            self._refused_file = self._attempt(request.source)
        self.workspace.status_changed.emit(message)
