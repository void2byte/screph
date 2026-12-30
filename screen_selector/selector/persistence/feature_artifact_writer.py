from __future__ import annotations

import datetime
import logging
from typing import Any, Dict

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPolygonF

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.persistence.artifact_refs import (
    build_feature_artifact_layout,
)
from project_core.serialization import sha256_bytes
from project_core.storage import ArtifactRecord, ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    build_project_artifact_rel_path,
    qimage_to_png_bytes,
)
from screen_selector.selector.persistence.serializers import (
    feature_assets_from_feature_data,
    strip_feature_legacy_asset_fields,
)
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.selector.settings_access import (
    png_compression_level_to_qt_quality,
    selector_file_settings_for_canvas_controller,
)

logger = logging.getLogger(__name__)


def qimage_from_source(source) -> QImage | None:
    if source is None:
        return None
    try:
        if source.isNull():
            return None
        if isinstance(source, QImage):
            return QImage(source)
        if hasattr(source, "toImage"):
            image = source.toImage()
            return QImage(image) if not image.isNull() else None
    except Exception:
        return None
    return None


class FeatureArtifactWriter:
    """Writes bitmap artifacts for primitive image features."""

    _CROPPABLE_KINDS = {
        FeatureKind.REGION.value,
        FeatureKind.PATTERN.value,
        FeatureKind.REGION_GRID.value,
        FeatureKind.STATIC_DIFF.value,
    }

    def __init__(
        self,
        *,
        canvas_controller,
        artifact_dir_name: str = "",
        artifact_store: ArtifactStore | None = None,
        save_profile_payload: Dict[str, Any] | None = None,
        include_assets: bool = True,
        include_summary: bool = True,
        settings_context: str = "FeatureArtifactWriter",
        producer: str = "feature_artifact_writer",
        source_image: QImage | None = None,
    ) -> None:
        self.canvas_controller = canvas_controller
        self.artifact_dir_name = str(artifact_dir_name or "")
        self.artifact_store = artifact_store
        self.save_profile_payload = dict(save_profile_payload or {})
        self.include_assets = bool(include_assets)
        self.include_summary = bool(include_summary)
        self.settings_context = str(settings_context or "FeatureArtifactWriter")
        self.producer = str(producer or "feature_artifact_writer")
        self.source_image = QImage(source_image) if source_image is not None else None
        self.write_report = WriteReport.create()

    def write_projection(
        self,
        feature_obj: ImagePrimitiveFeature,
        feature_data: Dict[str, Any],
        *,
        source_image_hash: str = "",
    ) -> bool:
        if self.artifact_store is None:
            return False
        with self.artifact_store.pinned_batch():
            return self._write_projection(
                feature_obj, feature_data, source_image_hash=source_image_hash,
            )

    def _write_projection(
        self, feature_obj: ImagePrimitiveFeature, feature_data: Dict[str, Any], *,
        source_image_hash: str,
    ) -> bool:
        self.write_report = WriteReport.create()
        geometry = getattr(feature_obj, "geometry", None)
        if geometry is None or self.artifact_store is None:
            return False
        kind_value = self._kind_value(feature_obj)
        if kind_value not in self._CROPPABLE_KINDS:
            return False
        feature_output_profile = dict(
            self.save_profile_payload.get("feature_output_profile") or {}
        )
        include_summary = self.include_summary and bool(
            feature_output_profile.get("include_summary", True)
        )
        include_assets = self.include_assets and bool(
            feature_output_profile.get("include_assets", True)
        )
        if not include_summary:
            feature_data.pop("summary", None)
        if not include_assets:
            return False

        base_image = self._base_image()
        if base_image is None or base_image.isNull():
            self.write_report.warn(
                "feature_asset_source_image_missing",
                feature_id=str(getattr(feature_obj, "id", "") or ""),
                kind=kind_value,
            )
            return False

        try:
            crop_image, bbox_at_capture = self._crop_feature(base_image, geometry)
            if crop_image is None or crop_image.isNull():
                self.write_report.warn(
                    "feature_asset_crop_empty",
                    feature_id=str(getattr(feature_obj, "id", "") or ""),
                    kind=kind_value,
                    bbox=bbox_at_capture,
                )
                return False
            png_comp = selector_file_settings_for_canvas_controller(
                self.canvas_controller,
                context=self.settings_context,
            ).png_compression
            png_quality = png_compression_level_to_qt_quality(png_comp)
            layout = build_feature_artifact_layout(
                feature_id=str(getattr(feature_obj, "id", "") or ""),
                kind=kind_value,
            )
            asset_meta = dict(getattr(feature_obj, "asset_meta", {}) or {})
            generated_at = datetime.datetime.now(
                datetime.timezone.utc,
            ).isoformat()

            crop_record = self._write_image(
                layout.crop_ref,
                crop_image,
                png_quality=png_quality,
            )
            crop_ref = crop_record.artifact_ref
            feature_obj.asset_ref = crop_ref
            feature_data["asset_ref"] = crop_ref
            feature_data["asset_path"] = self._project_artifact_rel_path(crop_ref)
            self.write_report.add_artifact(
                "feature_asset",
                artifact_ref=crop_ref,
                path=feature_data["asset_path"],
                role="source_crop",
            )
            asset_meta["crop"] = self._asset_meta(
                crop_record,
                feature_data["asset_path"],
                role="source_crop",
                image=crop_image,
                source_image_hash=source_image_hash,
                bbox_at_capture=bbox_at_capture,
                generated_at=generated_at,
            )

            mask_image = build_feature_mask_image(
                geometry,
                crop_image.width(),
                crop_image.height(),
            )
            if mask_image is not None and not mask_image.isNull():
                mask_record = self._write_image(
                    layout.mask_ref,
                    mask_image,
                    png_quality=png_quality,
                )
                mask_ref = mask_record.artifact_ref
                feature_obj.mask_ref = mask_ref
                feature_data["mask_ref"] = mask_ref
                feature_data["mask_path"] = self._project_artifact_rel_path(mask_ref)
                self.write_report.add_artifact(
                    "feature_mask",
                    artifact_ref=mask_ref,
                    path=feature_data["mask_path"],
                    role="mask",
                )
                asset_meta["mask"] = self._asset_meta(
                    mask_record,
                    feature_data["mask_path"],
                    role="mask",
                    image=mask_image,
                    source_image_hash=source_image_hash,
                    bbox_at_capture=bbox_at_capture,
                    generated_at=generated_at,
                )

            preview_image = build_feature_preview_image(
                crop_image,
                geometry,
                feature_obj,
            )
            if preview_image is not None and not preview_image.isNull():
                preview_record = self._write_image(
                    layout.preview_ref,
                    preview_image,
                    png_quality=png_quality,
                )
                preview_ref = preview_record.artifact_ref
                feature_obj.preview_ref = preview_ref
                feature_data["preview_ref"] = preview_ref
                feature_data["preview_path"] = self._project_artifact_rel_path(
                    preview_ref,
                )
                self.write_report.add_artifact(
                    "feature_preview",
                    artifact_ref=preview_ref,
                    path=feature_data["preview_path"],
                    role="preview",
                )
                asset_meta["preview"] = self._asset_meta(
                    preview_record,
                    feature_data["preview_path"],
                    role="preview",
                    image=preview_image,
                    source_image_hash=source_image_hash,
                    bbox_at_capture=bbox_at_capture,
                    generated_at=generated_at,
                )

            feature_obj.asset_meta = asset_meta
            if asset_meta:
                feature_data["asset_meta"] = dict(asset_meta)
                # Existing envelopes describe the previous save destination.
                # Rebuild them from the metadata of the files just written.
                feature_data["assets"] = feature_assets_from_feature_data(
                    {"asset_meta": asset_meta}
                )
            strip_feature_legacy_asset_fields(feature_data)
            return True
        except Exception as e:
            logger.error(
                "Error saving feature artifact %s: %s",
                feature_data.get("id"),
                e,
            )
            self.write_report.error(
                "feature_asset_write_failed",
                feature_id=str(feature_data.get("id") or ""),
                error=str(e),
            )
            return False

    def build_preview_bundle(
        self,
        feature_obj: ImagePrimitiveFeature | None,
    ) -> Dict[str, QImage]:
        geometry = getattr(feature_obj, "geometry", None)
        if feature_obj is None or geometry is None:
            return {}
        kind_value = self._kind_value(feature_obj)
        if kind_value not in self._CROPPABLE_KINDS:
            return {}
        base_image = self._base_image()
        if base_image is None or base_image.isNull():
            return {}
        crop_image, _bbox_at_capture = self._crop_feature(base_image, geometry)
        if crop_image is None or crop_image.isNull():
            return {}

        bundle: Dict[str, QImage] = {"crop": crop_image}
        mask_image = build_feature_mask_image(
            geometry,
            crop_image.width(),
            crop_image.height(),
        )
        if mask_image is not None and not mask_image.isNull():
            bundle["mask"] = mask_image
        preview_image = build_feature_preview_image(
            crop_image,
            geometry,
            feature_obj,
        )
        if preview_image is not None and not preview_image.isNull():
            bundle["preview"] = preview_image
        return bundle

    def _base_image(self) -> QImage | None:
        if self.source_image is not None:
            return QImage(self.source_image)
        checker = getattr(self.canvas_controller, "has_source_image", None)
        if callable(checker):
            try:
                if not checker():
                    logger.warning(
                        "FeatureArtifactWriter: source image missing; geometry-only canvas cannot produce bitmap feature assets."
                    )
                    return None
            except Exception:
                logger.debug(
                    "FeatureArtifactWriter: has_source_image check failed",
                    exc_info=True,
                )
        view = getattr(self.canvas_controller, "canvas_view", None)
        base_pixmap = getattr(view, "base_pixmap", None)
        return qimage_from_source(base_pixmap)

    @staticmethod
    def _kind_value(feature_obj: ImagePrimitiveFeature) -> str:
        kind = getattr(feature_obj, "kind", FeatureKind.REGION)
        return kind.value if isinstance(kind, FeatureKind) else str(kind or "")

    @staticmethod
    def _crop_feature(base_image: QImage, geometry) -> tuple[QImage | None, dict[str, int]]:
        bounds = geometry.geometry_v1.bounds
        x = max(0, int(round(bounds.left)))
        y = max(0, int(round(bounds.top)))
        w = max(0, int(round(bounds.width)))
        h = max(0, int(round(bounds.height)))
        bbox = {"x": x, "y": y, "w": w, "h": h}
        if w <= 0 or h <= 0:
            return None, bbox
        crop_image = base_image.copy(x, y, w, h)
        return crop_image if not crop_image.isNull() else None, bbox

    def _write_image(
        self,
        artifact_ref: str,
        image: QImage,
        *,
        png_quality: int,
    ) -> ArtifactRecord:
        if self.artifact_store is None:
            raise RuntimeError("Feature artifact store is unavailable")
        payload = qimage_to_png_bytes(image, png_quality=png_quality)
        digest = sha256_bytes(payload)
        # A repair can revisit the same immutable slot. Keep previous files
        # addressable from the saved project until the new revision is committed.
        current = self.artifact_store.current_digest(artifact_ref)
        if current is not None and current != digest:
            stem = artifact_ref.removesuffix(".png")
            artifact_ref = f"{stem}.{digest.removeprefix('sha256:')[:20]}.png"
            current = self.artifact_store.current_digest(artifact_ref)
        if current == digest:
            return ArtifactRecord(
                artifact_ref=artifact_ref, content_sha256=digest, size_bytes=len(payload),
                media_type="image/png", file_ext="png", producer=self.producer,
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
            )
        return self.artifact_store.write_bytes(
            artifact_ref, payload, media_type="image/png", file_ext="png", producer=self.producer,
        )

    def _project_artifact_rel_path(self, artifact_ref: str) -> str:
        return build_project_artifact_rel_path(self.artifact_dir_name, artifact_ref)

    def _asset_meta(
        self,
        record: ArtifactRecord,
        artifact_path: str,
        *,
        role: str,
        image: QImage,
        source_image_hash: str,
        bbox_at_capture: dict[str, int],
        generated_at: str,
    ) -> dict[str, Any]:
        return {
            "ref": record.artifact_ref,
            "path": artifact_path,
            "role": role,
            "mime": "image/png",
            "sha256": record.content_sha256.removeprefix("sha256:"),
            "created_from_source_image_hash": str(source_image_hash or ""),
            "created_from_screenshot_sha256": str(source_image_hash or ""),
            "size_px": {"w": int(image.width()), "h": int(image.height())},
            "bbox_at_capture": dict(bbox_at_capture or {}),
            "stale": False,
            "generated_at": generated_at,
        }


