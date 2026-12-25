"""Keep generated-program and Capture shutdown under the existing Lab owner."""
from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result


class CNCExecution(LiveJourneyExecution):
    def __init__(self, *args, **kwargs):
        from .localization import configure
        super().__init__(*args, before_selector=configure, **kwargs)
        self.completed.connect(lambda _: self._movie_report("passed"))
        self.failed.connect(lambda error, _: self._movie_report("failed", error))
        self.blocked.connect(lambda error, _: self._movie_report("blocked", error))

    def _movie_report(self, status, error=""):
        if hasattr(self, "recording"):
            from application_test_lab.guided_tour.io_utils import write_json
            write_json(self.output / "tour-report.json", {"scenario_id": self.scenario_id,
                "status": status, "error": error,
                "record_video": self.parameters.get("record_video", True),
                "scope": "universal_camera_calibration" if self.parameters.get("calibration_only") else "synthetic_cnc_and_screph_workflow"})

    def set_host(self, host):
        self.host = host
        if hasattr(self, "presentation"):
            self.presentation.set_host(host)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        result = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if result is not None:
            if hasattr(self, "recording"):
                self.recording.close()
            super()._finish(*result[:2], blocked=result[2])
