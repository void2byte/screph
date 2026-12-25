"""Measured isolated-process transport for future model-backed temporal sessions."""

from __future__ import annotations

from dataclasses import dataclass
from multiprocessing import get_context, shared_memory
from time import perf_counter
from typing import Any

import numpy as np


class TemporalWorkerCrashedError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class WorkerTransportBenchmark:
    iterations: int
    payload_bytes: int
    elapsed_ms: float

    @property
    def mean_roundtrip_ms(self) -> float:
        return self.elapsed_ms / max(1, self.iterations)


def _worker_main(connection) -> None:
    try:
        while True:
            request = connection.recv()
            if request.get("command") == "close":
                connection.send({"ok": True})
                return
            if request.get("command") == "crash":
                raise RuntimeError("intentional worker crash")
            if request.get("command") != "array_summary":
                connection.send({"ok": False, "error": "unsupported_command"})
                continue
            memory = shared_memory.SharedMemory(name=request["shared_memory"])
            try:
                array = np.ndarray(tuple(request["shape"]), dtype=np.dtype(request["dtype"]), buffer=memory.buf)
                connection.send({"ok": True, "mean": float(array.mean()), "bytes": int(array.nbytes)})
            finally:
                memory.close()
    finally:
        connection.close()


class IsolatedTemporalWorkerTransport:
    def __init__(self) -> None:
        context = get_context("spawn")
        parent, child = context.Pipe()
        self._connection = parent
        self._process = context.Process(target=_worker_main, args=(child,), daemon=True)
        self._process.start()
        child.close()

    def array_summary(self, array: np.ndarray, *, timeout: float = 10.0) -> dict[str, Any]:
        contiguous = np.ascontiguousarray(array)
        memory = shared_memory.SharedMemory(create=True, size=contiguous.nbytes)
        try:
            target = np.ndarray(contiguous.shape, dtype=contiguous.dtype, buffer=memory.buf)
            target[:] = contiguous
            self._connection.send({
                "command": "array_summary", "shared_memory": memory.name,
                "shape": list(contiguous.shape), "dtype": contiguous.dtype.str,
            })
            if not self._connection.poll(timeout):
                if not self._process.is_alive():
                    raise TemporalWorkerCrashedError("Temporal worker exited before responding.")
                raise TimeoutError("Temporal worker response timed out.")
            try:
                response = dict(self._connection.recv())
            except (EOFError, BrokenPipeError, OSError) as exc:
                raise TemporalWorkerCrashedError(
                    f"Temporal worker transport failed: {type(exc).__name__}: {exc}"
                ) from exc
            if not response.get("ok"):
                raise RuntimeError(f"Temporal worker rejected request: {response.get('error')}")
            return response
        finally:
            memory.close()
            memory.unlink()

    def benchmark(self, array: np.ndarray, *, iterations: int = 3) -> WorkerTransportBenchmark:
        if iterations <= 0:
            raise ValueError("Worker transport benchmark iterations must be positive.")
        started = perf_counter()
        for _ in range(iterations):
            self.array_summary(array)
        return WorkerTransportBenchmark(iterations, int(array.nbytes), (perf_counter() - started) * 1000.0)

    def crash_diagnostic(self, *, timeout: float = 5.0) -> None:
        self._connection.send({"command": "crash"})
        self._process.join(timeout)
        if self._process.is_alive():
            raise TimeoutError("Temporal worker did not exit after crash diagnostic.")
        raise TemporalWorkerCrashedError(
            f"Temporal worker exited with code {self._process.exitcode}."
        )

    def close(self) -> None:
        if self._process is None:
            return
        if self._process.is_alive():
            self._connection.send({"command": "close"})
            if self._connection.poll(5.0):
                self._connection.recv()
            self._process.join(5.0)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(5.0)
        self._connection.close()
        self._process = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


__all__ = [
    "IsolatedTemporalWorkerTransport", "TemporalWorkerCrashedError",
    "WorkerTransportBenchmark",
]