def build_feature_mask_image(
    geometry,
    width: int,
    height: int,
) -> QImage | None:
    if width <= 0 or height <= 0:
        return None
    canonical = geometry.geometry_v1
    mask = canonical.rasterize(
        int(width),
        int(height),
        offset=(canonical.bounds.left, canonical.bounds.top),
    )
    # Expand the binary mask in C, then let Qt convert the whole buffer. The
    # conversion owns its pixels and preserves the opaque ARGB32 contract.
    pixels = b"".join(mask).translate(bytes([0] + [255] * 255))
    image = QImage(pixels, int(width), int(height), int(width), QImage.Format.Format_Grayscale8)
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def build_feature_preview_image(
    crop_image: QImage,
    geometry,
    feature_obj: ImagePrimitiveFeature,
) -> QImage | None:
    if crop_image.isNull():
        return None
    preview = QImage(crop_image).convertToFormat(QImage.Format.Format_ARGB32)
    painter = QPainter(preview)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    kind = getattr(feature_obj, "kind", FeatureKind.REGION)
    kind_value = kind.value if isinstance(kind, FeatureKind) else str(kind or "")
    color = QColor(0, 210, 190, 230)
    if kind_value == FeatureKind.PATTERN.value:
        color = QColor(255, 190, 60, 235)
    elif kind_value == FeatureKind.REGION_GRID.value:
        color = QColor(120, 170, 255, 235)
    elif kind_value == FeatureKind.STATIC_DIFF.value:
        color = QColor(230, 110, 255, 235)
    pen = QPen(color)
    pen.setWidth(2)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    points = relative_geometry_points(geometry)
    if points and len(points) >= 2:
        polygon = QPolygonF(points)
        if str(getattr(geometry, "type", "") or "") in {"polygon", "path"}:
            painter.drawPolygon(polygon)
        else:
            painter.drawPolyline(polygon)
    elif str(getattr(geometry, "type", "") or "") == "ellipse":
        painter.drawEllipse(
            QRectF(
                0.0,
                0.0,
                float(max(0, preview.width() - 1)),
                float(max(0, preview.height() - 1)),
            )
        )
    else:
        painter.drawRect(
            0,
            0,
            max(0, preview.width() - 1),
            max(0, preview.height() - 1),
        )
    if kind_value == FeatureKind.REGION_GRID.value:
        draw_feature_preview_grid(painter, preview, feature_obj)
    if getattr(feature_obj, "target_point", None) is not None:
        draw_feature_preview_target(painter, geometry, feature_obj)
    painter.end()
    return preview


