from __future__ import annotations

from dataclasses import replace

from .models import (
    TimelineIntervalDraft,
    TimelineIntervalSelection,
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

    def begin_interval(self, anchor_frame: int, additive: bool) -> TimelineSelectionSnapshot:
        draft = self._region_backend.create_draft(anchor_frame, anchor_frame)
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=True,
            source="shift_drag_add" if additive else "shift_drag",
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
        draft = self._region_backend.create_draft(anchor_frame, current_frame)
        current_id = self._state.active.selection_id if self._state.active is not None else self._next_selection_id()
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=True,
            source="shift_drag_add" if additive else "shift_drag",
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
        draft = self._region_backend.create_draft(anchor_frame, current_frame)
        current_metadata = self._selection_metadata(self._state.active)
        selection = TimelineIntervalSelection(
            interval=self._region_backend.create_interval(
                draft.anchor_frame,
                draft.current_frame,
            ),
            is_draft=False,
            source="shift_drag_add" if additive else "shift_drag",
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
        return self.snapshot()

    def preview_active_interval(
        self,
        start_frame: int,
        end_frame: int,
    ) -> TimelineSelectionSnapshot:
        active = self._state.active
        if active is None:
            return self.snapshot()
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

    def commit_active_interval(
        self,
        start_frame: int,
        end_frame: int,
    ) -> TimelineSelectionSnapshot:
        active = self._state.active
        if active is None:
            return self.snapshot()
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
        return self.snapshot()

    def clear(self) -> TimelineSelectionSnapshot:
        self._state = IntervalSelectionState()
        return self.snapshot()

    def restore_snapshot(
        self,
        snapshot: TimelineSelectionSnapshot | None,
    ) -> TimelineSelectionSnapshot:
        if snapshot is None:
            self._state = IntervalSelectionState()
            return self.snapshot()
        self._state = replace(
            IntervalSelectionState(),
            active=snapshot.active,
            selections=snapshot.selections,
        )
        self._counter = max(self._counter, self._selection_counter(snapshot))
        return self.snapshot()

    def set_active(self, selection_id: str) -> TimelineSelectionSnapshot:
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
        return self.snapshot()

    def remove(self, selection_id: str) -> TimelineSelectionSnapshot:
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
        return self.snapshot()

    def update_metadata(
        self,
        selection_id: str,
        label: str,
        tags: tuple[str, ...],
        note: str,
    ) -> TimelineSelectionSnapshot:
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
        return self.snapshot()

    def apply_dataset_split(
        self,
        selection_id: str,
        split: str,
    ) -> TimelineSelectionSnapshot:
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
        return self.snapshot()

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
