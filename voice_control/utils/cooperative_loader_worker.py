"""Small daemon-backed worker base for non-interruptible model loads."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject


class CooperativeLoaderWorker(QObject):
    """Expose the QThread-like controls used by model-loading dialogs.

    Native model constructors cannot always be interrupted. Cancellation
    therefore prevents result publication while the bounded daemon worker
    finishes in the background without blocking process shutdown.
    """

    _active_workers_lock = threading.Lock()
    _active_workers: dict[str, threading.Thread] = {}

    def __init__(self, *, worker_name: str) -> None:
        super().__init__()
        normalized_name = str(worker_name or "").strip()
        if not normalized_name:
            raise ValueError("worker_name must not be empty")
        self._worker_name = normalized_name
        self._interruption_requested = threading.Event()
        self._worker_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None

    def start(self) -> None:
        with self._worker_lock:
            if (
                self._worker_thread is not None
                and self._worker_thread.is_alive()
            ):
                raise RuntimeError("Model-loading worker is already running")
            self._interruption_requested.clear()
            worker = threading.Thread(
                target=self._run_registered,
                name=self._worker_name,
                daemon=True,
            )
            with self._active_workers_lock:
                active = self._active_workers.get(self._worker_name)
                if active is not None and active.is_alive():
                    raise RuntimeError(
                        "A model-loading operation of this type is still running"
                    )
                self._active_workers[self._worker_name] = worker
            self._worker_thread = worker
        try:
            worker.start()
        except Exception:
            with self._active_workers_lock:
                if self._active_workers.get(self._worker_name) is worker:
                    self._active_workers.pop(self._worker_name, None)
            with self._worker_lock:
                if self._worker_thread is worker:
                    self._worker_thread = None
            raise

    def requestInterruption(self) -> None:
        self._interruption_requested.set()

    def isInterruptionRequested(self) -> bool:
        return self._interruption_requested.is_set()

    def isRunning(self) -> bool:
        with self._worker_lock:
            worker = self._worker_thread
        return bool(worker is not None and worker.is_alive())

    def wait(self, timeout_ms: int | None = None) -> bool:
        with self._worker_lock:
            worker = self._worker_thread
        if worker is None:
            return True
        if worker is threading.current_thread():
            return False
        timeout = (
            None
            if timeout_ms is None
            else max(0.0, float(timeout_ms) / 1000.0)
        )
        worker.join(timeout=timeout)
        return not worker.is_alive()

    def run(self) -> None:
        raise NotImplementedError

    def _run_registered(self) -> None:
        try:
            self.run()
        finally:
            current = threading.current_thread()
            with self._active_workers_lock:
                if self._active_workers.get(self._worker_name) is current:
                    self._active_workers.pop(self._worker_name, None)


__all__ = ["CooperativeLoaderWorker"]
