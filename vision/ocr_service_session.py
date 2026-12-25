"""One serialized model owner. Client cancellation suppresses publication only."""
from __future__ import annotations

import threading
import time
import uuid

from .ocr_service_contracts import budget, OCRServiceError, wait_seconds


class ModelSession:
    def __init__(self, engine, lifetime, *, clock=time.monotonic):
        self.engine, self.lifetime, self.clock = engine, lifetime, clock
        self.lock = threading.RLock()
        # Bounded host-side waits replace client sleep polling. Every state
        # change a waiter can observe notifies; application close is re-read on wake.
        self.changed = threading.Condition(self.lock)
        self.leases = {}
        self.request = None
        self.thread = None
        self.prepared = None
        self.closing = False
        self.cleanup_complete = False
        self.cleanup_error = None

    def attach(self):
        with self.lock:
            self._admit()
            self._expire()
            if len(self.leases) >= 32:
                raise OCRServiceError('OCR client lease limit reached')
            lease = uuid.uuid4().hex
            self.leases[lease] = self.clock() + 90
            return lease

    def _admit(self):
        if self.closing or not self.lifetime.alive():
            raise OCRServiceError('Exact game lifetime ended; OCR admission revoked')

    def _lease(self, lease):
        self._expire()
        if lease not in self.leases:
            raise OCRServiceError('OCR client lease expired or detached')
        self.leases[lease] = self.clock() + 90

    def _expire(self):
        for lease, deadline in list(self.leases.items()):
            if deadline <= self.clock():
                self.detach(lease)

    def detach(self, lease):
        with self.lock:
            self.leases.pop(lease, None)
            if self.request and self.request['lease'] == lease:
                self.request['cancelled'] = True
                self.request['result'] = None
                if self.request['status'] != 'running':
                    self.request = None
            self.changed.notify_all()

    def cancel(self, lease, request_id):
        with self.lock:
            self._lease(lease)
            row = self.request
            if row and row['lease'] == lease and row['id'] == request_id:
                row['cancelled'] = True; row['result'] = None
                if row['status'] != 'running':
                    self.request = None
            self.changed.notify_all()
            return {'status': 'cancelled', 'native_inference_policy': 'finish_same_request_or_game_close'}

    def submit(self, lease, request_id, kind, image, timeout, *, wait=0.0):
        """Admit one request; while busy, wait at most ``wait`` for the slot."""
        timeout = budget(timeout, preparation=kind == 'prepare')
        wait = wait_seconds(wait)
        if kind not in {'prepare', 'recognize'}:
            raise ValueError('Unsupported OCR request kind')
        if type(request_id) is not str or len(request_id) != 32 or any(c not in '0123456789abcdef' for c in request_id):
            raise ValueError('Exact OCR request id required')
        with self.lock:
            # Real time, not self.clock: the wait bounds a reply, not a lease.
            deadline = time.monotonic() + wait
            while True:
                self._admit(); self._lease(lease)
                if self.request is None:
                    break
                if self.request['id'] == request_id and self.request['lease'] == lease:
                    return {'status': 'accepted', 'request_id': request_id}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {'status': 'busy'}
                self.changed.wait(remaining)
            if kind == 'recognize' and self.prepared is None:
                raise OCRServiceError('Explicit cold preparation is required before inference')
            row = dict(id=request_id, lease=lease, kind=kind, status='running', result=None, cancelled=False)
            self.request = row
            self.thread = threading.Thread(target=self._execute, args=(row, image, timeout),
                                           name='game-ocr-model', daemon=False)
            self.thread.start()
            return {'status': 'accepted', 'request_id': request_id}

    def _execute(self, row, image, timeout):
        try:
            if row['kind'] == 'prepare':
                result = self.prepared
                if result is None:
                    result = self.engine.prepare(timeout, lambda: not self.lifetime.alive() or self.closing)
                    with self.lock:
                        self.prepared = result
                else:
                    result = {**result, 'model_reused': True}
            else:
                result = self.engine.recognize(image, timeout, lambda: not self.lifetime.alive() or self.closing)
            outcome = dict(status='complete', report=result)
        except BaseException as error:
            from .ocr_neural import neural_ocr_failure_message, neural_ocr_failure_details
            self.prepared = None
            if getattr(error, 'ocr_cleanup_error', None) is not None:
                self.closing = True
            outcome = dict(status='error', error=neural_ocr_failure_message(error),
                           details=neural_ocr_failure_details(error))
        finally:
            # No source pixels retained after native completion, including cancel.
            image = None
        with self.lock:
            row['status'] = outcome['status']
            if not row['cancelled'] and row['lease'] in self.leases and not self.closing and self.lifetime.alive():
                row['result'] = outcome
            else:
                self.request = None
            self.changed.notify_all()

    def poll(self, lease, request_id, *, consume=False, wait=0.0):
        """Return the outcome, or ``running`` after at most ``wait`` seconds."""
        wait = wait_seconds(wait)
        with self.lock:
            deadline = time.monotonic() + wait
            while True:
                self._admit(); self._lease(lease)
                row = self.request
                if row is None or row['id'] != request_id or row['lease'] != lease:
                    return {'status': 'unknown'}
                if row['result'] is not None:
                    value = row['result']
                    if consume:
                        self.request = None
                        self.changed.notify_all()  # Admission waiters may proceed.
                    return value
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {'status': 'running'}
                self.changed.wait(remaining)

    def status(self):
        with self.lock:
            self._expire()
            return dict(status='closing' if self.closing else 'ready' if self.prepared else 'unprepared',
                        clients=len(self.leases), request_active=self.request is not None,
                        model_ready=self.prepared is not None, cleanup_complete=self.cleanup_complete,
                        cleanup_error=self.cleanup_error)

    def close_step(self):
        with self.lock:
            self.closing = True
            self.leases.clear()
            if self.request:
                self.request['cancelled'] = True; self.request['result'] = None
            self.changed.notify_all()  # Waiters re-check admission and fail.
            thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(.2)
            if thread.is_alive():
                return False
        try:
            self.engine.close()
            self.lifetime.close()
        except Exception as error:
            self.cleanup_error = type(error).__name__
            return False
        self.prepared = self.request = None
        self.cleanup_error = None
        self.cleanup_complete = True
        return True
