"""Prepare exact project pixels without publishing a Canvas source."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImageReader

from project_core.paths import resolve_project_artifact_root
from project_core.storage import ArtifactReader
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.image_artifacts.contracts import MAX_ENCODED_BYTES, MAX_PIXELS
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource


@dataclass(frozen=True)
class PreparedCanvasImage:
    source: CanvasImageSource | None
    image_context: CanvasImageContext
    capture_context: dict


class ProjectCanvasImageLoader:
    """Read-only image materialization; QPixmap/view installation is a later phase."""

    @staticmethod
    def resolve_series_image_path(project_dir: str, image_path: str) -> str:
        if not image_path:
            return image_path
        try:
            normalized = os.path.normpath(image_path)
        except Exception:
            normalized = image_path

        if os.path.isabs(normalized) and os.path.exists(normalized):
            return normalized

        rel_candidate = None
        if not os.path.isabs(normalized):
            rel_candidate = os.path.normpath(os.path.join(project_dir, normalized))
            if os.path.exists(rel_candidate):
                return rel_candidate
        return rel_candidate or normalized

    @staticmethod
    def prepare_base_image(read_result) -> PreparedCanvasImage:
        context = dict(read_result.capture_context)
        reference = read_result.base_screenshot_rel_path
        if not reference:
            image_context = CanvasImageContext.from_capture_context(context)
            return PreparedCanvasImage(None, image_context, context)
        folder = Path(read_result.project_dir)
        inside = reference.removeprefix(f"{read_result.artifact_root_rel}/")
        if inside != reference:
            folder = resolve_project_artifact_root(
                folder, read_result.artifact_root_rel, require_exists=True)
        data = ArtifactReader(folder).read_bytes(inside, max_bytes=MAX_ENCODED_BYTES)
        digest = hashlib.sha256(data).hexdigest()
        expected = str(context.get("source_image_hash") or "").removeprefix("sha256:")
        if expected and expected != digest:
            raise ValueError("project_source_image_checksum_mismatch")
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer)
        size = reader.size()
        if not size.isValid() or size.width() * size.height() > MAX_PIXELS:
            raise ValueError("project_source_image_size_invalid")
        image = reader.read()
        if image.isNull():
            raise ValueError("project_source_image_decode_failed")
        context["source_image_ref"] = reference
        context["source_image_hash"] = digest
        image_context = CanvasImageContext.from_image_size(
            width=image.width(), height=image.height(), capture_context=context,
        )
        # Capture persists a placement. A playhead number is never a source identity.
        frame_ref = ""
        if "capture_timeline_placement" in context:
            placement = context["capture_timeline_placement"]
            if not isinstance(placement, dict) or not isinstance(placement.get("source_frame_ref"), dict):
                raise ValueError("project_capture_placement_invalid")
            ref = SourceFrameRef.from_dict(placement["source_frame_ref"])
            if ref.source_frame_ordinal is not None:
                frame_ref = f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}"
        source = CanvasImageSource.from_qimage(image, context=image_context, frame_ref=frame_ref)
        return PreparedCanvasImage(source, image_context, context)
