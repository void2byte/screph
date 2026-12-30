"""Freeze the canonical Canvas frame for an explicitly requested consumer.

The pixel-source resolver owns raster semantics. This port creates an owned
RGBA buffer and a revision; it does not capture a screen, navigate or save files.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import secrets

from PySide6.QtGui import QImage

from utils.qt_threading import require_qt_gui_thread
from .presentations.pixel_source_resolver import CanvasPixelLayer


MAX_FRAME_PIXELS = 24_000_000


@dataclass(frozen=True)
class CanvasFrameSnapshot:
    width: int
    height: int
    rgba: bytes = field(repr=False)
    provenance: dict


class CanvasFrameSource:
    def __init__(self, canvas: object):
        self.canvas = canvas
        self._identity = secrets.token_hex(16)

    def _resolve(self):
        if not require_qt_gui_thread("canvas.frame_snapshot"):
            raise RuntimeError("canvas.frame_snapshot_requires_gui_thread")
        resolver = getattr(self.canvas, "canvas_pixel_source_resolver", None)
        if resolver is None:
            raise ValueError("canvas.frame_source_unavailable")
        resolution = resolver.resolve(CanvasPixelLayer.RAW, require_canvas_mapping=True)
        if not resolution.available:
            raise ValueError("canvas.frame_source_unavailable")
        image = resolution.source.image
        if image is None or image.isNull():
            raise ValueError("canvas.frame_source_unavailable")
        if image.width() * image.height() > MAX_FRAME_PIXELS:
            raise ValueError("canvas.frame_pixel_limit")
        token = asdict(resolution.input_token)
        token["layer"] = str(token["layer"])
        return image, token, self._revision(image, token)

    def _revision(self, image, token):
        identity = {
            "owner": self._identity, "source_ref": token["source_ref"],
            "frame_ref": token["frame_ref"], "source_revision": token["source_revision"],
            "image_key": image.cacheKey(),
        }
        return sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _frame(self, token) -> str:
        """Names the frame itself: it stays the same after the person has left it and come back. Empty when unknown."""
        pixels = str(getattr(getattr(self.canvas, "image_context", None), "source_image_sha256", "") or "")
        identity = (self._identity, token["source_ref"], token["frame_ref"], pixels)
        return sha256(json.dumps(identity).encode()).hexdigest() if pixels else ""

    def freeze(self) -> CanvasFrameSnapshot:
        image, token, revision = self._resolve()
        # RGBA8888 rows have no padding beyond width * 4. Copy into immutable
        # bytes while still on the owner thread; encoding belongs to the worker.
        rgba_image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        rgba = bytes(rgba_image.constBits())
        return CanvasFrameSnapshot(
            rgba_image.width(), rgba_image.height(), rgba,
            {"kind": "canvas", "revision": revision, "frame": self._frame(token), "pixel_input": token,
             "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        )

    def require_current(self, provenance: dict) -> None:
        _image, token, revision = self._resolve()
        if provenance.get("kind") == "canvas":
            if provenance.get("revision") == revision:
                return
            # Shown again after another frame. Pixels edited in place keep the publication and are another matter.
            shown_again = dict(provenance.get("pixel_input") or {}).get("source_revision") != token["source_revision"]
            if shown_again and provenance.get("frame") and provenance["frame"] == self._frame(token):
                return
        raise ValueError("canvas.frame_changed")

    def after_project_save(self, provenance: dict) -> dict:
        """Accept only a reference remap after the caller's successful save.

        Publication relocates source_ref into the project. Reconstruct the old
        revision with that one field: owner, frame, source generation and QImage
        identity must still match. Equal pixels from a replaced source do not.
        Ordinary require_current remains strict outside this receipt boundary.
        """
        image, token, revision = self._resolve()
        previous = dict(provenance.get("pixel_input") or {})
        previous_token = {**token, "source_ref": previous.get("source_ref", "")}
        if (provenance.get("kind") != "canvas"
                or provenance.get("revision") != self._revision(image, previous_token)):
            raise ValueError("canvas.frame_changed")
        return {**provenance, "revision": revision, "frame": self._frame(token), "pixel_input": token}
