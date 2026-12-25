"""Pane-local presentation state and display composition for Canvas."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable

from PySide6.QtGui import QImage

from screen_selector.selector.application.canvas.presentations.compositor import (
    CanvasPresentationCompositor,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationDisplayMode,
)

from screen_selector.selector.ui.canvas.rendering.raster_surface import (
    CanvasRasterSurface,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CanvasPresentationSurfaceSnapshot:
    """Borrowed, immutable identity of the presentation mounted in one pane."""

    frame: object | None
    presentation_id: str
    material_payload: object | None
    display_payload: QImage | None
    display_mode: CanvasPresentationDisplayMode


class CanvasPresentationSurface:
    """Own the mounted frame and its display-only visualization.

    The canonical raster remains owned by :class:`CanvasRasterSurface`.  This
    class may only replace its display channel and never its source pixels.
    """

    def __init__(
        self,
        raster_surface: CanvasRasterSurface,
        *,
        display_changed: Callable[[], None] | None = None,
    ) -> None:
        self._raster_surface = raster_surface
        self._display_changed = display_changed
        self._compositor = CanvasPresentationCompositor()
        self._frame: object | None = None
        self._presentation_id = "source"
        self._material_payload: object | None = None
        self._display_payload: QImage | None = None
        self._display_mode = CanvasPresentationDisplayMode.RESULT

    def snapshot(self) -> CanvasPresentationSurfaceSnapshot:
        return CanvasPresentationSurfaceSnapshot(
            frame=self._frame,
            presentation_id=self._presentation_id,
            material_payload=self._material_payload,
            display_payload=self._display_payload,
            display_mode=self._display_mode,
        )

    @property
    def frame(self) -> object | None:
        return self._frame

    @property
    def presentation_id(self) -> str:
        return self._presentation_id

    @property
    def material_payload(self) -> object | None:
        return self._material_payload

    @property
    def display_payload(self) -> QImage | None:
        return self._display_payload

    @property
    def display_mode(self) -> CanvasPresentationDisplayMode:
        return self._display_mode

    def mount(
        self,
        frame: object,
        *,
        source_revision: int,
        context_revision: int,
        pane_id: str,
    ) -> bool:
        """Atomically accept a matching frame and refresh its display channel."""

        if frame is None:
            return False
        if int(getattr(frame, "source_revision", -1)) != int(source_revision):
            return False
        if int(getattr(frame, "context_revision", -1)) != int(context_revision):
            return False

        status = _enum_value(getattr(frame, "status", ""))
        if status != "ready":
            self._set_frame(frame, material=None, display=None)
            self._set_display_image(None, active=False)
            return False

        raster = self._raster_surface.snapshot()
        geometry = tuple(getattr(frame, "geometry", (0, 0)))
        inspection = _enum_value(getattr(frame, "kind", "")) == "frozen_inspection"
        if inspection and bool(getattr(frame, "canvas_interaction_eligible", True)):
            return False
        if not inspection and (
            not raster.has_source or geometry != (raster.width, raster.height)
        ):
            return False
        display = getattr(frame, "display_payload", None)
        if not isinstance(display, QImage) or display.isNull():
            return False

        self._set_frame(
            frame,
            material=getattr(frame, "material_payload", None),
            display=display,
        )
        self.refresh(pane_id=pane_id)
        return True

    def set_display_mode(
        self,
        mode: str | CanvasPresentationDisplayMode,
        *,
        pane_id: str,
    ) -> bool:
        try:
            normalized = CanvasPresentationDisplayMode(str(mode))
        except ValueError as exc:
            raise ValueError(
                f"Unsupported presentation display mode: {mode!r}"
            ) from exc
        if normalized is self._display_mode:
            return False
        self._display_mode = normalized
        self.refresh(pane_id=pane_id)
        return True

    def refresh(self, *, pane_id: str) -> None:
        frame = self._frame
        if frame is None:
            return
        status = _enum_value(getattr(frame, "status", ""))
        kind = _enum_value(getattr(frame, "kind", ""))
        if status != "ready" or kind == "source":
            self._set_display_image(None, active=False)
            return

        display = getattr(frame, "display_payload", None)
        result = getattr(frame, "material_display_payload", None) or display
        effective = result
        try:
            if self._display_mode is CanvasPresentationDisplayMode.GRAYSCALE:
                effective = self._compositor.grayscale(result)
            elif self._display_mode is CanvasPresentationDisplayMode.INVERTED:
                effective = self._compositor.invert(result)
            elif self._display_mode is CanvasPresentationDisplayMode.FALSE_COLOR:
                effective = self._compositor.false_color(result)
        except (TypeError, ValueError) as exc:
            logger.warning(
                "Presentation display mode fallback: pane=%s presentation=%s "
                "mode=%s error=%s",
                pane_id,
                self._presentation_id,
                self._display_mode.value,
                exc,
            )
            effective = display
        self._set_display_image(effective, active=effective is not None)

    def replace_frame_for_compatibility(self, frame: object | None) -> None:
        """Support legacy read-model fixtures without composing or publishing."""

        self._set_frame(
            frame,
            material=getattr(frame, "material_payload", None),
            display=getattr(frame, "display_payload", None),
        )

    def reset(self) -> None:
        """Unmount presentation identity after a canonical source advance."""

        self._frame = None
        self._presentation_id = "source"
        self._material_payload = None
        self._display_payload = None
        self._set_display_image(None, active=False)

    def _set_frame(
        self,
        frame: object | None,
        *,
        material: object | None,
        display: QImage | None,
    ) -> None:
        self._frame = frame
        self._presentation_id = str(getattr(frame, "presentation_id", "source"))
        self._material_payload = material
        self._display_payload = display

    def _set_display_image(self, image: QImage | None, *, active: bool) -> None:
        inspection = (
            _enum_value(getattr(self._frame, "kind", "")) == "frozen_inspection"
        )
        if inspection:
            self._raster_surface.set_inspection_image(image if active else None)
        else:
            self._raster_surface.set_inspection_image(None)
            self._raster_surface.set_display_image(image, active=active)
        if self._display_changed is not None:
            self._display_changed()


def _enum_value(value: object) -> str:
    return str(getattr(value, "value", value))
