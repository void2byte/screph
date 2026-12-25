"""Highlight the markup of the current timeline frame in Selector views.

Capture owns the playhead; Canvas, the element tree and the element graph own
their selection. This presenter only projects a read-only view aid: the
regions whose exact ``SourceFrameRef`` is placed on the current frame. It
never changes the current frame, the Capture tab, the CV panel or selection,
so clicking a frame keeps every tab-specific Timeline workflow intact.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer
from shiboken6 import isValid

from screen_selector.selector.application.authoring.frame_scope import frame_markup_subjects

logger = logging.getLogger(__name__)


def _alive(target) -> bool:
    try:
        return isValid(target)
    except TypeError:  # A plain Python view port has no Qt lifetime.
        return target is not None


class SelectorFrameMarkupHighlight(QObject):
    # Playback and recording change frames quickly; coalesce view updates.
    REFRESH_INTERVAL_MS = 60

    def __init__(self, main_window):
        super().__init__(main_window)
        self._window = main_window
        self._canvas = main_window.canvas_controller
        self._frame_manager = main_window.screen_capture_widget.controller.model.frame_manager
        view = main_window.info_panel_controller.view
        self._tree = view.element_tree
        self._graph = view.element_graph.graph_view
        self._element_ids: tuple[str, ...] = ()
        self._feature_ids: tuple[str, ...] = ()
        self._connections = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        frames = self._frame_manager
        for signal in (frames.current_frame_changed, frames.frame_count_changed,
                       frames.frames_cleared, frames.timeline_revision_changed,
                       self._canvas.elements_changed_signal, self._canvas.features_changed_signal,
                       self._canvas.project_data_loaded):
            signal.connect(self.schedule_refresh)
            self._connections.append(signal)
        self.schedule_refresh()

    @property
    def element_ids(self) -> tuple[str, ...]:
        return self._element_ids

    @property
    def feature_ids(self) -> tuple[str, ...]:
        return self._feature_ids

    def schedule_refresh(self, *_args) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _current_subjects(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        frames = self._frame_manager
        if not frames.get_frame_count():
            return (), ()
        return frame_markup_subjects(
            self._canvas.graph_manager.elements,
            self._canvas.features_cache,
            frames.get_current_frame_number(),
            frames.timeline_mapping_service(),
        )

    def refresh(self) -> None:
        try:
            element_ids, feature_ids = self._current_subjects()
        except Exception:
            # A transient mapping during source replacement must not leave the
            # previous frame's regions marked as current.
            logger.debug("Frame markup highlight is unavailable", exc_info=True)
            element_ids, feature_ids = (), ()
        self._element_ids, self._feature_ids = element_ids, feature_ids
        subjects = (*element_ids, *feature_ids)
        view = getattr(self._canvas, "view", None)
        setter = getattr(view, "set_frame_markup_highlight", None)
        if callable(setter):
            setter(element_ids)
        # Both views keep the mark; the one the user shows displays it.
        if _alive(self._tree):
            self._tree.set_frame_markup_highlight(subjects)
        if _alive(self._graph):
            self._graph.set_frame_markup_nodes(subjects)

    def cleanup(self) -> None:
        self._timer.stop()
        for signal in self._connections:
            try:
                signal.disconnect(self.schedule_refresh)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
