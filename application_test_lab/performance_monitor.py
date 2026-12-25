"""Per-scenario process resources and GUI responsiveness, sampled by Qt."""

import os
import platform
from time import perf_counter, process_time

import psutil
from PySide6.QtCore import QObject, QTimer, qVersion

from utils.platform_info import platform_description


class PerformanceMonitor(QObject):
    INTERVAL_MS = 100

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(self.INTERVAL_MS)
        self.timer.timeout.connect(self._sample)
        self.recorder = None
        self.process = psutil.Process(os.getpid())

    def start(self, recorder):
        self.recorder = recorder
        self.started = self.last_tick = perf_counter()
        self.cpu = process_time()
        self.rss = self.peak_rss = self.process.memory_info().rss
        self.samples = 1
        self.timer.start()

    def _sample(self):
        now = perf_counter()
        # A normal 100 ms heartbeat is not a 100 ms freeze. Track its lateness.
        self.recorder.observe("gui.heartbeat_lateness", max(0.0, (now-self.last_tick)*1000-self.INTERVAL_MS))
        self.last_tick = now
        self.peak_rss = max(self.peak_rss, self.process.memory_info().rss)
        self.samples += 1

    def finish(self):
        self.timer.stop()
        if self.recorder is None:
            return None
        self._sample()  # Includes a final blocked segment even before Qt dispatches a tick.
        wall, cpu = (perf_counter()-self.started)*1000, (process_time()-self.cpu)*1000
        recorder, self.recorder = self.recorder, None
        recorder.observe("scenario.wall", wall)
        recorder.observe("scenario.cpu", cpu)
        recorder.observe("scenario.cpu_one_core", 100*cpu/max(wall, .001), unit="%")
        recorder.observe("process.rss_peak_sampled", self.peak_rss/1048576, unit="MiB")
        recorder.observe("process.rss_growth", (self.process.memory_info().rss-self.rss)/1048576, unit="MiB")
        report = recorder.report()
        report["environment"] = {"platform": platform_description(), "python": platform.python_version(),
                                 "qt": qVersion(), "logical_cpus": os.cpu_count(),
                                 "sampling_interval_ms": self.INTERVAL_MS, "rss_samples": self.samples,
                                 "scope": "managed Screph process; CPU includes its threads, excludes child processes"}
        return report
