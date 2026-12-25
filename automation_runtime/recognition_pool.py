"""Bound the server's concurrent CV work without queuing a whole frame ahead of another caller."""

from __future__ import annotations

from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable
import logging
import os
import threading
import time

STALL_SECONDS = 0.250
# One response map and its working buffers per job, not per queued template.
DEFAULT_LANES = min(8, max(2, (os.cpu_count() or 4) // 2))


@dataclass(eq=False)
class _Request:
    info: dict
    function: Callable[[int], object]
    subjects: list
    deadline: float
    results: list = field(init=False)
    count: int = field(init=False)
    completed: threading.Event = field(default_factory=threading.Event)
    next_index: int = 0
    running: int = 0
    idle_since: float = field(default_factory=time.perf_counter)
    waiting: float = 0.0
    changed: threading.Event = field(default_factory=threading.Event)
    reported: float | None = None
    error: BaseException | None = None

    @property
    def owner(self):
        return self.info["client"], self.info["session"]

    def describe(self, index):
        return dict(self.info, job=index, subject=str(self.subjects[index])[:96], jobs=self.count)

    def __post_init__(self):
        self.count = len(self.subjects)
        self.results = [None] * self.count


class PoolStopped(Exception):
    """The owner no longer admits new calls."""


class RecognitionPool:
    """Let one caller use every free lane. At each completion prefer the least served active client.

    Only workers pull jobs; an incoming batch never fills an executor queue with its entire list.
    Break ties by the last dispatch. The caller retains its inputs until every started job finishes.
    """

    def __init__(self, lanes=DEFAULT_LANES, *, on_wait=None):
        if type(lanes) is not int or lanes < 1:
            raise ValueError("Expected a positive CV worker count")
        self._threads = ThreadPoolExecutor(max_workers=lanes, thread_name_prefix="recognition-cv")
        self._lanes = lanes
        self._guard = threading.Lock()
        self._pending = deque()
        self._active = Counter()
        self._jobs = {}
        self._on_wait = on_wait
        self._workers = 0
        self._closed = False

    def status(self):
        with self._guard:
            return dict(
                limit=self._lanes, active=len(self._jobs), clients=len(self._active), pending=len(self._pending)
            )

    def close(self):
        with self._guard:
            self._closed = True
        self._threads.shutdown(wait=True)

    def evaluate(self, info, subjects, function, deadline):
        """Return ordered results and seconds spent with no job in flight (never sum overlapping waits)."""
        count = len(subjects)
        if count == 0:
            return [], 0.0
        request = _Request(info, function, subjects, deadline)
        with self._guard:
            if self._closed:
                raise PoolStopped()
            self._pending.append(request)
            for _ in range(min(count, self._lanes - self._workers)):
                self._threads.submit(self._drain)
                self._workers += 1
        self._observe(request)
        if not request.completed.wait(max(0.0, deadline - time.perf_counter())):
            with self._guard:
                if request in self._pending:
                    self._pending.remove(request)
                    if not request.running:
                        request.waiting += time.perf_counter() - request.idle_since
                        request.completed.set()
            # A native computation which already started still owns the frame and revision.
            request.completed.wait()
        if request.error is not None:
            raise request.error
        for index in range(request.next_index, count):
            request.results[index] = {"error": "deadline_exceeded"}
        return request.results, request.waiting

    def _observe(self, request):
        """Report a continuous stall while it is happening, including one ending in a timeout."""
        if self._on_wait is None:
            return
        while not request.completed.is_set():
            with self._guard:
                if request.completed.is_set():
                    return
                if request.running or request.idle_since == request.reported:
                    delay = request.deadline - time.perf_counter()
                else:
                    delay = min(request.idle_since + STALL_SECONDS, request.deadline) - time.perf_counter()
                request.changed.clear()
                if delay <= 0:
                    if time.perf_counter() >= request.deadline:
                        return
                    request.reported = request.idle_since
                    # A cold worker start can itself take 250 ms on a heavily loaded host.
                    # Only attribute a stall to CV contention when every lane is actually busy.
                    if len(self._jobs) < self._lanes:
                        continue
                    record = self._snapshot(request)
                else:
                    record = None
            if record:
                try:
                    self._on_wait(record)
                except Exception:
                    logging.getLogger(__name__).exception("Could not record recognition stall")
            else:
                request.changed.wait(delay)

    def _snapshot(self, request=None):
        """Under _guard. Copy metadata only; never retain an image or an executor for the panel."""
        now = time.perf_counter()
        busy = []
        for tid, (batch, slot, since) in self._jobs.items():
            busy.append(
                dict(
                    batch.describe(slot),
                    thread=tid,
                    elapsed_ms=round((now - since) * 1000, 2),
                    client_workers=self._active[batch.owner],
                )
            )
        data = dict(
            server_pid=os.getpid(),
            logical_cpus=os.cpu_count(),
            workers=self._lanes,
            busy=busy,
            pending_requests=len(self._pending),
            pending_jobs=sum(b.count - b.next_index for b in self._pending),
        )
        if request is not None:
            data.update(
                waiting=request.describe(request.next_index),
                waiting_ms=round((now - request.idle_since) * 1000, 3),
                occupied_by_one_other_client=(
                    len(busy) == self._lanes and len(self._active) == 1 and request.owner not in self._active
                ),
            )
        else:
            data["waiting_clients"] = [
                dict(b.describe(b.next_index), elapsed_ms=round((now - b.idle_since) * 1000, 2))
                for b in self._pending
                if not b.running
            ]
        return data

    def snapshot(self):
        with self._guard:
            return self._snapshot()

    def _drain(self):
        while True:
            with self._guard:
                if not self._pending:
                    self._workers -= 1
                    return
                req = min(self._pending, key=lambda r: self._active[r.owner])
                self._pending.remove(req)
                now = time.perf_counter()
                if not req.running:
                    req.waiting += now - req.idle_since
                    req.changed.set()
                if now >= req.deadline:
                    if not req.running:
                        req.completed.set()
                        req.changed.set()
                    continue
                index = req.next_index
                req.next_index += 1
                req.running += 1
                self._active[req.owner] += 1
                self._jobs[threading.get_native_id()] = (req, index, now)
                if req.next_index < req.count:
                    self._pending.append(req)
            try:
                req.results[index] = req.function(index)
            except BaseException as exc:
                # The handler owns propagation. Never strand a waiter when a worker fails.
                with self._guard:
                    req.error = exc
                    if req in self._pending:
                        self._pending.remove(req)
            finally:
                with self._guard:
                    del self._jobs[threading.get_native_id()]
                    self._active[req.owner] -= 1
                    if not self._active[req.owner]:
                        del self._active[req.owner]
                    req.running -= 1
                    if not req.running:
                        req.changed.set()
                        if req not in self._pending:
                            req.completed.set()
                        else:
                            req.idle_since = time.perf_counter()
                del req
