"""Aggregated timing diagnostics, with one bounded background writer per process."""

from __future__ import annotations

import atexit
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import threading
import time
import uuid


class _LogWriter:
    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self):
        self.queue = Queue(maxsize=32)
        self.thread = threading.Thread(
            target=self._run, name="mouse-track-diagnostics", daemon=True
        )
        self.thread.start()
        atexit.register(self.close)

    def submit(self, path: Path, record: dict) -> None:
        try:
            self.queue.put_nowait((path, record))
        except Full:
            # Diagnostics must never block sampling when storage is slow.
            pass

    def _run(self) -> None:
        while True:
            item = self.queue.get()
            if item is None:
                return
            path, record = item
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists() and path.stat().st_size >= self.MAX_BYTES:
                    path.replace(path.with_suffix(".previous.jsonl"))
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                # Recording remains usable when the diagnostic directory is unavailable.
                continue

    def close(self):
        try:
            self.queue.put_nowait(None)
        except Full:
            try:
                self.queue.get_nowait()
            except Empty:
                pass
            self.queue.put_nowait(None)
        self.thread.join(timeout=0.2)


_writer: _LogWriter | None = None


def write_record(path: Path, record: dict) -> None:
    global _writer
    if _writer is None:
        _writer = _LogWriter()
    _writer.submit(path, record)


class PerformanceMetrics:
    PERIOD_SECONDS = 5.0

    def __init__(self, path: Path, *, clock=time.perf_counter):
        self.path = path
        self.clock = clock
        self.session = uuid.uuid4().hex[:12]
        self.started = self.last_report = clock()
        self.counts = Counter()
        self.timings: dict[str, list[float]] = {}
        self.last_mouse = None
        self.last_source_timestamp = None

    def count(self, name: str, value: int = 1):
        self.counts[name] += value

    def measure(self, name: str, milliseconds: float):
        # count, total, maximum, counts over one frame and over 100ms.
        stat = self.timings.setdefault(name, [0, 0.0, 0.0, 0, 0])
        stat[0] += 1
        stat[1] += milliseconds
        stat[2] = max(stat[2], milliseconds)
        stat[3] += milliseconds > 33
        stat[4] += milliseconds > 100

    def reset_mouse_clock(self):
        self.last_mouse = self.last_source_timestamp = None

    def mouse_event(self, source_timestamp: int):
        now = self.clock()
        self.count("mouse_events")
        if self.last_mouse is not None:
            gap = (now - self.last_mouse) * 1000
            self.measure("mouse_delivery_gap_ms", gap)
            if source_timestamp and self.last_source_timestamp:
                source_gap = source_timestamp - self.last_source_timestamp
                if source_gap >= 0:
                    self.measure("mouse_source_gap_ms", source_gap)
                    self.measure("extra_delivery_delay_ms", max(0, gap - source_gap))
        if source_timestamp:
            self.count("timestamped_mouse_events")
        self.last_mouse, self.last_source_timestamp = now, source_timestamp

    def due(self) -> bool:
        return self.clock() - self.last_report >= self.PERIOD_SECONDS

    def snapshot(self, reason: str, state: dict) -> dict:
        now = self.clock()
        record = {
            "time": datetime.now(timezone.utc).isoformat(),
            "pid": os.getpid(),
            "session": self.session,
            "reason": reason,
            "session_seconds": round(now - self.started, 3),
            "period_seconds": round(now - self.last_report, 3),
            "counts": dict(self.counts),
            "timings": {
                name: {
                    "count": int(s[0]),
                    "mean_ms": round(s[1] / s[0], 3),
                    "max_ms": round(s[2], 3),
                    "over_33ms": int(s[3]),
                    "over_100ms": int(s[4]),
                }
                for name, s in self.timings.items()
            },
            "state": state,
        }
        self.counts.clear()
        self.timings.clear()
        self.last_report = now
        return record

    def flush(self, reason: str, state: dict):
        write_record(self.path, self.snapshot(reason, state))
