"""Exact, scoped expectations for deliberately exercised failure paths."""

from contextlib import contextmanager
from threading import RLock


class Expectations:
    def __init__(self):
        self._items = []
        self._lock = RLock()

    @contextmanager
    def expect(self, kind, message, *, count=1):
        if not kind or not message or not 1 <= count <= 100:
            raise ValueError("Expected observations require a kind, text and bounded count")
        item = {"kind": kind, "message": message, "count": count, "observed": 0}
        with self._lock:
            self._items.append(item)
        try:
            yield item
            if item["observed"] != count:
                raise AssertionError(f"Expected {count} {kind} observations; got {item['observed']}: {message}")
        finally:
            with self._lock:
                self._items.remove(item)

    def consume(self, kind, message):
        with self._lock:
            for item in reversed(self._items):
                if item["kind"] == kind and item["message"] in message and item["observed"] < item["count"]:
                    item["observed"] += 1
                    return True
        return False
