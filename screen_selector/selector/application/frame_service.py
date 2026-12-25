"""Present Capture selection and publish explicitly requested screenshots."""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox

from ui_common.non_blocking_dialogs import show_non_blocking_message_box


@dataclass(frozen=True)
class _FrameIdentity:
    project_id: str
    project_generation: int
    source_revision: int
    timeline_id: str
    timeline_revision: int
    source_generation: int
    current_frame: int
    source_ref: str = ""
    frame_ref: str = ""


FINISHED_IMPORT_STATES = frozenset({"ready", "completed", "failed", "error", "cancelled"})


class SelectorFrameService(QObject):
    """Capture owns pixels and timeline; opening only presents its selection."""

    startup_completed = Signal(bool)

    def __init__(self, main_window, *, startup_pending: bool = False):
        super().__init__(main_window)
        self.window = main_window
        self.capture = main_window.screen_capture_widget
        self.screenshots = main_window.screenshot_service
        self._startup_pending = startup_pending
        self._waiting_for_media = False
        self._capture_after_startup = False
        self._frozen_target = None
        self._capture_identity = None
        self._replace_external = False
        self._confirmation_pending = False
        self._prepare_pending = False
        self._request_generation = 0
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self.show_opening_frame)
        self.capture.media_import_state_changed.connect(self._on_media_import_state_changed)
        self.screenshots.screenshot_ready.connect(self._on_screenshot_ready)
        self.screenshots.screenshot_failed.connect(self._on_screenshot_failed)
        self.screenshots.screenshot_cancelled.connect(self._on_screenshot_cancelled)

    @property
    def startup_pending(self) -> bool:
        return self._startup_pending

    def complete_startup(self, *, restore_ok: bool) -> None:
        self._startup_pending = False
        if restore_ok:
            self.show_opening_frame()
        else:
            self.capture.report_project_timeline_restore_failure(
                self.tr("Не удалось загрузить проект при открытии Selector")
            )
            self.cancel_pending_capture()
        self.startup_completed.emit(restore_ok)

    def _is_closed(self) -> bool:
        return bool(getattr(self.window, "_selector_close_accepted", False)
                    or getattr(self.window, "_selector_closing", False))

    def _can_capture(self) -> bool:
        return (
            not self._is_closed()
            and not self._startup_pending
            and not self.capture.is_media_import_pending()
            and not self.capture.is_acquiring_frames()
        )

    def _frame_manager(self):
        return self.capture.controller.model.frame_manager

    def _source_identity(self) -> _FrameIdentity:
        canvas = self.window.canvas_controller
        manager = self._frame_manager()
        source_ref = frame_ref = ""
        if self.capture.get_frame_count() > 0:
            ref = manager.timeline_mapping_service().resolve_placement(manager.current_frame).source_frame_ref
            source_ref = f"{ref.asset_id}@{ref.asset_revision_id}"
            ordinal = ref.source_frame_ordinal
            frame_ref = f"{source_ref}:{'' if ordinal is None else int(ordinal)}"
        return _FrameIdentity(
            project_id=canvas.data_manager.current_project_id,
            project_generation=canvas._project_generation,
            source_revision=canvas.source_revision,
            timeline_id=manager.timeline_id,
            timeline_revision=manager.timeline_revision,
            source_generation=manager.external_source_generation,
            current_frame=manager.current_frame,
            source_ref=source_ref,
            frame_ref=frame_ref,
        )

    def _matches_identity(self, identity: _FrameIdentity) -> bool:
        current = self._source_identity()
        if replace(current, source_revision=identity.source_revision) != identity:
            return False
        if current.source_revision == identity.source_revision:
            return True
        source = getattr(self.window.canvas_controller, "image_source", None)
        context = getattr(getattr(source, "context", None), "metadata", {})
        preview = context.get("preview_timeline_context", {})
        return (
            bool(identity.source_ref)
            and preview.get("timeline_id") == identity.timeline_id
            and preview.get("timeline_revision") == identity.timeline_revision
            and preview.get("frame_index") == identity.current_frame
            and preview.get("source_ref") == identity.source_ref
            and preview.get("frame_ref") == identity.frame_ref
            and source.source_ref == identity.source_ref
            and source.frame_ref == identity.frame_ref
        )

    def cancel_pending_capture(self) -> None:
        self._request_generation += 1
        self._confirmation_pending = False
        self._prepare_pending = False
        self._capture_after_startup = False
        self._frozen_target = None
        self._capture_identity = None
        self.screenshots.cancel_pending_screenshot()

    def show_opening_frame(self) -> None:
        if self._is_closed() or self._startup_pending:
            return
        if self.capture.is_media_import_pending():
            self._waiting_for_media = True
            return
        self._waiting_for_media = False
        if self.capture.get_frame_count() > 0:
            self.capture.show_current_frame()
        if self._capture_after_startup:
            self._capture_after_startup = False
            self.request_explicit_capture()

    def request_explicit_capture(self) -> bool:
        if self._is_closed() or self._prepare_pending:
            return False
        if self._confirmation_pending or self._capture_identity is not None:
            return False
        if self._frozen_target is None:
            return self.prepare_explicit_capture(
                on_finished=lambda prepared: self._request_prepared_capture() if prepared else None,
            )
        return self._request_prepared_capture()

    def _request_prepared_capture(self) -> bool:
        if self._is_closed() or self._frozen_target is None:
            return False
        if self._startup_pending:
            self._capture_after_startup = True
            return True
        if not self._can_capture():
            self.window.update_status_bar(self.tr(
                "Дождитесь завершения импорта или остановите запись перед снимком."
            ))
            self._frozen_target = None
            return False
        identity = self._source_identity()
        if self._frame_manager().has_external_source():
            self._confirmation_pending = True
            generation = self._request_generation

            def confirmed(result: int) -> None:
                if generation != self._request_generation:
                    return
                self._confirmation_pending = False
                if (
                    result == QMessageBox.StandardButton.Yes
                    and self._can_capture()
                    and self._matches_identity(identity)
                ):
                    self._request_capture(identity, replace_external=True)
                else:
                    self._frozen_target = None

            show_non_blocking_message_box(
                self.window,
                icon=QMessageBox.Icon.Question,
                title=self.tr("Заменить файловый таймлайн?"),
                text=self.tr(
                    "Снимок экрана заменит подключённые файловые источники таймлайна. "
                    "Продолжить?"
                ),
                buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                default_button=QMessageBox.StandardButton.No,
                on_button=confirmed,
            )
            return True
        return self._request_capture(identity, replace_external=False)

    def prepare_explicit_capture(self, *, on_finished=None) -> bool:
        """Run the foreground freeze before any launcher show/activation."""
        if self._is_closed() or self._prepare_pending:
            return False
        if self._frozen_target is not None:
            if on_finished is not None:
                on_finished(True)
            return True
        self._prepare_pending = True
        generation = self._request_generation
        identity = None if self._startup_pending else self._source_identity()

        def prepared(target) -> None:
            if generation != self._request_generation or self._is_closed():
                return
            self._prepare_pending = False
            valid = target is not None and (identity is None or self._matches_identity(identity))
            self._frozen_target = target if valid else None
            if target is not None and not valid:
                self.window.update_status_bar(self.tr("Не удалось подготовить снимок экрана. Повторите запрос."))
            if on_finished is not None:
                on_finished(valid)

        accepted = self.screenshots.prepare_screenshot_target(prepared)
        if not accepted:
            self._prepare_pending = False
        return accepted

    def _request_capture(self, identity: _FrameIdentity, *, replace_external: bool) -> bool:
        self._capture_identity = identity
        self._replace_external = replace_external
        accepted = self.screenshots.request_screenshot(
            should_capture=lambda: self._can_capture() and self._matches_identity(identity),
            frozen_target=self._frozen_target,
        )
        self._frozen_target = None
        if not accepted:
            self._capture_identity = None
        return accepted

    def _on_media_import_state_changed(self, payload: object) -> None:
        if self._is_closed() or not isinstance(payload, dict):
            return
        state = payload.get("state")
        if state in {"checking", "preparing_first_frame", "committing", "loading"}:
            self._waiting_for_media = True
            self._resume_timer.stop()
            if not self._startup_pending:
                self.cancel_pending_capture()
        elif self._waiting_for_media and state in FINISHED_IMPORT_STATES:
            self._waiting_for_media = False
            if state in {"ready", "completed"}:
                # SourceController publishes ready before restoring selected focus.
                self._resume_timer.start(0)
            else:
                self.cancel_pending_capture()

    def _on_screenshot_ready(self, pixmap) -> None:
        identity = self._capture_identity
        self._capture_identity = None
        if identity is None or not self._can_capture() or not self._matches_identity(identity):
            return
        if not self.capture.add_captured_frame(
            pixmap,
            metadata=self.screenshots.get_last_capture_context_hint(),
            replace_external=self._replace_external,
        ):
            self.window.update_status_bar(self.tr("Не удалось добавить снимок на таймлайн."))
            return
        signal = getattr(self.window, "screenshot_captured", None)
        if signal is not None:
            signal.emit()

    def _on_screenshot_failed(self, _reason: str) -> None:
        self._capture_identity = None

    def _on_screenshot_cancelled(self) -> None:
        self._capture_identity = None
