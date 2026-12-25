"""One bounded decoder for raster files and exact image views, without Qt."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
import hashlib
from pathlib import Path, PurePosixPath
import struct
from threading import RLock

import cv2
import numpy as np

from project_core.storage import ArtifactStore
from project_core.serialization import parse_canonical_json_bytes
from .contracts import (
    ImageView,
    MAX_DEPTH,
    MAX_DESCRIPTOR_BYTES,
    MAX_ENCODED_BYTES,
    MAX_PIXELS,
    SUFFIX,
    digest_value,
)


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def rgba_digest(image: np.ndarray) -> str:
    return sha256(struct.pack(">II", image.shape[1], image.shape[0]) + image.tobytes())


def is_image_view(path: str | Path) -> bool:
    return str(path).endswith(SUFFIX)


def to_rgba(image: np.ndarray) -> np.ndarray:
    if image.dtype != np.uint8:
        raise ValueError("Image views require 8-bit image pixels")
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2RGBA)
    if image.ndim == 3 and image.shape[2] in (3, 4):
        return cv2.cvtColor(
            image, cv2.COLOR_BGR2RGBA if image.shape[2] == 3 else cv2.COLOR_BGRA2RGBA
        )
    raise ValueError("Unsupported image pixel layout")


def decode_image(data: bytes) -> np.ndarray:
    if len(data) > MAX_ENCODED_BYTES:
        raise ValueError("Encoded image exceeds the size limit")
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        if width * height > MAX_PIXELS:
            raise ValueError("Image exceeds the pixel limit")
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or not image.size or image.shape[0] * image.shape[1] > MAX_PIXELS:
        raise ValueError("Image is unreadable or exceeds the pixel limit")
    return image


def render_view(
    view: ImageView, source: np.ndarray, alpha: np.ndarray | None
) -> np.ndarray:
    x, y, w, h = view.window_px
    if x + w > source.shape[1] or y + h > source.shape[0]:
        raise ValueError("Image view extends outside its frozen source")
    result = source[y : y + h, x : x + w].copy()
    if view.color_mode == "rgb":
        result[:, :, 3] = 255
    elif view.color_mode == "grayscale":
        gray = cv2.cvtColor(result[:, :, :3], cv2.COLOR_RGB2GRAY)
        result[:, :, :3] = gray[:, :, None]
    if alpha is not None:
        if alpha.shape[:2] != (h, w):
            raise ValueError("Image-view mask size does not match its window")
        # Mask dependencies are lossless grayscale rasters; use intensity,
        # never the opaque alpha synthesized by an image decoder.
        if not np.array_equal(alpha[:, :, 0], alpha[:, :, 1]) or not np.array_equal(
            alpha[:, :, 0], alpha[:, :, 2]
        ):
            raise ValueError("Image-view alpha dependency must be a grayscale mask")
        result[:, :, 3] = alpha[:, :, 0]
    return result


class ImageArtifactReader:
    """Cache decoded rasters by file identity; inspect view dependencies on every read.

    Integrity-sensitive imports pass verify=True, which rehashes every dependency.
    Copies are returned so consumers cannot modify cached pixels.
    """

    def __init__(self, cache_bytes: int = 64 * 1024 * 1024) -> None:
        self.cache_bytes = max(0, cache_bytes)
        self._cache: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._bytes = 0
        self._lock = RLock()

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._bytes = 0

    def _read(
        self, path: Path, expected: str, verify: bool, stack: tuple[Path, ...],
        *, project_files=None, project_ref: str | None = None,
    ) -> np.ndarray:
        if project_files is not None:
            from project_core.paths import validate_artifact_ref
            validate_artifact_ref(project_ref)
            selected = Path(project_files.resolve_project_ref(project_ref))
            if selected != path:
                raise ValueError("Image file does not match the selected project reference")
        elif project_ref is not None:
            raise ValueError("A project reference requires its file view")
        # The storage facade rejects traversal and symlinks/reparse points.
        store = ArtifactStore(path.absolute().parent)
        path = store.resolve_ref(path.name)
        if path in stack or len(stack) >= MAX_DEPTH:
            raise ValueError("Cyclic or excessively deep image view")
        if expected:
            digest_value(expected)
        logical_path = Path(project_ref) if project_files is not None else path
        if is_image_view(logical_path):
            data = store.read_bytes(path.name, max_bytes=MAX_DESCRIPTOR_BYTES)
            actual = sha256(data)
            if expected and actual != expected:
                raise ValueError(f"Image reference SHA-256 mismatch: {path.name}")
            if logical_path.name != actual.removeprefix("sha256:") + SUFFIX:
                raise ValueError("Image-view filename does not match its content")
            view = ImageView.from_dict(
                parse_canonical_json_bytes(data, max_bytes=MAX_DESCRIPTOR_BYTES)
            )
            stack = (*stack, path)

            def read_dependency(dependency):
                if project_files is None:
                    return self._read(path.parent / dependency.file, dependency.sha256, verify, stack)
                dependency_ref = (PurePosixPath(project_ref).parent / dependency.file).as_posix()
                dependency_path = Path(project_files.resolve_project_ref(dependency_ref))
                return self._read(dependency_path, dependency.sha256, verify, stack,
                                  project_files=project_files, project_ref=dependency_ref)

            source = read_dependency(view.source)
            x, y, w, h = view.window_px
            if x + w > source.shape[1] or y + h > source.shape[0]:
                raise ValueError("Image view extends outside its frozen source")
            # Crop before channel conversion/copying: a small preview must not
            # allocate another full-size frame on every hover.
            source = to_rgba(source[y : y + h, x : x + w])
            alpha = (
                to_rgba(
                    read_dependency(view.alpha)
                )
                if view.alpha
                else None
            )
            result = render_view(replace(view, window_px=(0, 0, w, h)), source, alpha)
            if rgba_digest(result) != view.rgba_sha256:
                raise ValueError(
                    "Reconstructed image pixels do not match their saved SHA-256"
                )
            return cv2.cvtColor(result, cv2.COLOR_RGBA2BGRA)
        info = path.stat()
        key = (str(path), info.st_size, info.st_mtime_ns, info.st_ctime_ns, expected)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and not verify:
                self._cache.move_to_end(key)
                return cached
        data = store.read_bytes(path.name, max_bytes=MAX_ENCODED_BYTES)
        if expected and sha256(data) != expected:
            raise ValueError(f"Image dependency SHA-256 mismatch: {path.name}")
        if cached is not None:
            return cached
        result = decode_image(data)
        if result.nbytes <= self.cache_bytes:
            frozen = result.copy()
            frozen.flags.writeable = False
            with self._lock:
                # Concurrent previews may have populated this key meanwhile.
                previous = self._cache.pop(key, None)
                if previous is not None:
                    self._bytes -= previous.nbytes
                self._cache[key] = frozen
                self._bytes += frozen.nbytes
                while self._bytes > self.cache_bytes or len(self._cache) > 64:
                    self._bytes -= self._cache.popitem(last=False)[1].nbytes
        return result

    def read(
        self, path: str | Path, *, expected_sha256: str = "", verify: bool = False,
        project_files=None, project_ref: str | None = None,
    ) -> np.ndarray:
        return self._read(Path(path), expected_sha256, verify, (),
                          project_files=project_files, project_ref=project_ref).copy()

    def rgba(
        self, path: str | Path, *, expected_sha256: str = "", verify: bool = False
    ) -> np.ndarray:
        return to_rgba(self._read(Path(path), expected_sha256, verify, ()))


image_reader = ImageArtifactReader()


def read_cv_image(path: str | Path, flags: int = cv2.IMREAD_UNCHANGED) -> np.ndarray:
    image = image_reader.read(path)
    if flags == cv2.IMREAD_UNCHANGED:
        return image
    if flags == cv2.IMREAD_COLOR:
        return cv2.cvtColor(to_rgba(image), cv2.COLOR_RGBA2BGR)
    if flags == cv2.IMREAD_GRAYSCALE:
        return cv2.cvtColor(to_rgba(image), cv2.COLOR_RGBA2GRAY)
    raise ValueError("Unsupported image-artifact decode flags")
