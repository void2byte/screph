"""Short-lived recognition results. Never retain client images or borrowed buffers."""
from __future__ import annotations

from collections import OrderedDict
import json
import threading

from vision.recognition_options import REUSE_DEFAULTS, is_valid_reuse_value


def reuse_options(values=None) -> dict:
    """Resolve and validate one service policy at startup, before accepting requests."""
    options = dict(REUSE_DEFAULTS)
    if values is not None:
        for name, value in values.items():
            if name not in REUSE_DEFAULTS or not is_valid_reuse_value(name, value):
                raise ValueError(f"Invalid recognition reuse setting: {name}")
            options[name] = value
    return options


class ResultCache:
    """Bounded, process-local LRU shared by service lanes. Keys include the CV session."""

    def __init__(self, clock, lifetime, *, capacity, max_bytes):
        self._clock, self._lifetime = clock, lifetime
        self._capacity, self._max_bytes = capacity, max_bytes
        self._lock = threading.Lock()
        self._entries = OrderedDict()
        self._size = 0
        self._closed = False

    def close(self):
        with self._lock:
            self._closed = True
            self._entries.clear()
            self._size = 0

    def _expire(self, now):
        while self._entries:
            used, data = next(iter(self._entries.values()))
            if now - used < self._lifetime:
                break
            self._entries.popitem(last=False)
            self._size -= len(data)

    def get(self, key):
        with self._lock:
            now = self._clock()
            self._expire(now)
            if key not in self._entries:
                return None
            _, data = self._entries.pop(key)
            self._entries[key] = now, data
        return json.loads(data)

    def discard(self, key):
        with self._lock:
            if key in self._entries:
                self._size -= len(self._entries.pop(key)[1])

    def put(self, key, value):
        # Store only wire data, detached from both the worker and the caller.
        data = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
        if len(data) > self._max_bytes:
            return
        with self._lock:
            if self._closed:
                return
            now = self._clock()
            self._expire(now)
            if key in self._entries:
                self._size -= len(self._entries.pop(key)[1])
            self._entries[key] = now, data
            self._size += len(data)
            while len(self._entries) > self._capacity or self._size > self._max_bytes:
                self._size -= len(self._entries.popitem(last=False)[1][1])
