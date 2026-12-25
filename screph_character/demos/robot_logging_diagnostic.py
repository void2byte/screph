"""Opt-in lifecycle and artifact adapter for the single nav.logging consumer."""
from contextlib import contextmanager
import json
from time import perf_counter, process_time

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtTest import QTest
from shiboken6 import isValid

from application_test_lab.demo_gestures import click_widget
from application_test_lab.performance import PerformanceRecorder
from .robot_navigation_profile import NavigationProfile


class LoggingDiagnostic(QObject):
    TARGET = "nav.logging_settings_tab"
    MAX_CAPTURES = 512
    MAX_ARTIFACT_BYTES = 8 * 1024 * 1024

    def __init__(self, execution):
        super().__init__(execution)
        self.execution = execution
        self.path = execution.output / "logging-navigation-profile.json"
        self.profile = NavigationProfile(mouse_press=QTest.mousePress, mouse_release=QTest.mouseRelease,
                                         gesture_code=click_widget.__code__)
        self.performance = PerformanceRecorder()
        self.captures = 0
        self.phase_frames_dropped = 0
        self.open_phases = {}
        self.phases_incomplete_at_revoke = {}
        self.phase_samples_crossing_cutoff = {}
        self.started_at = None
        self.saved = False
        self.save_attempted = False
        self.closed = False
        self.error = ""
        self._connections = []
        execution.host.installEventFilter(self)
        for signal in (execution.destroyed, execution.host.destroyed, QCoreApplication.instance().aboutToQuit):
            callback = lambda *_: self.revoke("owner_closed")
            signal.connect(callback)
            self._connections.append((signal, callback))

    def start(self):
        if self.closed:
            raise RuntimeError("Logging navigation diagnostic is already closed")
        self.started_at = self.execution.clock.elapsed()
        self.profile.start()

    def eventFilter(self, watched, event):
        if watched is self.execution.host and event.type() == QEvent.Type.Close:
            self.revoke("host_close")
        return False

    @contextmanager
    def capture_phase(self, name):
        if not self.profile.active:
            yield
            return
        if name == "actor_tick":
            self.captures += 1
            if self.captures > self.MAX_CAPTURES:
                self.phase_frames_dropped += 1
        if self.captures > self.MAX_CAPTURES:
            yield
            return
        self.open_phases[name] = self.open_phases.get(name, 0)+1
        wall, cpu, failed = perf_counter(), process_time(), False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            elapsed_wall, elapsed_cpu = perf_counter()-wall, process_time()-cpu
            self.open_phases[name] -= 1
            if not self.open_phases[name]:
                del self.open_phases[name]
            if self.closed or not self.profile.active:
                # A nested Qt close can finish this context after cancellation.
                # Never count cleanup time as a phase inside the profile window.
                self.phase_samples_crossing_cutoff[name] = self.phase_samples_crossing_cutoff.get(name, 0)+1
            else:
                self.performance.observe("robot.logging."+name, elapsed_wall*1000, failed=failed)
                self.performance.observe("robot.logging."+name+".cpu", elapsed_cpu*1000, failed=failed)

    def revoke(self, reason):
        """Release only diagnostic ownership; never serialize or touch disk."""
        if self.closed:
            return
        self.closed = True
        try:
            self.profile.stop(reason)
            self.phases_incomplete_at_revoke = dict(self.open_phases)
        except Exception as exc:
            self.error = type(exc).__name__ + ": " + str(exc)[:500]
        finally:
            if isValid(self.execution.host) and isValid(self):
                self.execution.host.removeEventFilter(self)
            for signal, callback in self._connections:
                try:
                    signal.disconnect(callback)
                except (RuntimeError, TypeError):
                    pass
            self._connections.clear()

    def save_after_cleanup(self):
        """Called by the existing scenario cleanup after input/runtime teardown.

        Owner destruction without that safe boundary intentionally leaves the
        artifact unsaved; shutdown must never wait for diagnostic JSON or I/O.
        """
        if self.save_attempted:
            return
        self.save_attempted = True
        try:
            if not self.closed or self.profile.active:
                raise RuntimeError("Revoke logging diagnostics before saving after cleanup")
            document = self.profile.report()
            document.update(target=self.TARGET, active_clock_start=self.started_at,
                            recorder_phases=self.performance.report(),
                            recorder_phase_limit=self.MAX_CAPTURES,
                            recorder_phase_frames_dropped=self.phase_frames_dropped,
                            recorder_phases_incomplete_at_revoke=self.phases_incomplete_at_revoke,
                            recorder_phase_samples_crossing_cutoff=self.phase_samples_crossing_cutoff,
                            recorder_phases_incomplete_at_save=dict(self.open_phases))
            payload = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
            if len(payload) > self.MAX_ARTIFACT_BYTES:
                raise RuntimeError("Logging diagnostic artifact exceeds byte budget")
            self.path.write_bytes(payload)
            self.saved = True
        except Exception as exc:
            self.error = type(exc).__name__ + ": " + str(exc)[:500]

    def receipt(self):
        return {"enabled": True, "path": str(self.path), "saved": self.saved,
                "save_attempted": self.save_attempted,
                "reason": self.profile.reason, "error": self.error or self.profile.error,
                "active": self.profile.active, "baseline_fps": False}
