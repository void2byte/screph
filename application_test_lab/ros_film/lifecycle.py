"""Shared cooperative cleanup for the functional ROS route and its film."""
from time import monotonic

from PySide6.QtCore import QTimer


class RosWorkflowCleanup:
    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        action_speech = getattr(self, "ros_action_speech", None)
        if action_speech is not None:
            action_speech.close()
        code_cleanup = getattr(self, "ros_code_window_cleanup", None)
        if code_cleanup is not None and not getattr(self, "_code_drain_finished", False):
            if not hasattr(self, "_code_drain_deadline"):
                self._code_drain_deadline = monotonic() + 45
                self.timer.stop()
                self.set_host(self.selector)
            if code_cleanup.poll():
                self._code_drain_finished = True
            elif monotonic() < self._code_drain_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            else:
                self._code_drain_finished = True
                self.context.session_tainted = True
                error = (error + "; Code window cleanup timed out").lstrip("; ")
        external = getattr(getattr(self, "ros_navigation", None), "external", None)
        if external is not None and external.jobs.is_running:
            if not hasattr(self, "_external_start_deadline"):
                self._external_start_deadline = monotonic() + 20
                self.timer.stop()
                external.jobs.cancel("ROS film cancelled")
                external.session.request_close()
            if monotonic() < self._external_start_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            error = (error + "; external ROS startup cleanup timed out").lstrip("; ")
        delegation = getattr(self, "cv_delegation", None)
        if delegation is not None and not delegation.cleanup_ready():
            if not hasattr(self, "_cv_drain_deadline"):
                self._cv_drain_deadline = monotonic() + 25
                self.timer.stop()
                delegation.request_close()
            if monotonic() < self._cv_drain_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            error = (error + "; CV delegation cleanup timed out").lstrip("; ")
        navigation = getattr(self, "ros_navigation", None)
        if navigation is not None:
            if not hasattr(self, "_ros_finish"):
                self._ros_finish = (error, details, blocked)
                self._ros_finish_deadline = monotonic() + 20
                self.timer.stop()
                narration = getattr(self, "demo_narration", None)
                if narration is not None:
                    narration.stop()
                recording = getattr(self, "recording", None)
                if recording is not None:
                    try:
                        recording.close()
                    except Exception as failure:
                        error = (error + "; recording cleanup: " + str(failure)).lstrip("; ")
                        self._ros_finish = (error, details, False)
                navigation.request_close()
            if not navigation.cleanup_ready():
                if monotonic() < self._ros_finish_deadline:
                    QTimer.singleShot(50, lambda: self._finish(*self._ros_finish[:2],
                                                              blocked=self._ros_finish[2]))
                    return
                self.context.session_tainted = True
                error = (error + "; ROS film child cleanup timed out").lstrip("; ")
                blocked = False
            self.final_evidence["ros_cleanup"] = navigation.cleanup_evidence()
            cleanup_error = self.final_evidence["ros_cleanup"]["error"]
            if cleanup_error:
                error = (error + "; " + cleanup_error).lstrip("; ")
                blocked = False
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        qualification = self.final_evidence.get("qualification")
        if qualification is not None:
            if self.cancel_requested:
                qualification[self.qualification_key] = "cancelled"
            elif outcome[0]:
                qualification[self.qualification_key] = "blocked" if outcome[2] else "failed"
        super()._finish(outcome[0], outcome[1], blocked=outcome[2])

