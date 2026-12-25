"""Session montage transactions sharing the project's prepared Undo/Redo stack."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy

from PySide6.QtCore import QObject

from screen_selector.selector.application.undo.project_command import (
    CommandMetadata, ProjectCommand, TransitionDirection, TransitionPreparationError,
)
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService


class _TimelineEditCommand(ProjectCommand):
    def __init__(self, history, *, before, after, label, generation):
        self._history = history
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = True
        # Never render a million-frame PTS map or enumerate pixel data just to
        # estimate a command's memory cost on the GUI thread.
        frames = (before["model"]["frames"], after["model"]["frames"])
        estimated = 512 + sum(len(state.captured_keys) * 24 + len(state.specs) * 128 for state in frames)
        super().__init__(CommandMetadata(label=label, project_generation=generation,
                                         origin="user", estimated_bytes=estimated))

    def _prepare_transition(self, direction):
        state = self._before if direction is TransitionDirection.UNDO else self._after
        try:
            self._history.validate(state)
        except (RuntimeError, OSError) as error:
            raise TransitionPreparationError(str(error)) from error

    def _apply_prepared_transition(self, direction, prepared_payload):
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            return
        self._history.restore(self._before if direction is TransitionDirection.UNDO else self._after)

    def _rollback_failed_transition(self, direction, error):
        self._history.restore(self._after if direction is TransitionDirection.UNDO else self._before)


class CaptureTimelineEditHistory(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._local_service = None
        self._editing = False

    @property
    def service(self):
        window = self._owner.parent_widget.window()
        service = getattr(window, "project_undo_service", None)
        if service is not None:
            return service
        if self._local_service is None:
            self._local_service = ProjectUndoService(undo_limit=100, parent=self)
        return self._local_service

    def capture(self):
        return {"model": self._owner.model.capture_edit_state(),
                "view": self._owner.view.capture_timeline_edit_state()}

    def validate(self, state):
        owner = self._owner
        if (owner._cleanup_started or owner.is_recording() or owner.is_paused()
                or owner.source_controller.is_stream_active or owner.has_pending_media_import()
                or owner._has_active_video_cut_worker()):
            raise RuntimeError(self.tr("Остановите запись и изменение источников перед отменой монтажа."))
        owner.model.frame_manager.validate_session_state(state["model"]["frames"])

    @contextmanager
    def edit(self, label):
        if self._editing:
            raise RuntimeError("Nested timeline montage transactions are not supported")
        owner = self._owner
        before = self.capture()
        before["persist_external"] = bool(before["model"]["frames"].specs)
        revision = owner.model.frame_manager.timeline_revision
        self._editing = True
        owner.view.set_timeline_edit_replaying(True)
        try:
            yield
            if owner.model.frame_manager.timeline_revision == revision:
                return
            after = self.capture()
            after["persist_external"] = before["persist_external"]
            service = self.service
            result = service.execute(_TimelineEditCommand(
                self, before=before, after=after, label=label,
                generation=service.project_generation,
            ))
            if not result.ok:
                raise RuntimeError(result.message)
        except Exception:
            if owner.model.frame_manager.timeline_revision != revision:
                self.restore(before)
            raise
        finally:
            owner.view.set_timeline_edit_replaying(False)
            self._editing = False

    def restore(self, state):
        self.validate(state)
        owner = self._owner
        owner.playback_controller.stop_playback()
        owner.view.set_timeline_edit_replaying(True)
        try:
            owner.model.restore_edit_state(state["model"])
            owner.view.restore_timeline_edit_state(deepcopy(state["view"]))
            if state.get("persist_external", False):
                if not owner.source_controller.commit_virtual_timeline_edit():
                    owner.view.show_warning_message(self.tr(
                        "Состояние монтажа восстановлено в сессии, но не сохранено в настройках."))
            count = owner.model.get_frame_count()
            owner.view.update_timeline(owner.model.get_current_frame_number(), count)
            owner._selected_timeline_track_item = {}
            if count:
                owner._sync_preview_to_current_frame()
            else:
                owner.view.clear_preview()
            owner._update_action_cv_input_availability()
        finally:
            owner.view.set_timeline_edit_replaying(self._editing)