def relative_geometry_points(geometry) -> list[QPointF]:
    points = []
    canonical = geometry.geometry_v1
    gx = canonical.bounds.left
    gy = canonical.bounds.top
    for raw in canonical.points:
        try:
            x, y = raw
            points.append(QPointF(float(x) - gx, float(y) - gy))
        except Exception:
            continue
    return points


def draw_feature_preview_grid(
    painter: QPainter,
    preview: QImage,
    feature_obj: ImagePrimitiveFeature,
) -> None:
    grid = dict(getattr(feature_obj, "grid", {}) or {})
    rows = max(1, int(grid.get("rows", 3) or 3))
    cols = max(1, int(grid.get("cols", 3) or 3))
    pen = QPen(QColor(120, 170, 255, 150))
    pen.setWidth(1)
    pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    for col in range(1, cols):
        x = preview.width() * (col / cols)
        painter.drawLine(QPointF(x, 0.0), QPointF(x, float(preview.height())))
    for row in range(1, rows):
        y = preview.height() * (row / rows)
        painter.drawLine(QPointF(0.0, y), QPointF(float(preview.width()), y))


def draw_feature_preview_target(
    painter: QPainter,
    geometry,
    feature_obj: ImagePrimitiveFeature,
) -> None:
    target = getattr(feature_obj, "target_point", None)
    if target is None:
        return
    cx = float(target.x) - float(getattr(geometry, "x", 0) or 0)
    cy = float(target.y) - float(getattr(geometry, "y", 0) or 0)
    pen = QPen(QColor(255, 80, 80, 245))
    pen.setWidth(2)
    painter.setPen(pen)
    painter.drawEllipse(QPointF(cx, cy), 5.0, 5.0)
    painter.drawLine(QPointF(cx - 8.0, cy), QPointF(cx + 8.0, cy))
    painter.drawLine(QPointF(cx, cy - 8.0), QPointF(cx, cy + 8.0))
