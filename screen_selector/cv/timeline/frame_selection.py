"""Frames chosen by a click or at the playhead for the shared Capture timeline selection."""

from __future__ import annotations

from weakref import ref

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractSpinBox,
    QComboBox,
    QKeySequenceEdit,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)


class TimelineFrameSelection(QObject):
    """Adds frames through the selection coordinator's history/persistence path.

    Start commits a new additive one-frame interval immediately. Finish extends
    that exact interval from its original frame to the current playhead. An
    intervening activation, removal, or source change cancels the pending end.
    """

    _WINDOW_SEQUENCES = (
        ("Ctrl+Alt+Space", "add_current_frame"),
        ("Ctrl+Shift+Home", "start_interval"),
        ("Ctrl+Shift+End", "finish_interval"),
    )

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host_ref = ref(host)
        self._pending_selection_id = ""
        self._pending_anchor = -1
        self._pending_source: tuple[object, ...] | None = None
        self._anchor = (-1, -1)  # the last frame picked with Ctrl and the current frame at that moment
        self._window_shortcuts_enabled = False
        self._shortcuts: list[QShortcut] = []

        toolbar = host.selection_toolbar
        toolbar.add_current_frame_requested.connect(self.add_current_frame)
        toolbar.start_interval_requested.connect(self.start_interval)
        toolbar.finish_interval_requested.connect(self.finish_interval)
        for sequence, method_name in self._WINDOW_SEQUENCES:
            shortcut = QShortcut(QKeySequence(sequence), host)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(getattr(self, f"_shortcut_{method_name}"))
            self._shortcuts.append(shortcut)
        self.refresh()

    def set_window_shortcuts_enabled(self, enabled: bool) -> None:
        """Opt in only for the Selector's shared Capture host."""
        self._window_shortcuts_enabled = bool(enabled)
        context = (
            Qt.ShortcutContext.WindowShortcut
            if enabled
            else Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        for shortcut in self._shortcuts:
            shortcut.setContext(context)

    def invalidate_source(self) -> None:
        """Drop a pending start when Capture replaces or reorders its source."""
        self._clear_pending()
        self.refresh()

    def refresh(self) -> None:
        host = self._host_ref()
        if host is None:
            return
        if self._pending_selection_id and (
            self._pending_source != self._source_token()
            or not self._pending_is_active()
        ):
            self._clear_pending()
        available = self._current_frame() is not None
        host.selection_toolbar.set_frame_actions_enabled(
            can_add=available,
            can_start=available,
            can_finish=available and bool(self._pending_selection_id),
        )
        for shortcut in self._shortcuts:
            shortcut.setEnabled(available)

    def pick(self, first: int, last: int, modifiers) -> None:
        """Frames clicked with Ctrl or Shift, as in a list of files.

        Ctrl adds them or, when they are selected, takes them out. Shift selects everything from
        the anchor to them, Ctrl+Shift adds that to the selection. The anchor is the last frame
        picked with Ctrl; after a move to another frame it is the current one.
        """
        current = self._current_frame()
        host = self._host_ref()
        if current is None or host._selection_controller.state.selecting:
            return
        coordinator = host._selection_coordinator
        additive = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        as_range = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if as_range:
            anchor, seen = self._anchor
            anchor = anchor if seen == current else current
            first, last = min(anchor, first), max(anchor, last)
        else:
            self._anchor = (first, current)
            if self._selected(first, last):
                coordinator.exclude_frames(first, last)
                return
        coordinator.handle_interval_selection_started(first, additive)
        coordinator.handle_interval_selection_finished(first, last, additive, as_range=as_range)

    def spans(self) -> list[tuple[int, int]]:
        """Selected frames as runs in the order of the timeline; touching intervals make one run."""
        host = self._host_ref()
        runs: list[tuple[int, int]] = []
        for first, last in sorted(
                (row.interval.normalized_start_frame, row.interval.normalized_end_frame)
                for row in host._selection_coordinator.selection_snapshot().selections
                if row.interval is not None and not row.is_draft):
            if runs and first <= runs[-1][1] + 1:
                runs[-1] = (runs[-1][0], max(runs[-1][1], last))
            else:
                runs.append((first, last))
        return runs

    def _selected(self, first: int, last: int) -> bool:
        return any(a <= first and last <= b for a, b in self.spans())

    def references(self, first: int, last: int) -> list[dict[str, int]]:
        """What a menu on these frames is about: the whole selection when they belong to it."""
        runs = self.spans() if self._selected(first, last) else [(first, last)]
        return [{"start_frame": a, "end_frame": b} for a, b in runs]

    def add_current_frame(self) -> None:
        frame = self._current_frame()
        if frame is None:
            return
        host = self._host_ref()
        snapshot = host._selection_coordinator.selection_snapshot()
        if host._selection_controller.state.selecting:
            return
        for selection in snapshot.selections:
            interval = selection.interval
            if interval is not None and (
                interval.normalized_start_frame <= frame <= interval.normalized_end_frame
            ):
                return
        host._selection_coordinator.handle_interval_selection_started(frame, True)
        host._selection_coordinator.handle_interval_selection_finished(frame, frame, True)

    def start_interval(self) -> None:
        frame = self._current_frame()
        if frame is None:
            return
        host = self._host_ref()
        if host._selection_controller.state.selecting:
            return
        # A new start always creates a new selection, including where another
        # interval already covers the playhead.
        self._clear_pending()
        host._selection_coordinator.handle_interval_selection_started(frame, True)
        host._selection_coordinator.handle_interval_selection_finished(frame, frame, True)
        active = host._selection_coordinator.selection_snapshot().active
        if active is not None:
            self._pending_selection_id = active.selection_id
            self._pending_anchor = frame
            self._pending_source = self._source_token()
        self.refresh()

    def finish_interval(self) -> None:
        frame = self._current_frame()
        if frame is None or not self._pending_is_active():
            self._clear_pending()
            self.refresh()
            return
        if self._pending_source != self._source_token():
            self._clear_pending()
            self.refresh()
            return
        host = self._host_ref()
        anchor = self._pending_anchor
        self._clear_pending()
        if frame != anchor:
            host._selection_coordinator.handle_active_interval_region_finished(
                anchor, frame
            )
        self.refresh()

    def _pending_is_active(self) -> bool:
        host = self._host_ref()
        if host is None or host._selection_controller.state.selecting:
            return False
        snapshot = host._selection_coordinator.selection_snapshot()
        active = snapshot.active
        return bool(
            self._pending_selection_id
            and active is not None
            and active.selection_id == self._pending_selection_id
            and active.interval is not None
            and active.interval.normalized_start_frame == self._pending_anchor
            and active.interval.normalized_end_frame == self._pending_anchor
            and any(
                selection.selection_id == self._pending_selection_id
                for selection in snapshot.selections
            )
        )

    def _current_frame(self) -> int | None:
        host = self._host_ref()
        if host is None or getattr(host, "_cleanup_started", False):
            return None
        state = host._state
        count = int(state.frame_count)
        frame = int(state.current_frame)
        if (
            count <= 0
            or not 0 <= frame < count
            or not state.can_scrub
            or host._recording_state in {"starting", "recording", "stopping"}
        ):
            return None
        return frame

    def _source_token(self) -> tuple[object, ...]:
        host = self._host_ref()
        return (
            id(host.timeline_frame_source),
            host._state.source_type,
            host._state.has_external_source,
            host._captured_thumbnail_origin,
        )

    def _clear_pending(self) -> None:
        self._pending_selection_id = ""
        self._pending_anchor = -1
        self._pending_source = None

    def _shortcut_add_current_frame(self) -> None:
        if not self._shortcut_blocked():
            self.add_current_frame()

    def _shortcut_start_interval(self) -> None:
        if not self._shortcut_blocked():
            self.start_interval()

    def _shortcut_finish_interval(self) -> None:
        if not self._shortcut_blocked():
            self.finish_interval()

    def _shortcut_blocked(self) -> bool:
        host = self._host_ref()
        app = QApplication.instance()
        if host is None or app is None or app.activeModalWidget() is not None:
            return True
        active_window = app.activeWindow()
        if active_window is not None and active_window is not host.window():
            return True
        focus = app.focusWidget()
        if focus is None:
            return False
        if focus.window() is not host.window():
            return True
        while focus is not None:
            if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit,
                                  QAbstractSpinBox, QKeySequenceEdit)):
                return True
            if isinstance(focus, QComboBox) and focus.isEditable():
                return True
            focus = focus.parentWidget()
        return False
