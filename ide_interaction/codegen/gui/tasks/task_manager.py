from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class TaskStopResult:
    requested: bool
    stopped: bool


class TaskManager:
    def __init__(self) -> None:
        self._workers: dict[str, object] = {}

    def set_worker(self, name: str, worker: Optional[object]) -> None:
        if worker is None:
            self._workers.pop(name, None)
            return
        self._workers[name] = worker

    def clear_worker(self, name: str) -> None:
        self._workers.pop(name, None)

    def is_running(self, name: str) -> bool:
        worker = self._workers.get(name)
        if worker is None:
            return False
        try:
            return bool(worker.isRunning())
        except Exception:
            return False

    def any_running(self) -> bool:
        for worker in self._workers.values():
            try:
                if worker.isRunning():
                    return True
            except Exception:
                continue
        return False

    def stop_worker(self, name: str, *, wait_ms: int = 80) -> TaskStopResult:
        worker = self._workers.get(name)
        if worker is None:
            return TaskStopResult(requested=False, stopped=True)

        requested = False
        try:
            if worker.isRunning():
                worker.requestInterruption()
                requested = True
        except Exception:
            pass

        stopped = False
        try:
            if not worker.isRunning():
                stopped = True
            else:
                try:
                    worker.wait(int(max(0, wait_ms)))
                except Exception:
                    pass
                stopped = not worker.isRunning()
                cooperative_only = bool(
                    getattr(worker, "cooperative_stop_only", False)
                )
                if not stopped and not cooperative_only:
                    try:
                        worker.quit()
                    except Exception:
                        pass
                    try:
                        worker.wait(int(max(0, wait_ms)))
                    except Exception:
                        pass
                    stopped = not worker.isRunning()
                if not stopped and not cooperative_only:
                    worker.terminate()
                    stopped = True
        except Exception:
            stopped = True

        if stopped:
            self._workers.pop(name, None)

        return TaskStopResult(requested=requested, stopped=stopped)

    def stop_all(self, *, wait_ms: int = 80) -> None:
        for name in list(self._workers.keys()):
            self.stop_worker(name, wait_ms=wait_ms)
