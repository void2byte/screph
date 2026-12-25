"""Application controller for live selector image inspection."""

from __future__ import annotations

import logging
from dataclasses import replace
from functools import partial
from weakref import ref

from PySide6.QtCore import QEvent, QObject, QPointF, QTimer, Signal, Slot
from PySide6.QtGui import QCursor

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.application.pixel_probe_clipboard import (
    copy_probe,
)
from screen_selector.selector.application.pixel_sampler import PixelSampler
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.pixel_probe import PixelProbe

logger = logging.getLogger(__name__)


def _release_canvas_view(controller_ref) -> None:
    # Qt can emit destroyed while cyclic GC has already cleared a Python
    # QObject wrapper. A weak callback must not resurrect that wrapper as a slot.
    controller = controller_ref()
    if controller is not None:
        controller._on_canvas_view_destroyed()


class ImageInspectionController(QObject):
    HOVER_STABLE_DELAY_MS = 500

    probe_changed = Signal(object)
    live_probe_changed = Signal(object)
    copy_completed = Signal()
    copy_failed = Signal(str)
    inspection_source_changed = Signal(object)

    def __init__(
        self,
        *,
        canvas_view,
        canvas_controller,
        pixel_source_resolver=None,
        parent=None,
    ) -> None:
        super().__init__(parent if parent is not None else canvas_view)
        self._canvas_view = canvas_view
        self._pane_id = str(getattr(canvas_view, "pane_id", "primary") or "primary")
        self._canvas_controller = canvas_controller
        self._pixel_sources = pixel_source_resolver or CanvasPixelSourceResolver(
            source_provider=lambda: getattr(
                self._canvas_controller,
                "image_source",
                None,
            ),
            revision_provider=lambda: (
                int(getattr(self._canvas_controller, "source_revision", 0)),
                int(getattr(self._canvas_controller, "context_revision", 0)),
            ),
        )
        self._sampler = PixelSampler()
        self._published_inspection_source = object()
        self._current_probe = PixelProbe(
            error_code="source_image_missing",
            error_message="Canvas source image is unavailable.",
        )
        self._live_probe = self._current_probe
        self._pending_stable_probe: PixelProbe | None = None
        self._stable_hover_timer = QTimer(self)
        self._stable_hover_timer.setSingleShot(True)
        self._stable_hover_timer.setInterval(self.HOVER_STABLE_DELAY_MS)
        self._stable_hover_timer.timeout.connect(
            self._publish_pending_stable_probe
        )
        self._viewport_probe_timer = QTimer(self)
        self._viewport_probe_timer.setSingleShot(True)
        self._viewport_probe_timer.setInterval(0)
        self._viewport_probe_timer.timeout.connect(self._refresh_pointer_probe)
        self._view_destroyed_callback = partial(_release_canvas_view, ref(self))
        self._connect_canvas_view()

    @property
    def current_probe(self) -> PixelProbe:
        return self._current_probe

    @property
    def live_probe(self) -> PixelProbe:
        return self._live_probe

    def handle_canvas_mouse_move(self, event) -> None:
        try:
            canvas_pos = self._canvas_view.map_widget_to_canvas(
                event.position()
            )
        except Exception as exc:
            logger.exception(
                "Failed to map canvas pointer for pixel inspection"
            )
            probe = PixelProbe(
                pane_id=self._pane_id,
                error_code="coordinate_mapping_failed",
                error_message=str(exc),
            )
            self._publish_live(probe)
            self._publish_stable(probe)
            return
        self.inspect_image_position(canvas_pos)

    def inspect_image_position(self, position: QPointF) -> PixelProbe:
        resolution = self._resolve_inspection_source()
        source = resolution.source
        sampled_layer = resolution.sampled_layer
        error_code = resolution.error_code
        self._publish_inspection_source(source)
        if error_code:
            canonical = getattr(self._canvas_controller, "image_source", None)
            probe = PixelProbe(
                image_x=float(position.x()),
                image_y=float(position.y()),
                source_ref=str(getattr(canonical, "source_ref", "") or ""),
                frame_ref=str(getattr(canonical, "frame_ref", "") or ""),
                coordinate_space=self._coordinate_space(canonical),
                sampled_layer=sampled_layer,
                pane_id=self._pane_id,
                error_code=error_code,
                error_message=resolution.error_message,
            )
        else:
            probe = replace(
                self._sampler.sample(source, position),
                pane_id=self._pane_id,
                sampled_layer=sampled_layer,
            )
        self._handle_sampled_probe(probe)
        return probe

    def handle_canvas_leave(self) -> None:
        resolution = self._resolve_inspection_source()
        source = resolution.source
        sampled_layer = resolution.sampled_layer
        error_code = resolution.error_code
        self._publish_inspection_source(source)
        if error_code:
            self._cancel_pending_stable_probe()
            self._publish_live(
                PixelProbe(
                    pane_id=self._pane_id,
                    sampled_layer=sampled_layer,
                    error_code=error_code,
                    error_message=resolution.error_message,
                )
            )
            return
        if source is None:
            probe = PixelProbe(
                pane_id=self._pane_id,
                error_code="source_image_missing",
                error_message="Canvas source image is unavailable.",
            )
            self._cancel_pending_stable_probe()
            self._publish_live(probe)
            self._publish_stable(probe)
            return
        self._cancel_pending_stable_probe()
        self._publish_live(
            replace(
                self._outside_probe_for_source(source),
                pane_id=self._pane_id,
                sampled_layer=sampled_layer,
            )
        )

    def handle_source_changed(self, source) -> None:
        self._cancel_pending_stable_probe()
        self._pixel_sources.invalidate()
        if source is None:
            probe = PixelProbe(
                pane_id=self._pane_id,
                error_code="source_image_missing",
                error_message="Canvas source image is unavailable.",
            )
            self._publish_live(probe)
            self._publish_stable(probe)
            self._publish_inspection_source(None)
            return
        resolution = self._resolve_inspection_source()
        self._publish_inspection_source(resolution.source)
        probe = replace(
            self._outside_probe_for_source(source),
            pane_id=self._pane_id,
            sampled_layer=resolution.sampled_layer,
        )
        self._publish_live(probe)
        self._publish_stable(probe)

    def copy_current_probe(self) -> bool:
        try:
            copy_probe(self._current_probe)
        except Exception as exc:
            logger.exception("Failed to copy selector pixel probe")
            self.copy_failed.emit(str(exc))
            return False
        self.copy_completed.emit()
        return True

    def bind_canvas_view(self, canvas_view, pane_id: str | None = None) -> None:
        if canvas_view is None:
            raise ValueError("canvas_view is required")
        resolved_pane_id = str(
            pane_id or getattr(canvas_view, "pane_id", "primary") or "primary"
        )
        if self._canvas_view is canvas_view and self._pane_id == resolved_pane_id:
            return
        self._viewport_probe_timer.stop()
        self._cancel_pending_stable_probe()
        if self._canvas_view is not None:
            if self.parent() is self._canvas_view:
                self.setParent(canvas_view)
            self._canvas_view.removeEventFilter(self)
            self._canvas_view.view_state_changed.disconnect(self._schedule_pointer_probe)
            self._canvas_view.destroyed.disconnect(self._view_destroyed_callback)
        self._canvas_view = canvas_view
        self._pane_id = resolved_pane_id
        self._connect_canvas_view()
        self.refresh_inspection_source()
        self._schedule_pointer_probe()

    def _connect_canvas_view(self) -> None:
        self._canvas_view.installEventFilter(self)
        self._canvas_view.view_state_changed.connect(self._schedule_pointer_probe)
        self._canvas_view.destroyed.connect(self._view_destroyed_callback)

    def _on_canvas_view_destroyed(self) -> None:
        self._viewport_probe_timer.stop()
        self._cancel_pending_stable_probe()
        self._canvas_view = None

    def eventFilter(self, watched, event) -> bool:
        if watched is self._canvas_view and event.type() in {
            QEvent.Type.Move,
            QEvent.Type.Resize,
            QEvent.Type.Wheel,
            QEvent.Type.Show,
            QEvent.Type.Hide,
        }:
            self._schedule_pointer_probe()
        return super().eventFilter(watched, event)

    @Slot(object)
    def _schedule_pointer_probe(self, _state=None) -> None:
        # Scale, canvas resize and both scroll offsets settle in one event-loop
        # turn. Sample only their final transform, never a cached image point.
        self._viewport_probe_timer.start()

    @Slot()
    def _refresh_pointer_probe(self) -> None:
        view = self._canvas_view
        if view is None:
            return
        position = view.mapFromGlobal(QCursor.pos())
        if not view.isVisible() or not view.visibleRegion().contains(position):
            self.handle_canvas_leave()
            return
        self.inspect_image_position(view.map_widget_to_canvas(QPointF(position)))

    def refresh_inspection_source(self) -> CanvasImageSource | None:
        resolution = self._resolve_inspection_source()
        self._publish_inspection_source(resolution.source)
        return resolution.source

    def _resolve_inspection_source(
        self,
    ):
        return self._pixel_sources.resolve(
            CanvasPixelLayer.MATERIAL,
            canvas_view=self._canvas_view,
        )

    def _publish_inspection_source(
        self,
        source: CanvasImageSource | None,
    ) -> None:
        if source is getattr(self, "_published_inspection_source", None):
            return
        self._published_inspection_source = source
        self.inspection_source_changed.emit(source)

    @staticmethod
    def _coordinate_space(source) -> str:
        if source is None:
            return "screenshot_raw_px"
        return str(
            source.context.coordinate_contract().get("space")
            or "screenshot_raw_px"
        )

    def _handle_sampled_probe(self, probe: PixelProbe) -> None:
        self._publish_live(probe)
        if self._is_stable_pixel_candidate(probe):
            self._arm_stable_probe(probe)
            return
        self._cancel_pending_stable_probe()
        if probe.error_code:
            self._publish_stable(probe)

    def _arm_stable_probe(self, probe: PixelProbe) -> None:
        if self._same_pixel_identity(probe, self._current_probe):
            self._cancel_pending_stable_probe()
            return
        if self._same_pixel_identity(probe, self._pending_stable_probe):
            if not self._stable_hover_timer.isActive():
                self._stable_hover_timer.start()
            return
        self._pending_stable_probe = probe
        self._stable_hover_timer.start()

    def _publish_pending_stable_probe(self) -> None:
        probe = self._pending_stable_probe
        self._pending_stable_probe = None
        if probe is None:
            return
        self._publish_stable(probe)

    def _cancel_pending_stable_probe(self) -> None:
        self._stable_hover_timer.stop()
        self._pending_stable_probe = None

    def _publish_stable(self, probe: PixelProbe) -> None:
        if probe == self._current_probe:
            return
        self._current_probe = probe
        self.probe_changed.emit(probe)

    def _publish_live(self, probe: PixelProbe) -> None:
        if probe == self._live_probe:
            return
        self._live_probe = probe
        self.live_probe_changed.emit(probe)

    def _outside_probe_for_source(self, source) -> PixelProbe:
        return PixelProbe(
            available=True,
            inside_image=False,
            source_ref=source.source_ref,
            frame_ref=source.frame_ref,
            coordinate_space=str(
                source.context.coordinate_contract().get("space")
                or "screenshot_raw_px"
            ),
            pane_id=self._pane_id,
        )

    @staticmethod
    def _is_stable_pixel_candidate(probe: PixelProbe) -> bool:
        return bool(
            not probe.error_code
            and probe.inside_image
            and probe.rgba is not None
        )

    @staticmethod
    def _same_pixel_identity(
        left: PixelProbe | None,
        right: PixelProbe | None,
    ) -> bool:
        if left is None or right is None:
            return False
        return bool(
            left.inside_image
            and right.inside_image
            and left.x == right.x
            and left.y == right.y
            and left.source_ref == right.source_ref
            and left.frame_ref == right.frame_ref
            and left.coordinate_space == right.coordinate_space
            and left.pane_id == right.pane_id
        )
