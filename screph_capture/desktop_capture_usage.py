"""Scoped users of one controller-owned desktop capture session."""
import threading


class DesktopCaptureUsage:
    """Keep one latest-frame owner warm briefly after an explicit screenshot."""

    def __init__(self, session, *, warm_seconds=5.0):
        self.session = session
        self.warm_seconds = warm_seconds
        self._lock = threading.RLock()
        self._users = set()
        self._generation = 0
        self._key = None
        self._timer = None
        self._timer_token = 0
        self._closing = None
        self._closed = False
        self._error = ""

    def lease(self, *, fps=4, backend_id=None):
        return DesktopCaptureLease(self, fps, backend_id or self.session.backend_id)

    def _cancel_timer(self):
        self._timer_token += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def prepare(self, lease, rect, source_kind, source_id):
        key = (lease.backend_id, lease.fps, rect, source_kind, source_id)
        with self._lock:
            if self._closed:
                raise RuntimeError("Desktop source is closed")
            if lease.generation is not None and lease.generation != self._generation:
                raise RuntimeError("Desktop lease was invalidated")
            if self._error:
                raise RuntimeError("Desktop cleanup unresolved: " + self._error)
            if self._closing is not None:
                return False
            if self._key != key and self._users - {lease}:
                raise RuntimeError("Another desktop consumer owns a different target or frame rate")
            self._cancel_timer()
            if lease.backend_id != self.session.backend_id:
                self.session.select_backend(lease.backend_id)
            if self._key != key:
                self._generation += 1
                self._key = key
                self.session.set_target_fps(lease.fps)
            self._users.add(lease)
            lease.generation = self._generation
            return self.session.prepare_rect(rect, source_kind=source_kind, source_id=source_id)

    def capture(self, lease, rect, source_kind, source_id, after_ns):
        self.prepare(lease, rect, source_kind, source_id)
        with self._lock:
            if lease.generation is None:
                return None
            if lease not in self._users or lease.generation != self._generation:
                raise RuntimeError("Desktop lease was invalidated")
            return self.session.capture_rect(rect, source_kind=source_kind, source_id=source_id,
                                             after_ns=after_ns)

    def release(self, lease, *, warm=False):
        with self._lock:
            if lease not in self._users:
                return
            self._users.remove(lease)
            if self._users:
                return
            self._cancel_timer()
            if warm and not self._closed:
                token = self._timer_token
                self._timer = threading.Timer(self.warm_seconds, self._expire, (token,))
                self._timer.daemon = True
                self._timer.start()
            else:
                self._begin_close()

    def _expire(self, token):
        with self._lock:
            if token == self._timer_token and not self._users:
                self._timer = None
                self._begin_close()

    def _begin_close(self):
        if self._closing is not None:
            return
        self._cancel_timer()
        self._generation += 1
        self._users.clear()
        self.session.request_close()
        thread = threading.Thread(target=self._finish_close, name="desktop-source-close", daemon=False)
        self._closing = thread
        thread.start()

    def _finish_close(self):
        # DesktopCaptureSession.close has its own bounded worker join. Do not
        # turn a persistent driver failure into an immortal non-daemon retry.
        try:
            self.session.close()
        except Exception as exc:
            with self._lock:
                self._error = str(exc) or type(exc).__name__
                self._closing = None
        else:
            with self._lock:
                self._key = None
                self._error = ""
                self._closing = None

    def invalidate(self, *_args):
        with self._lock:
            self._begin_close()

    def cancel_warm(self):
        with self._lock:
            self._cancel_timer()
            if not self._users:
                self._begin_close()

    def request_close(self, *_args):
        with self._lock:
            self._closed = True
            self._begin_close()

    def close(self, timeout=5):
        self.request_close()
        with self._lock:
            thread = self._closing
        if thread is not None:
            thread.join(timeout)
        with self._lock:
            return self._closing is None and not self._error

    def snapshot(self):
        with self._lock:
            return dict(users=len(self._users), warm_pending=self._timer is not None,
                        closing=self._closing is not None, source_owned=self._key is not None,
                        generation=self._generation, cleanup_error=self._error)


class DesktopCaptureLease:
    def __init__(self, owner, fps, backend_id):
        self.owner, self.fps, self.backend_id = owner, fps, backend_id
        self.generation = None

    def set_target_fps(self, fps):
        if self.fps != max(1, int(fps)):
            self.close()
        self.fps = max(1, int(fps))

    def select_backend(self, backend_id):
        self.close()
        self.backend_id = backend_id

    def prepare_rect(self, rect, *, source_kind="region", source_id=""):
        return self.owner.prepare(self, rect, source_kind, source_id)

    def capture_rect(self, rect, *, source_kind="region", source_id="", after_ns=0):
        return self.owner.capture(self, rect, source_kind, source_id, after_ns)

    def release(self, *, warm=False):
        self.owner.release(self, warm=warm)
        self.generation = None

    def close(self):
        self.release()

    def request_close(self, *_args):
        self.release()

    def get_diagnostics(self):
        return {**self.owner.session.get_diagnostics(), "usage": self.owner.snapshot()}
