"""Source icon caches and cancellable background thumbnail decoding."""

from __future__ import annotations

import logging
from collections import OrderedDict
from pathlib import Path
from queue import Full, Queue
from threading import Event
from typing import Callable
from PySide6.QtCore import QFileInfo, QRunnable, QSize, Qt
from PySide6.QtGui import QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import QFileIconProvider
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SUPPORTED_IMAGE_SUFFIXES,
    MediaSourceSpec,
)


logger = logging.getLogger(__name__)


MEDIA_PICKER_ICON_SIZE = QSize(96, 96)


MEDIA_PICKER_ICON_CACHE_LIMIT = 256


class MediaSourceIconProvider(QFileIconProvider):
    def __init__(self, icon_size: QSize = MEDIA_PICKER_ICON_SIZE) -> None:
        super().__init__()
        self._icon_size = QSize(icon_size)
        self._icon_cache: OrderedDict[str, QIcon] = OrderedDict()
        self._image_cache: OrderedDict[str, QImage] = OrderedDict()
        self._default_icons_cache: dict[str, QIcon] = {}

    def cache_key_for_spec(self, spec: MediaSourceSpec) -> str:
        prefix = f"{spec.path}|{spec.kind}|recursive={spec.recursive}"
        try:
            stat = Path(spec.path).stat()
        except OSError:
            return f"{prefix}|unknown"
        return f"{prefix}|{stat.st_mtime_ns}|{stat.st_size}"

    def default_icon_for_spec(self, spec: MediaSourceSpec) -> QIcon:
        kind = spec.kind
        if kind not in self._default_icons_cache:
            if kind == SOURCE_KIND_IMAGE_FOLDER:
                self._default_icons_cache[kind] = self.icon(QFileIconProvider.IconType.Folder)
            else:
                self._default_icons_cache[kind] = self.icon(QFileIconProvider.IconType.File)
        return self._default_icons_cache[kind]

    def icon_for_spec(self, spec: MediaSourceSpec) -> QIcon:
        preview_path = self._preview_path_for_spec(spec)
        if preview_path:
            icon = self._image_thumbnail_icon(QFileInfo(str(preview_path)))
            if icon is not None and not icon.isNull():
                return icon
        return self.default_icon_for_spec(spec)

    def icon(self, info_or_type):  # noqa: D401 - Qt overload.
        if isinstance(info_or_type, QFileInfo) and info_or_type.isFile():
            suffix = f".{info_or_type.suffix().lower()}"
            if suffix in SUPPORTED_IMAGE_SUFFIXES:
                icon = self._image_thumbnail_icon(info_or_type)
                if icon is not None and not icon.isNull():
                    return icon
        return super().icon(info_or_type)

    def _image_thumbnail_icon(self, file_info: QFileInfo) -> QIcon | None:
        cache_key = (
            f"{file_info.absoluteFilePath()}|"
            f"{file_info.lastModified().toMSecsSinceEpoch()}|"
            f"{file_info.size()}"
        )
        cached = self._icon_cache.get(cache_key)
        if cached is not None:
            self._icon_cache.move_to_end(cache_key)
            return cached

        reader = QImageReader(file_info.absoluteFilePath())
        reader.setAutoTransform(True)
        source_size = reader.size()
        if source_size.isValid():
            scaled_size = QSize(source_size)
            scaled_size.scale(
                self._icon_size,
                Qt.AspectRatioMode.KeepAspectRatio,
            )
            reader.setScaledSize(scaled_size)
        image = reader.read()
        if image.isNull():
            return None

        thumbnail = QPixmap(self._icon_size)
        thumbnail.fill(Qt.GlobalColor.transparent)
        content = QPixmap.fromImage(image).scaled(
            self._icon_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter = QPainter(thumbnail)
        painter.drawPixmap(
            (self._icon_size.width() - content.width()) // 2,
            (self._icon_size.height() - content.height()) // 2,
            content,
        )
        painter.end()

        icon = QIcon(thumbnail)
        self._icon_cache[cache_key] = icon
        self.set_cached_image(cache_key, image)
        while len(self._icon_cache) > MEDIA_PICKER_ICON_CACHE_LIMIT:
            self._icon_cache.popitem(last=False)
        return icon

    def set_cached_image(self, key: str, image: QImage) -> None:
        self._image_cache[key] = image
        while len(self._image_cache) > MEDIA_PICKER_ICON_CACHE_LIMIT:
            self._image_cache.popitem(last=False)

    def get_cached_image(self, key: str) -> QImage | None:
        cached = self._image_cache.get(key)
        if cached is not None:
            self._image_cache.move_to_end(key)
        return cached

    def set_cached_icon(self, key: str, icon: QIcon) -> None:
        self._icon_cache[key] = icon
        while len(self._icon_cache) > MEDIA_PICKER_ICON_CACHE_LIMIT:
            self._icon_cache.popitem(last=False)

    @staticmethod
    def _preview_path_for_spec(spec: MediaSourceSpec) -> Path | None:
        return ThumbnailRunnable._preview_path_for_spec(spec)


class ThumbnailRunnable(QRunnable):
    def __init__(
        self,
        row_id: int,
        spec: MediaSourceSpec,
        key: str,
        results: Queue,
        cancelled: Event,
        closed: Event,
    ) -> None:
        super().__init__()
        self._row_id = row_id
        self._spec = spec
        self._key = key
        self._results = results
        self._cancelled = cancelled
        self._closed = closed

    def _is_cancelled(self) -> bool:
        return self._cancelled.is_set() or self._closed.is_set()

    def run(self) -> None:
        if self._is_cancelled():
            return
        try:
            preview_path = self._preview_path_for_spec(
                self._spec, cancelled=self._is_cancelled
            )
            if preview_path is None or self._is_cancelled():
                return
            reader = QImageReader(str(preview_path))
            reader.setAutoTransform(True)
            source_size = reader.size()
            if source_size.isValid():
                scaled_size = QSize(source_size)
                scaled_size.scale(
                    MEDIA_PICKER_ICON_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                )
                reader.setScaledSize(scaled_size)

            image = reader.read()
            if image.isNull():
                return
            while not self._is_cancelled():
                try:
                    self._results.put((self._row_id, self._key, image), timeout=0.1)
                    return
                except Full:
                    continue
        except Exception:
            logger.debug("Could not load source thumbnail: %s", self._spec.path, exc_info=True)

    @staticmethod
    def _preview_path_for_spec(
        spec: MediaSourceSpec, *, cancelled: Callable[[], bool] | None = None
    ) -> Path | None:
        path = Path(spec.path)
        if spec.kind == SOURCE_KIND_IMAGE_FILE and path.is_file():
            return path
        if spec.kind != SOURCE_KIND_IMAGE_FOLDER or not path.is_dir():
            return None
        iterator = path.rglob("*") if spec.recursive else path.iterdir()
        try:
            for index, candidate in enumerate(iterator):
                if index >= 2000 or (cancelled is not None and cancelled()):
                    return None
                if (
                    candidate.is_file()
                    and candidate.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES
                ):
                    return candidate
        except OSError:
            return None
        return None
