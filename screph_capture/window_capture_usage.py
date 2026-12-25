"""Acquisition leases for consumers of one retained selection session."""
from __future__ import annotations

import threading


class WindowCaptureUsage:
    """Suspend native acquisition only after the final consumer releases it.

    Selection and provider cleanup belong to the session/registry. A lease is
    transient use of pixels, with no authority to select or recreate a claim.
    Queueing suspension while holding the lock puts it before a later user's
    capture request. No lease release waits for native I/O.
    """

    def __init__(self, session):
        self.session = session
        self._lock = threading.Lock()
        self._tokens = set()
        self._suspension = None

    def acquire(self):
        token = object()
        with self._lock:
            self._tokens.add(token)
        return token

    def release(self, token):
        if token is None:
            return None
        with self._lock:
            if token not in self._tokens:
                return None
            self._tokens.remove(token)
            if not self._tokens:
                self._suspension = self.session.suspend_capture()
                return self._suspension
        return None

    def snapshot(self):
        with self._lock:
            result = self._suspension.poll() if self._suspension is not None else None
            return {
                "users": len(self._tokens),
                "suspend_pending": self._suspension is not None and result is None,
                "suspend_error": result.error_code if result is not None and not result.ok else "",
            }
