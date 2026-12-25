from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from .models import (
    TimelineIntervalDraft,
    TimelineIntervalSelection,
    TimelineHistoryEntry,
    TimelineSelectionSnapshot,
)
from .region_backend import (
    TimelineSelectionRegionBackend,
    build_timeline_selection_region_backend,
)
from .state import IntervalSelectionState


class IntervalSelectionController:
    def __init__(
        self,
        region_backend: TimelineSelectionRegionBackend | None = None,
    ) -> None:
        self._counter = 0
        self._state = IntervalSelectionState()
        self._region_backend = region_backend or build_timeline_selection_region_backend()
        self._undo_stack: list[TimelineSelectionSnapshot] = []
        self._redo_stack: list[TimelineSelectionSnapshot] = []
        initial = self.snapshot()
        self._undo_entries: list[TimelineHistoryEntry] = []
        self._redo_entries: list[TimelineHistoryEntry] = []
        self._current_history_entry = TimelineHistoryEntry(
            snapshot=initial,
            label=QCoreApplication.translate(
                "IntervalSelectionController",
                "Начальное состояние интервалов",
            ),
        )
        self._history_listeners: list[object] = []
        self._gesture_origin_snapshot: TimelineSelectionSnapshot | None = None
        self._range_gesture_ids: list[str] = []
        self._history_limit = 64

    @property
    def state(self) -> IntervalSelectionState:
        return self._state

    @property
    def region_backend(self) -> TimelineSelectionRegionBackend:
        return self._region_backend

    @property
    def region_backend_name(self) -> str:
        return self._region_backend.capabilities.backend_name

    def set_region_backend(
        self,
        region_backend: TimelineSelectionRegionBackend | None = None,
    ) -> None:
        self._region_backend = region_backend or build_timeline_selection_region_backend()

    def snapshot(self) -> TimelineSelectionSnapshot:
        return TimelineSelectionSnapshot(
            selections=self._state.selections,
            active=self._state.active,
        )

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def history_entries(self) -> tuple[TimelineHistoryEntry, ...]:
        return tuple(
            self._undo_entries
            + [self._current_history_entry]
            + list(reversed(self._redo_entries))
        )

    def current_history_entry_id(self) -> str:
        return self._current_history_entry.entry_id

    def add_history_listener(self, listener) -> None:
        if listener not in self._history_listeners:
            self._history_listeners.append(listener)

    def remove_history_listener(self, listener) -> None:
        if listener in self._history_listeners:
            self._history_listeners.remove(listener)

    def begin_interval(self, anchor_frame: int, additive: bool) -> TimelineSelectionSnapshot:
        self._range_gesture_ids = []
        self._gesture_origin_snapshot = self.snapshot()
        draft = self._region_backend.create_draft(anchor_frame, anchor_frame)
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=True,
            source="drag_add" if additive else "drag",
            selection_id=self._next_selection_id(),
            label=current_metadata["label"],
            tags=current_metadata["tags"],
            note=current_metadata["note"],
        )
        self._state = replace(
            self._state,
            active=selection,
            draft=draft,
            selecting=True,
            selections=self._state.selections if additive else (),
        )
        return self.snapshot()

    def preview_interval(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
    ) -> TimelineSelectionSnapshot:
        if self._gesture_origin_snapshot is None:
            self._gesture_origin_snapshot = self.snapshot()
        draft = self._region_backend.create_draft(anchor_frame, current_frame)
        current_id = self._state.active.selection_id if self._state.active is not None else self._next_selection_id()
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=True,
            source="drag_add" if additive else "drag",
            selection_id=current_id,
            label=current_metadata["label"],
            tags=current_metadata["tags"],
            note=current_metadata["note"],
        )
        self._state = replace(
            self._state,
            active=selection,
            draft=draft,
            selecting=True,
            selections=self._state.selections if additive else (),
        )
        return self.snapshot()

    def commit_interval(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
    ) -> TimelineSelectionSnapshot:
        previous_snapshot = self._consume_gesture_origin()
        draft = self._region_backend.create_draft(anchor_frame, current_frame)
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=False,
            source="drag_add" if additive else "drag",
            selection_id=self._state.active.selection_id if self._state.active is not None else self._next_selection_id(),
            label=current_metadata["label"],
            tags=current_metadata["tags"],
            note=current_metadata["note"],
        )
        committed = self._state.selections + (selection,) if additive else (selection,)
        self._state = replace(
            self._state,
            active=selection,
            draft=None,
            selecting=False,
            selections=committed,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def preview_active_interval(
        self,
        start_frame: int,
        end_frame: int,
    ) -> TimelineSelectionSnapshot:
        active = self._state.active
        if active is None:
            return self.snapshot()
        if self._gesture_origin_snapshot is None:
            self._gesture_origin_snapshot = self.snapshot()
        interval = self._region_backend.create_interval(start_frame, end_frame)
        draft = TimelineIntervalDraft(
            anchor_frame=interval.start_frame,
            current_frame=interval.end_frame,
        )
        preview_selection = replace(
            active,
            interval=interval,
            is_draft=True,
        )
        self._state = replace(
            self._state,
            active=preview_selection,
            draft=draft,
            selecting=True,
        )
        return self.snapshot()

    def preview_interval_ranges(self, ranges, additive: bool) -> TimelineSelectionSnapshot:
        return self._apply_interval_ranges(ranges, additive=additive, replace_active=False, commit=False)

    def commit_interval_ranges(self, ranges, additive: bool) -> TimelineSelectionSnapshot:
        return self._apply_interval_ranges(ranges, additive=additive, replace_active=False, commit=True)

    def preview_active_interval_ranges(self, ranges) -> TimelineSelectionSnapshot:
        return self._apply_interval_ranges(ranges, additive=True, replace_active=True, commit=False)

    def commit_active_interval_ranges(self, ranges) -> TimelineSelectionSnapshot:
        return self._apply_interval_ranges(ranges, additive=True, replace_active=True, commit=True)

    def _apply_interval_ranges(self, ranges, *, additive, replace_active, commit):
        """One gesture/history transition over exact canonical contiguous runs."""
        ranges = tuple(ranges)
        if not ranges:
            return self.snapshot()
        if any(type(a) is not int or type(b) is not int or not 0 <= a <= b for a, b in ranges):
            raise ValueError("Invalid canonical selection ranges")
        if any(left[1] >= right[0] for left, right in zip(ranges, ranges[1:])):
            raise ValueError("Selection ranges must be sorted and disjoint")
        if self._gesture_origin_snapshot is None:
            self._gesture_origin_snapshot = self.snapshot()
            self._range_gesture_ids = []
        origin = self._gesture_origin_snapshot
        template = origin.active if replace_active else self._state.active
        if replace_active and template is None:
            return self.snapshot()
        if not self._range_gesture_ids:
            first_id = (template.selection_id if template is not None
                        and (replace_active or template.is_draft) else self._next_selection_id())
            self._range_gesture_ids.append(first_id)
        while len(self._range_gesture_ids) < len(ranges):
            self._range_gesture_ids.append(self._next_selection_id())
        metadata = self._selection_metadata(template)
        parts = tuple(TimelineIntervalSelection(
            interval=self._region_backend.create_interval(start, end),
            is_draft=not commit, source="region" if replace_active else "drag_add" if additive else "drag",
            selection_id=self._range_gesture_ids[index], **metadata,
        ) for index, (start, end) in enumerate(ranges))
        retained = origin.selections if additive else ()
        if replace_active:
            retained = tuple(item for item in retained if item.selection_id != template.selection_id)
        self._state = replace(self._state, selections=retained + parts, active=parts[0],
                              draft=None if commit else TimelineIntervalDraft(ranges[0][0], ranges[-1][1]),
                              selecting=not commit)
        if commit:
            self._gesture_origin_snapshot = None
            self._range_gesture_ids = []
            self._record_history_transition(origin)
        return self.snapshot()

    def commit_active_interval(
        self,
        start_frame: int,
        end_frame: int,
    ) -> TimelineSelectionSnapshot:
        active = self._state.active
        if active is None:
            return self.snapshot()
        previous_snapshot = self._consume_gesture_origin()
        interval = self._region_backend.create_interval(start_frame, end_frame)
        committed_selection = replace(
            active,
            interval=interval,
            is_draft=False,
        )
        selections = tuple(
            committed_selection
            if selection.selection_id == committed_selection.selection_id
            else selection
            for selection in self._state.selections
        )
        if not any(
            selection.selection_id == committed_selection.selection_id
            for selection in self._state.selections
        ):
            selections = selections + (committed_selection,)
        self._state = replace(
            self._state,
            active=committed_selection,
            draft=None,
            selecting=False,
            selections=selections,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def update_interval_bounds(
        self, selection_id: str, start_frame: int, end_frame: int
    ) -> TimelineSelectionSnapshot:
        """Update exact bounds only while the requested selection is active."""
        if not 0 <= start_frame <= end_frame:
            raise ValueError("Interval bounds must satisfy 0 <= start <= end")
        active = self._state.active
        if active is None or active.selection_id != selection_id:
            return self.snapshot()
        return self.commit_active_interval(start_frame, end_frame)

    def clear(self) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        if not previous_snapshot.selections and previous_snapshot.active is None:
            return previous_snapshot
        self._state = IntervalSelectionState()
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def restore_snapshot(
        self,
        snapshot: TimelineSelectionSnapshot | None,
    ) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        normalized_snapshot = (
            TimelineSelectionSnapshot() if snapshot is None else snapshot
        )
        if previous_snapshot == normalized_snapshot:
            return previous_snapshot
        if snapshot is None:
            self._state = IntervalSelectionState()
            self._record_history_transition(previous_snapshot)
            return self.snapshot()
        self._restore_state_from_snapshot(snapshot)
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def set_active(self, selection_id: str) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        active = next(
            (
                selection
                for selection in self._state.selections
                if selection.selection_id == selection_id
            ),
            None,
        )
        self._state = replace(
            self._state,
            active=active,
            draft=None,
            selecting=False,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def remove(self, selection_id: str) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        remaining = tuple(
            selection
            for selection in self._state.selections
            if selection.selection_id != selection_id
        )
        active = self._state.active
        if active is not None and active.selection_id == selection_id:
            active = remaining[-1] if remaining else None
        self._state = replace(
            self._state,
            active=active,
            draft=None,
            selecting=False,
            selections=remaining,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def exclude_frames(self, start_frame: int, end_frame: int) -> TimelineSelectionSnapshot:
        """Take frames out of every interval in one history step; both parts of a cut interval keep its text."""
        previous_snapshot = self.snapshot()
        kept: list[TimelineIntervalSelection] = []
        for selection in self._state.selections:
            first, last = selection.interval.normalized_start_frame, selection.interval.normalized_end_frame
            if last < start_frame or end_frame < first:
                kept.append(selection)
                continue
            parts = [(a, b) for a, b in ((first, start_frame - 1), (end_frame + 1, last)) if a <= b]
            for number, (a, b) in enumerate(parts):
                kept.append(replace(
                    selection, interval=self._region_backend.create_interval(a, b),
                    selection_id=self._next_selection_id() if number else selection.selection_id))
        active_id = "" if self._state.active is None else self._state.active.selection_id
        active = next((item for item in kept if item.selection_id == active_id), kept[-1] if kept else None)
        self._state = replace(self._state, active=active, draft=None, selecting=False, selections=tuple(kept))
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def update_metadata(
        self,
        selection_id: str,
        label: str,
        tags: tuple[str, ...],
        note: str,
    ) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        normalized_label = str(label or "").strip()
        normalized_tags = tuple(
            tag for tag in (str(tag).strip() for tag in tags) if tag
        )
        normalized_note = str(note or "").strip()
        selections = tuple(
            self._replace_metadata(selection, normalized_label, normalized_tags, normalized_note)
            if selection.selection_id == selection_id
            else selection
            for selection in self._state.selections
        )
        active = self._state.active
        if active is not None and active.selection_id == selection_id:
            active = self._replace_metadata(
                active,
                normalized_label,
                normalized_tags,
                normalized_note,
            )
        self._state = replace(
            self._state,
            active=active,
            selections=selections,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def apply_dataset_split(
        self,
        selection_id: str,
        split: str,
    ) -> TimelineSelectionSnapshot:
        previous_snapshot = self.snapshot()
        normalized_split = str(split or "").strip().lower()
        replacement_tag = ""
        if normalized_split in {"train", "val", "test"}:
            replacement_tag = normalized_split

        def _update_tags(current_tags: tuple[str, ...]) -> tuple[str, ...]:
            preserved = tuple(
                tag
                for tag in current_tags
                if tag.strip().lower() not in {"train", "val", "valid", "validation", "test"}
            )
            if not replacement_tag:
                return preserved
            return preserved + (replacement_tag,)

        selections = tuple(
            self._replace_metadata(
                selection,
                selection.label,
                _update_tags(selection.tags),
                selection.note,
            )
            if selection.selection_id == selection_id
            else selection
            for selection in self._state.selections
        )
        active = self._state.active
        if active is not None and active.selection_id == selection_id:
            active = self._replace_metadata(
                active,
                active.label,
                _update_tags(active.tags),
                active.note,
            )
        self._state = replace(
            self._state,
            active=active,
            selections=selections,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def duplicate(self, selection_id: str) -> TimelineSelectionSnapshot:
        selection = self._find_selection(selection_id)
        if selection is None or selection.interval is None:
            return self.snapshot()
        previous_snapshot = self.snapshot()
        start_frame = selection.interval.normalized_start_frame
        end_frame = selection.interval.normalized_end_frame
        duration = max(1, end_frame - start_frame + 1)
        duplicate_interval = self._region_backend.create_interval(
            end_frame + 1,
            end_frame + duration,
        )
        duplicate_selection = replace(
            selection,
            interval=duplicate_interval,
            is_draft=False,
            source="duplicate",
            selection_id=self._next_selection_id(),
        )
        selections = self._state.selections + (duplicate_selection,)
        self._state = replace(
            self._state,
            active=duplicate_selection,
            draft=None,
            selecting=False,
            selections=selections,
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def split(self, selection_id: str, split_frame: int) -> TimelineSelectionSnapshot:
        selection = self._find_selection(selection_id)
        if selection is None or selection.interval is None:
            return self.snapshot()
        previous_snapshot = self.snapshot()
        start_frame = selection.interval.normalized_start_frame
        end_frame = selection.interval.normalized_end_frame
        if split_frame <= start_frame or split_frame > end_frame:
            return self.snapshot()
        left_selection = replace(
            selection,
            interval=self._region_backend.create_interval(start_frame, split_frame - 1),
            is_draft=False,
            source="split_left",
        )
        right_selection = replace(
            selection,
            interval=self._region_backend.create_interval(split_frame, end_frame),
            is_draft=False,
            source="split_right",
            selection_id=self._next_selection_id(),
        )
        rebuilt: list[TimelineIntervalSelection] = []
        for current in self._state.selections:
            if current.selection_id != selection_id:
                rebuilt.append(current)
                continue
            rebuilt.extend((left_selection, right_selection))
        if not any(current.selection_id == selection_id for current in self._state.selections):
            rebuilt.extend((left_selection, right_selection))
        self._state = replace(
            self._state,
            active=right_selection,
            draft=None,
            selecting=False,
            selections=tuple(rebuilt),
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def merge_with_neighbors(self, selection_id: str) -> TimelineSelectionSnapshot:
        selection = self._find_selection(selection_id)
        if selection is None or selection.interval is None:
            return self.snapshot()
        previous_snapshot = self.snapshot()
        target_start = selection.interval.normalized_start_frame
        target_end = selection.interval.normalized_end_frame
        merge_candidates: list[TimelineIntervalSelection] = []
        contains_target = False
        for current in self._sorted_selections():
            if current.interval is None:
                continue
            current_start = current.interval.normalized_start_frame
            current_end = current.interval.normalized_end_frame
            # Build connected components in start-frame order. Starting from
            # the target misses earlier intervals that a left neighbor joins.
            if merge_candidates and current_start > target_end + 1:
                if contains_target:
                    break
                merge_candidates = []
            if not merge_candidates:
                target_start, target_end = current_start, current_end
            merge_candidates.append(current)
            contains_target = contains_target or current.selection_id == selection_id
            target_start = min(target_start, current_start)
            target_end = max(target_end, current_end)
        if len(merge_candidates) <= 1:
            return self.snapshot()
        merged_selection = replace(
            selection,
            interval=self._region_backend.create_interval(target_start, target_end),
            is_draft=False,
            source="merge",
        )
        merged_ids = {current.selection_id for current in merge_candidates}
        rebuilt: list[TimelineIntervalSelection] = []
        inserted = False
        for current in self._state.selections:
            if current.selection_id not in merged_ids:
                rebuilt.append(current)
                continue
            if not inserted:
                rebuilt.append(merged_selection)
                inserted = True
        if not inserted:
            rebuilt.append(merged_selection)
        self._state = replace(
            self._state,
            active=merged_selection,
            draft=None,
            selecting=False,
            selections=tuple(rebuilt),
        )
        self._record_history_transition(previous_snapshot)
        return self.snapshot()

    def undo(self) -> TimelineSelectionSnapshot:
        return self._move_undo(notify=True)

    def _move_undo(self, *, notify: bool) -> TimelineSelectionSnapshot:
        if not self._undo_stack:
            return self.snapshot()
        current_snapshot = self.snapshot()
        snapshot = self._undo_stack.pop()
        self._redo_stack.append(current_snapshot)
        self._redo_entries.append(
            TimelineHistoryEntry(
                snapshot=current_snapshot,
                label=self._current_history_entry.label,
                entry_id=self._current_history_entry.entry_id,
                timestamp=self._current_history_entry.timestamp,
            )
        )
        self._current_history_entry = self._undo_entries.pop()
        self._restore_state_from_snapshot(snapshot)
        self._gesture_origin_snapshot = None
        if notify:
            self._notify_history_changed()
        return self.snapshot()

    def redo(self) -> TimelineSelectionSnapshot:
        return self._move_redo(notify=True)

    def _move_redo(self, *, notify: bool) -> TimelineSelectionSnapshot:
        if not self._redo_stack:
            return self.snapshot()
        current_snapshot = self.snapshot()
        snapshot = self._redo_stack.pop()
        self._undo_stack.append(current_snapshot)
        self._undo_entries.append(
            TimelineHistoryEntry(
                snapshot=current_snapshot,
                label=self._current_history_entry.label,
                entry_id=self._current_history_entry.entry_id,
                timestamp=self._current_history_entry.timestamp,
            )
        )
        self._current_history_entry = self._redo_entries.pop()
        self._restore_state_from_snapshot(snapshot)
        self._gesture_origin_snapshot = None
        if notify:
            self._notify_history_changed()
        return self.snapshot()

    def move_to_history_entry(
        self,
        entry_id: str,
    ) -> TimelineSelectionSnapshot | None:
        target = str(entry_id)
        if target not in {entry.entry_id for entry in self.history_entries()}:
            return None
        while self._current_history_entry.entry_id != target and self.can_undo:
            if target not in {entry.entry_id for entry in self._undo_entries}:
                break
            self._move_undo(notify=False)
        while self._current_history_entry.entry_id != target and self.can_redo:
            if target not in {entry.entry_id for entry in self._redo_entries}:
                break
            self._move_redo(notify=False)
        if self._current_history_entry.entry_id != target:
            return None
        self._notify_history_changed()
        return self.snapshot()

    def reset_history(self, *, label: str | None = None) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._undo_entries.clear()
        self._redo_entries.clear()
        self._gesture_origin_snapshot = None
        self._current_history_entry = TimelineHistoryEntry(
            snapshot=self.snapshot(),
            label=str(
                label
                or QCoreApplication.translate(
                    "IntervalSelectionController",
                    "Начальное состояние интервалов",
                )
            ),
        )
        self._notify_history_changed()

    def _replace_metadata(
        self,
        selection: TimelineIntervalSelection,
        label: str,
        tags: tuple[str, ...],
        note: str,
    ) -> TimelineIntervalSelection:
        return replace(
            selection,
            label=label,
            tags=tags,
            note=note,
        )

    def _selection_metadata(self, selection: TimelineIntervalSelection | None) -> dict:
        if selection is None:
            return {"label": "", "tags": (), "note": ""}
        return {
            "label": selection.label,
            "tags": selection.tags,
            "note": selection.note,
        }

    def _find_selection(self, selection_id: str) -> TimelineIntervalSelection | None:
        return next(
            (
                selection
                for selection in self._state.selections
                if selection.selection_id == selection_id
            ),
            None,
        )

    def _sorted_selections(self) -> tuple[TimelineIntervalSelection, ...]:
        return tuple(
            sorted(
                self._state.selections,
                key=lambda selection: (
                    selection.interval.normalized_start_frame
                    if selection.interval is not None
                    else -1,
                    selection.interval.normalized_end_frame
                    if selection.interval is not None
                    else -1,
                ),
            )
        )

    def _record_history_transition(
        self,
        previous_snapshot: TimelineSelectionSnapshot,
    ) -> None:
        current_snapshot = self.snapshot()
        if current_snapshot == previous_snapshot:
            return
        self._undo_stack.append(previous_snapshot)
        self._undo_entries.append(
            TimelineHistoryEntry(
                snapshot=previous_snapshot,
                label=self._current_history_entry.label,
                entry_id=self._current_history_entry.entry_id,
                timestamp=self._current_history_entry.timestamp,
            )
        )
        if len(self._undo_stack) > self._history_limit:
            self._undo_stack = self._undo_stack[-self._history_limit :]
            self._undo_entries = self._undo_entries[-self._history_limit :]
        self._redo_stack.clear()
        self._redo_entries.clear()
        self._current_history_entry = TimelineHistoryEntry(
            snapshot=current_snapshot,
            label=self._history_label(current_snapshot),
        )
        self._notify_history_changed()

    def _consume_gesture_origin(self) -> TimelineSelectionSnapshot:
        previous = self._gesture_origin_snapshot or self.snapshot()
        self._gesture_origin_snapshot = None
        self._range_gesture_ids = []
        return previous

    def cancel_gesture(self) -> TimelineSelectionSnapshot:
        """Restore only the in-progress gesture; no commit or history entry."""
        if self._gesture_origin_snapshot is not None:
            origin = self._gesture_origin_snapshot
            self._gesture_origin_snapshot = None
            self._range_gesture_ids = []
            self._restore_state_from_snapshot(origin)
        return self.snapshot()

    @staticmethod
    def _history_label(snapshot: TimelineSelectionSnapshot) -> str:
        count = len(snapshot.selections)
        active = snapshot.active
        if active is not None and active.label.strip():
            return QCoreApplication.translate(
                "IntervalSelectionController",
                "Интервалы: {count} · {label}",
            ).format(count=count, label=active.label.strip())
        return QCoreApplication.translate(
            "IntervalSelectionController",
            "Интервалы: {count}",
        ).format(count=count)

    def _notify_history_changed(self) -> None:
        for listener in tuple(self._history_listeners):
            try:
                listener()
            except (RuntimeError, ReferenceError):
                self.remove_history_listener(listener)

    def _restore_state_from_snapshot(
        self,
        snapshot: TimelineSelectionSnapshot,
    ) -> None:
        self._state = replace(
            IntervalSelectionState(),
            active=snapshot.active,
            selections=snapshot.selections,
        )
        self._counter = max(self._counter, self._selection_counter(snapshot))

    def _selection_counter(self, snapshot: TimelineSelectionSnapshot) -> int:
        max_value = 0
        for selection in snapshot.display_selections:
            selection_id = selection.selection_id
            if not selection_id.startswith("selection-"):
                continue
            try:
                max_value = max(max_value, int(selection_id.split("-", 1)[1]))
            except (TypeError, ValueError):
                continue
        return max_value

    def _next_selection_id(self) -> str:
        self._counter += 1
        return f"selection-{self._counter}"
