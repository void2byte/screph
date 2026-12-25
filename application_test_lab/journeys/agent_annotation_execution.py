"""Drain Agent and Learning workers before restoring the demonstration scene."""

from time import monotonic

from PySide6.QtCore import QTimer

from .base import LiveJourneyExecution


class AgentAnnotationExecution(LiveJourneyExecution):
    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            voice.stop()
        self.timer.stop()
        owner = getattr(self, "annotation_owner", None)
        window = getattr(self, "annotation_window", None)
        if not getattr(self, "_annotation_draining", False):
            self._annotation_draining = True
            self._annotation_deadline = monotonic() + 8
            recording = getattr(self, "annotation_recording", None)
            if recording is not None:
                recording.end_step()
            if window is not None and (error or window.is_chat_busy()):
                window.stop_task()
            if owner is not None:
                owner.close()
                owner.catalog_jobs.cancel()
        busy = bool(window is not None and window.is_chat_busy()) or bool(
            owner is not None and any(job.is_running for job in
                                     (owner.jobs, owner.preview_jobs, owner.catalog_jobs))
        )
        if busy and monotonic() < self._annotation_deadline:
            if not getattr(self, "_annotation_drain_scheduled", False):
                self._annotation_drain_scheduled = True

                def resume():
                    self._annotation_drain_scheduled = False
                    self._finish(error, details, blocked=blocked)

                QTimer.singleShot(50, resume)
            return
        if busy:
            # This disposable process must be restarted. Never restore live
            # owner state while an unacknowledged worker can still publish.
            self.context.session_tainted = True
            self.retain_project = True
            self.cleanup.pop_all()
            self.final_evidence["cleanup_requires_process_restart"] = True
            error = f"{error}; Agent/Learning worker did not stop before cleanup".lstrip("; ")
            blocked = False
            recording = getattr(self, "annotation_recording", None)
            if recording is not None:
                recording.close()
            presentation = getattr(self, "annotation_presentation", None)
            if presentation is not None:
                presentation.close()
        elif owner is not None and owner.dialog is not None:
            owner.dialog.close()
        super()._finish(error, details, blocked=blocked)
