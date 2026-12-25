"""Resolve explicit Raw, Material and Display pixel layers for canvas consumers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from PySide6.QtGui import QImage

from screen_selector.selector.application.qimage_array import rgba_array_to_qimage
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationFrame,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource


class CanvasPixelLayer(StrEnum):
    RAW = "raw"
    MATERIAL = "material"
    DISPLAY = "display"


@dataclass(frozen=True, slots=True)
class CanvasPixelInputToken:
    """Qt-free identity frozen by an interactive pixel consumer."""

    layer: CanvasPixelLayer
    presentation_id: str
    source_ref: str
    frame_ref: str
    material_kind: str
    pixel_format: str
    source_revision: int
    context_revision: int
    material_revision: int


@dataclass(frozen=True, slots=True)
class CanvasPixelSourceResolution:
    """One explicitly selected pixel layer and its stable runtime identity."""

    layer: CanvasPixelLayer
    source: CanvasImageSource | None = None
    payload: object | None = None
    presentation_id: str = "source"
    material_kind: str = ""
    pixel_format: str = ""
    source_revision: int = 0
    context_revision: int = 0
    material_revision: int = 0
    error_code: str = ""
    error_message: str = ""

    @property
    def available(self) -> bool:
        return self.source is not None and not self.error_code

    @property
    def sampled_layer(self) -> str:
        return f"{self.layer.value}:{self.presentation_id or 'source'}"

    @property
    def input_token(self) -> CanvasPixelInputToken:
        source = self.source
        return CanvasPixelInputToken(
            layer=self.layer,
            presentation_id=str(self.presentation_id or "source"),
            source_ref=str(getattr(source, "source_ref", "") or ""),
            frame_ref=str(getattr(source, "frame_ref", "") or ""),
            material_kind=str(self.material_kind or ""),
            pixel_format=str(self.pixel_format or ""),
            source_revision=int(self.source_revision),
            context_revision=int(self.context_revision),
            material_revision=int(self.material_revision),
        )


class CanvasPixelSourceResolver:
    """Single policy boundary for canvas raster semantics.

    Raw always means the canonical capture. Material means the exact typed
    pixels owned by the selected presentation. Display means the raster painted
    by a pane and may therefore be composite and non-sampleable as material.
    """

    def __init__(
        self,
        *,
        source_provider,
        frame_provider=None,
        revision_provider=None,
    ) -> None:
        if not callable(source_provider):
            raise ValueError("source_provider must be callable")
        self._source_provider = source_provider
        self._frame_provider = frame_provider
        self._revision_provider = revision_provider
        self._cache: dict[tuple[object, ...], CanvasPixelSourceResolution] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    def resolve(
        self,
        layer: CanvasPixelLayer | str,
        *,
        canvas_view=None,
        presentation_id: str = "",
        require_canvas_mapping: bool = True,
    ) -> CanvasPixelSourceResolution:
        requested = CanvasPixelLayer(layer)
        canonical = self._source_provider()
        if canonical is None:
            return self._failure(
                requested,
                presentation_id or "source",
                "source_image_missing",
                "Canvas source image is unavailable.",
            )

        frame = self._frame(canvas_view, presentation_id)
        resolved_id = str(
            presentation_id or getattr(frame, "presentation_id", "") or "source"
        )
        if requested is CanvasPixelLayer.RAW:
            payload = getattr(canonical, "raw_array", None)
            return CanvasPixelSourceResolution(
                layer=requested,
                source=canonical,
                payload=payload if payload is not None else canonical.image,
                presentation_id="source",
                material_kind="image",
                pixel_format=str(getattr(canonical, "channel_order", "RGBA")).lower(),
                **self._revisions(frame),
            )

        if presentation_id and frame is None:
            return self._failure(
                requested,
                resolved_id,
                "presentation_unavailable",
                "The requested canvas presentation is unavailable.",
            )
        if frame is None or self._is_source_frame(frame):
            return CanvasPixelSourceResolution(
                layer=requested,
                source=canonical,
                payload=canonical.image,
                presentation_id="source",
                material_kind="image",
                pixel_format="rgba8",
                **self._revisions(frame),
            )
        if getattr(frame, "status", None) is not CanvasPresentationStatus.READY:
            status = str(getattr(getattr(frame, "status", ""), "value", "unavailable"))
            return self._failure(
                requested,
                resolved_id,
                "presentation_not_ready",
                f"The canvas presentation is {status}.",
                frame=frame,
            )

        if requested is CanvasPixelLayer.MATERIAL:
            return self._material(
                canonical,
                frame,
                resolved_id,
                require_canvas_mapping=bool(require_canvas_mapping),
            )
        return self._display(canonical, frame, resolved_id, canvas_view)

    def _material(
        self,
        canonical,
        frame,
        presentation_id,
        *,
        require_canvas_mapping,
    ):
        payload = getattr(frame, "material_payload", None)
        material_kind = str(getattr(frame, "material_kind", "") or "").lower()
        pixel_format = str(getattr(frame, "pixel_format", "") or "").lower()
        if payload is None or material_kind not in {"image", "mask"}:
            return self._failure(
                CanvasPixelLayer.MATERIAL,
                presentation_id,
                "presentation_material_unavailable",
                "The presentation does not expose typed image or mask material.",
                frame=frame,
            )
        if require_canvas_mapping and (
            tuple(getattr(frame, "geometry", ()))
            != (int(canonical.width), int(canonical.height))
            or str(getattr(frame, "material_space", "") or "") != "canvas_image"
            or not (
                bool(getattr(frame, "canvas_interaction_eligible", False))
                or getattr(frame, "sampleability", None)
                is CanvasPresentationSampleability.EXACT_IMAGE
            )
        ):
            return self._failure(
                CanvasPixelLayer.MATERIAL,
                presentation_id,
                "presentation_material_unmapped",
                "Presentation material is not identity-mapped to the canvas.",
                frame=frame,
            )
        return self._from_payload(
            CanvasPixelLayer.MATERIAL,
            canonical,
            frame,
            presentation_id,
            payload,
            material_kind=material_kind,
            pixel_format=pixel_format,
        )

    def _display(self, canonical, frame, presentation_id, canvas_view):
        payload = None
        if canvas_view is not None:
            getter = getattr(canvas_view, "visible_display_image", None)
            if callable(getter):
                payload = getter()
        if payload is None:
            payload = getattr(frame, "display_payload", None)
        if payload is None:
            return self._failure(
                CanvasPixelLayer.DISPLAY,
                presentation_id,
                "presentation_display_unavailable",
                "The presentation display raster is unavailable.",
                frame=frame,
            )
        return self._from_payload(
            CanvasPixelLayer.DISPLAY,
            canonical,
            frame,
            presentation_id,
            payload,
            material_kind="display",
            pixel_format="rgba8",
        )

    def _from_payload(
        self,
        layer,
        canonical,
        frame,
        presentation_id,
        payload,
        *,
        material_kind,
        pixel_format,
    ):
        key = (
            layer.value,
            presentation_id,
            id(canonical),
            int(getattr(frame, "source_revision", 0)),
            int(getattr(frame, "context_revision", 0)),
            int(getattr(frame, "content_revision", 0)),
            int(getattr(frame, "material_revision", 0)),
            id(payload),
            int(payload.cacheKey()) if isinstance(payload, QImage) else 0,
        )
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        try:
            image = canvas_payload_to_qimage(payload, pixel_format)
        except (TypeError, ValueError) as exc:
            return self._failure(
                layer,
                presentation_id,
                f"{layer.value}_pixels_invalid",
                str(exc),
                frame=frame,
            )
        if (image.width(), image.height()) != (
            int(canonical.width),
            int(canonical.height),
        ):
            return self._failure(
                layer,
                presentation_id,
                f"{layer.value}_geometry_mismatch",
                "Pixel-layer geometry does not match the canonical canvas.",
                frame=frame,
            )
        source = CanvasImageSource.from_qimage(
            image,
            context=canonical.context,
            source_ref=canonical.source_ref,
            frame_ref=canonical.frame_ref,
            raw_array=payload if isinstance(payload, np.ndarray) else None,
            channel_order="RGBA",
        )
        result = CanvasPixelSourceResolution(
            layer=layer,
            source=source,
            payload=payload,
            presentation_id=presentation_id,
            material_kind=material_kind,
            pixel_format=pixel_format,
            **self._revisions(frame),
        )
        self._cache[key] = result
        return result

    def _frame(self, canvas_view, presentation_id):
        if presentation_id and callable(self._frame_provider):
            frame = self._frame_provider(str(presentation_id))
        else:
            getter = getattr(canvas_view, "current_presentation_frame", None)
            frame = (
                getter()
                if callable(getter)
                else getattr(canvas_view, "presentation_frame", None)
            )
        return frame if isinstance(frame, CanvasPresentationFrame) else None

    @staticmethod
    def _is_source_frame(frame) -> bool:
        kind = getattr(frame, "kind", None)
        return (
            kind is CanvasPresentationKind.SOURCE
            or str(getattr(kind, "value", kind)) == CanvasPresentationKind.SOURCE.value
        )

    def _revisions(self, frame) -> dict[str, int]:
        if frame is not None:
            return {
                "source_revision": int(getattr(frame, "source_revision", 0)),
                "context_revision": int(getattr(frame, "context_revision", 0)),
                "material_revision": int(getattr(frame, "material_revision", 0)),
            }
        if callable(self._revision_provider):
            source_revision, context_revision = self._revision_provider()
            return {
                "source_revision": int(source_revision),
                "context_revision": int(context_revision),
                "material_revision": int(source_revision),
            }
        return {
            "source_revision": 0,
            "context_revision": 0,
            "material_revision": 0,
        }

    def _failure(
        self,
        layer,
        presentation_id,
        code,
        message,
        *,
        frame=None,
    ) -> CanvasPixelSourceResolution:
        return CanvasPixelSourceResolution(
            layer=layer,
            presentation_id=str(presentation_id or "source"),
            error_code=code,
            error_message=message,
            **self._revisions(frame),
        )


def canvas_payload_to_qimage(payload, pixel_format: str = "") -> QImage:
    """Convert supported uint8 image/mask material into an owned RGBA QImage."""

    if isinstance(payload, QImage):
        if payload.isNull():
            raise ValueError("Pixel-layer QImage is null")
        return payload.convertToFormat(QImage.Format.Format_RGBA8888)
    array = np.asarray(payload)
    if array.dtype != np.uint8:
        raise ValueError("Pixel-layer arrays currently require uint8 pixels")
    normalized = str(pixel_format or "").strip().lower()
    if array.ndim == 2:
        if normalized not in {"", "gray8", "u8"}:
            raise ValueError("Pixel array does not match the declared format")
        rgb = np.repeat(array[..., None], 3, axis=2)
        array = np.concatenate(
            (rgb, np.full((*array.shape, 1), 255, dtype=np.uint8)),
            axis=2,
        )
    elif array.ndim == 3 and array.shape[2] == 3:
        if normalized == "bgr8":
            array = array[..., ::-1]
        elif normalized not in {"", "rgb8"}:
            raise ValueError("Pixel array does not match the declared format")
        array = np.concatenate(
            (array, np.full((*array.shape[:2], 1), 255, dtype=np.uint8)),
            axis=2,
        )
    elif array.ndim == 3 and array.shape[2] == 4:
        if normalized == "bgra8":
            array = array[..., (2, 1, 0, 3)]
        elif normalized not in {"", "rgba8"}:
            raise ValueError("Pixel array does not match the declared format")
    else:
        raise ValueError("Pixel arrays require gray, RGB or RGBA geometry")
    return rgba_array_to_qimage(np.ascontiguousarray(array))
