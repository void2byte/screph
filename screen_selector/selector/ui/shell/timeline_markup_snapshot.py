"""Give the timeline previews a snapshot of the markup of each frame.

The previews show where the markup of a frame is, not the live markup. The
snapshot is plain boxes per timeline frame (``application/
timeline_markup_snapshot.py``); the timeline paints them into its cached
previews once, so browsing the strip or the hover popup never reads markup.

When the snapshot is refreshed:

* editing markup only marks it stale: nothing is computed while the user
  draws on the frame shown on Canvas;
* the frame leaves Canvas (another frame is shown, or the image is closed):
  a stale snapshot is rebuilt and only the frames whose boxes changed are
  re-rendered;
* a project is loaded: rebuilt at once;
* the timeline changes (revision, frame count, clear): rebuilt for the new
  placements, while a frame still being edited on Canvas keeps its previous
  boxes until it is left.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer
from shiboken6 import isValid

from screen_selector.selector.application.timeline_markup_snapshot import markup_snapshot_by_frame

logger = logging.getLogger(__name__)


class SelectorTimelineMarkupSnapshot(QObject):
    """Owner of the markup snapshot the timeline previews show."""

    # Timeline changes arrive in bursts (recording, a paste of clips).
    STRUCTURE_INTERVAL_MS = 120

    def __init__(self, main_window) -> None:
        super().__init__(main_window)
        self._canvas = main_window.canvas_controller
        self._capture = main_window.screen_capture_widget
        self._frame_manager = self._capture.controller.model.frame_manager
        self._snapshot: dict[int, tuple] = {}
        self._stale = False
        self._rebuilds = 0
        self._host = None
        self._connections = []
        self._leave_timer = self._timer(0, self._frame_left)
        self._structure_timer = self._timer(self.STRUCTURE_INTERVAL_MS, self._structure_changed)
        canvas, frames = self._canvas, self._frame_manager
        for signal in (canvas.elements_changed_signal, canvas.features_changed_signal):
            self._connect(signal, self._markup_edited)
        for signal in (frames.current_frame_changed, canvas.source_image_changed):
            self._connect(signal, self._schedule_frame_left)
        for signal in (frames.timeline_revision_changed, frames.frame_count_changed,
                       frames.frames_cleared):
            self._connect(signal, self._schedule_structure)
        self._connect(canvas.project_data_loaded, self._project_loaded)
        self._connect(self._capture.timeline_presentation_host_changed, self.bind)
        self._rebuild(hold_current=False)
        self.bind(self._capture.get_timeline_presentation_host())

    def _timer(self, interval: int, callback) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(callback)
        return timer

    def _connect(self, signal, callback) -> None:
        signal.connect(callback)
        self._connections.append((signal, callback))

    # -- what the timeline reads -------------------------------------------------------------

    def thumbnail_markup(self, frame_index: int):
        """The snapshot boxes of a timeline frame, or None. Never reads live markup."""
        return self._snapshot.get(int(frame_index))

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def rebuild_count(self) -> int:
        return self._rebuilds

    # -- refresh -----------------------------------------------------------------------------

    def _markup_edited(self, *_args) -> None:
        self._stale = True

    def _schedule_frame_left(self, *_args) -> None:
        if self._stale:
            self._leave_timer.start()

    def _frame_left(self) -> None:
        if self._stale:
            self._rebuild(hold_current=False)

    def _schedule_structure(self, *_args) -> None:
        if not self._structure_timer.isActive():
            self._structure_timer.start()

    def _structure_changed(self) -> None:
        self._rebuild(hold_current=self._stale)

    def _project_loaded(self, *_args) -> None:
        self._structure_timer.stop()
        self._rebuild(hold_current=False)

    def _current_frame(self) -> int | None:
        try:
            return int(self._frame_manager.get_current_frame_number())
        except Exception:
            return None

    def _rebuild(self, *, hold_current: bool) -> None:
        try:
            snapshot = markup_snapshot_by_frame(
                self._canvas.graph_manager.elements, self._canvas.features_cache,
                self._frame_manager.timeline_mapping_service(),
            ) if self._frame_manager.get_frame_count() else {}
        except Exception:
            # A transient mapping during source replacement: previews show no markup.
            logger.debug("Timeline markup snapshot is unavailable", exc_info=True)
            snapshot = {}
        if hold_current:
            # The frame on Canvas is still being edited: it keeps its boxes until left.
            current = self._current_frame()
            if current is not None:
                snapshot.pop(current, None)
                if current in self._snapshot:
                    snapshot[current] = self._snapshot[current]
        else:
            self._stale = False
        previous, self._snapshot = self._snapshot, snapshot
        self._rebuilds += 1
        changed = sorted(frame for frame in previous.keys() | snapshot.keys()
                         if previous.get(frame) != snapshot.get(frame))
        host = self._host
        if changed and host is not None and isValid(host):
            host.invalidate_thumbnail_markup(changed)

    # -- binding -----------------------------------------------------------------------------

    def bind(self, host) -> None:
        if host is self._host:
            return
        previous, self._host = self._host, host
        if previous is not None and isValid(previous):
            previous.set_thumbnail_markup_source(None)
        if host is not None and isValid(host):
            host.set_thumbnail_markup_source(self)

    def cleanup(self) -> None:
        self._leave_timer.stop()
        self._structure_timer.stop()
        self.bind(None)
        for signal, callback in self._connections:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
