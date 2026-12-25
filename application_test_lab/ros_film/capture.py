"""Own one real ROS snapshot appended to an initially empty Capture timeline."""
from copy import deepcopy
from dataclasses import asdict

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope


class RosSnapshotScope(OwnedPhotoCaptureScope):
    def __init__(self, ex):
        super().__init__(ex, audit_name="ros_film_capture")
        self.claimed = False

    def claim(self):
        self._require_idle()
        if self.claimed or self.widget.get_frame_count() != 1 or self.frames.get_timeline_media_source_specs():
            raise RuntimeError("Capture did not receive exactly one owned ROS snapshot")
        self._owned_binding = self._binding()
        self._owned_source_settings = self._settings_binding()
        self.claimed = True

    def close(self):
        if self.closed:
            return
        if not self.claimed:
            return super().close()
        try:
            self.close_framing()
            if self.ex.panel.context_ports.jobs.is_running:
                raise RuntimeError("CV has not stopped before ROS snapshot cleanup")
            self._require_idle()
            if self._binding() != self._owned_binding or self._settings_binding() != self._owned_source_settings:
                raise RuntimeError("ROS snapshot ownership changed; refusing to clear foreign Capture")
            self.capture.clear_project_timeline()
            if not self.settings.update_source_settings(**deepcopy(self._original_settings)):
                raise RuntimeError("Capture source settings could not be restored")
            self.capture.apply_timeline_selection_snapshot(deepcopy(self._original_selection))
            self._require_empty()
            if (asdict(self.settings.source_settings) != self._original_settings
                    or self.widget.get_timeline_selection_snapshot() != self._original_selection):
                raise RuntimeError("Capture snapshot state was not restored")
            self.closed = True
        except Exception:
            self.ex.context.session_tainted = True
            raise
