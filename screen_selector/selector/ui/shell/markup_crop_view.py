"""Show images cropped to their markup on Canvas and in the timeline previews.

Two switches, one rule (``domain/markup_crop_view.py``):

* the timeline switch applies to every image;
* the Canvas switch pins the choice of the image shown on Canvas. A pinned
  image keeps its choice whatever the timeline switch does.

The presenter owns the choice and projects it: a view option for every Canvas
pane (the image layers are painted inside the rectangle, scrolling stops at
its edges) and a region provider for the timeline previews. It never changes
an image, a frame, the markup or its coordinates. An image without markup is
shown whole.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.application.markup_crop_view import (
    frame_refs_by_index, markup_bounds_by_frame_ref,
)
from screen_selector.selector.domain.markup_crop_view import (
    MarkupCropChoices, clip_rect, padded_rect,
)

logger = logging.getLogger(__name__)

VIEW_OPTION = "image_crop_rect"


class SelectorMarkupCropView(QObject):
    """The choice "show cropped to markup" and its projection into the views."""

    changed = Signal()  # a choice, the shown image or its markup changed: refresh the switches

    # Edits arrive in bursts (a drag, a paste of many objects); coalesce them.
    REFRESH_INTERVAL_MS = 80

    def __init__(self, main_window, *, local_state: SelectorLocalStateService | None = None) -> None:
        super().__init__(main_window)
        self._window = main_window
        self._canvas = main_window.canvas_controller
        self._capture = main_window.screen_capture_widget
        self._frame_manager = self._capture.controller.model.frame_manager
        self._local_state = local_state or SelectorLocalStateService()
        self._choices = MarkupCropChoices.from_payload(self._local_state.load_markup_crop_view())
        self._bounds: dict | None = None  # frame reference -> markup bounds
        self._frames: dict[int, str] | None = None  # timeline frame -> frame reference
        self._regions: dict[int, tuple] = {}  # what the previews were last told
        self._canvas_rect = None
        self._host = None
        self._connections = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self._markup_changed)
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit)
        canvas, frames = self._canvas, self._frame_manager
        for signal in (canvas.elements_changed_signal, canvas.features_changed_signal,
                       canvas.project_data_loaded, frames.timeline_revision_changed,
                       frames.frame_count_changed, frames.frames_cleared):
            self._connect(signal, self._schedule)
        self._connect(canvas.source_image_changed, self._image_changed)
        self._connect(self._capture.timeline_presentation_host_changed, self.bind)
        self.bind(self._capture.get_timeline_presentation_host())
        self._sync_canvas(refit=False)

    def _connect(self, signal, callback) -> None:
        signal.connect(callback)
        self._connections.append((signal, callback))

    # -- the choice --------------------------------------------------------------------------

    @property
    def all_images(self) -> bool:
        return self._choices.all_images

    @property
    def image_choice_count(self) -> int:
        return len(self._choices.images)

    def current_image_key(self) -> str:
        """The image on Canvas: its frame reference, else the reference of a standalone image."""
        source = self._canvas.image_source
        return str(getattr(source, "frame_ref", "") or getattr(source, "source_ref", "") or "")

    def current_image_choice(self) -> bool | None:
        """The pinned choice of the image on Canvas; None when it follows all images."""
        return self._choices.choice_for(self.current_image_key())

    def current_image_cropped(self) -> bool:
        """Whether the image on Canvas is asked to be shown cropped."""
        return self._choices.enabled_for(self.current_image_key())

    def current_image_has_markup(self) -> bool:
        return self.current_image_key() in self._markup_bounds()

    def set_all_images(self, enabled: bool) -> None:
        self._apply(self._choices.with_all_images(enabled))

    def set_current_image(self, enabled: bool | None) -> None:
        """Pin the image on Canvas; ``None`` lets it follow all images again."""
        key = self.current_image_key()
        if key:
            self._apply(self._choices.with_image(key, enabled))

    def reset_image_choices(self) -> None:
        self._apply(self._choices.without_images())

    def _apply(self, choices: MarkupCropChoices) -> None:
        if choices == self._choices:
            self._sync_controls()
            return
        self._choices = choices
        self._local_state.save_markup_crop_view(choices.to_payload())
        self._sync_canvas(refit=True)
        self._sync_previews()
        self._sync_controls()

    # -- markup and frames -------------------------------------------------------------------

    def _markup_bounds(self) -> dict:
        if self._bounds is None:
            try:
                self._bounds = markup_bounds_by_frame_ref(
                    self._canvas.graph_manager.elements, self._canvas.features_cache)
            except Exception:
                logger.exception("Markup bounds are unavailable")
                self._bounds = {}
        return self._bounds

    def _frame_refs(self) -> dict[int, str]:
        if self._frames is None:
            try:
                self._frames = frame_refs_by_index(
                    self._markup_bounds(), self._frame_manager.timeline_mapping_service())
            except Exception:
                # A transient mapping during source replacement: no frame is cropped.
                logger.debug("Frame references are unavailable", exc_info=True)
                self._frames = {}
        return self._frames

    def _schedule(self, *_args) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _markup_changed(self) -> None:
        self._bounds = self._frames = None
        self._sync_canvas(refit=False)
        self._sync_previews()
        self._sync_controls()

    def _image_changed(self, *_args) -> None:
        self._sync_canvas(refit=True)
        self._sync_controls()

    # -- Canvas ------------------------------------------------------------------------------

    def canvas_rect(self) -> tuple[int, int, int, int] | None:
        """The part of the image on Canvas to show, or None for the whole image."""
        key = self.current_image_key()
        source = self._canvas.image_source
        image = getattr(source, "image", None)
        if not key or image is None or image.isNull() or not self._choices.enabled_for(key):
            return None
        return clip_rect(padded_rect(self._markup_bounds().get(key)), (image.width(), image.height()))

    def _sync_canvas(self, *, refit: bool) -> None:
        rect = self.canvas_rect()
        changed = rect != self._canvas_rect
        self._canvas_rect = rect
        hub = getattr(self._canvas, "projection_hub", None)
        publisher = getattr(hub, "publish_view_option", None)
        if callable(publisher):
            publisher(VIEW_OPTION, rect)
        if refit and changed:
            # After the panes have taken the new image and its size.
            self._fit_timer.start()

    def _fit(self) -> None:
        links = getattr(self._window, "canvas_viewport_links", None)
        if links is not None:
            links.fit_all()

    # -- timeline previews -------------------------------------------------------------------

    def thumbnail_region(self, frame_index: int) -> tuple[int, int, int, int] | None:
        """The part of a frame its previews show (clipped to the image by the loader)."""
        token = self._frame_refs().get(int(frame_index))
        if token is None or not self._choices.enabled_for(token):
            return None
        return padded_rect(self._markup_bounds().get(token))

    def _current_regions(self) -> dict[int, tuple]:
        regions = {}
        for frame in self._frame_refs():
            region = self.thumbnail_region(frame)
            if region is not None:
                regions[frame] = region
        return regions

    def _sync_previews(self) -> None:
        regions = self._current_regions()
        frames = sorted(frame for frame in regions.keys() | self._regions.keys()
                        if regions.get(frame) != self._regions.get(frame))
        self._regions = regions
        host = self._host
        if frames and host is not None and isValid(host):
            host.invalidate_thumbnail_regions(frames)

    def bind(self, host) -> None:
        if host is self._host:
            return
        previous, self._host = self._host, host
        if previous is not None and isValid(previous):
            previous.markup_crop_requested.disconnect(self.set_all_images)
            previous.markup_crop_reset_requested.disconnect(self.reset_image_choices)
            previous.set_thumbnail_region_source(None)
            previous.set_markup_crop_control(visible=False, checked=False)
        if host is not None:
            host.markup_crop_requested.connect(self.set_all_images)
            host.markup_crop_reset_requested.connect(self.reset_image_choices)
            self._regions = self._current_regions()
            host.set_thumbnail_region_source(self)
        self._sync_controls()

    def _sync_controls(self) -> None:
        host = self._host
        if host is not None and isValid(host):
            host.set_markup_crop_control(
                visible=True, checked=self._choices.all_images, image_choices=len(self._choices.images))
        self.changed.emit()

    def cleanup(self) -> None:
        self._timer.stop()
        self._fit_timer.stop()
        self.bind(None)
        for signal, callback in self._connections:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
