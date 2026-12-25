from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import logging
from typing import Any, Callable, Optional

from utils.qt_threading import require_qt_gui_thread

logger = logging.getLogger(__name__)


@dataclass
class AutoTuneDispatchRequest:
    selection_key: str
    show_dialog: bool
    start: Callable[[Callable[[], None]], Any]
    on_duplicate: Optional[Callable[[bool], None]] = None
    on_queued: Optional[Callable[[int], None]] = None
    handle: Any = None


class AutoTuneRequestDispatcher:
    def __init__(self, get_max_parallel: Callable[[], int]):
        self._get_max_parallel = get_max_parallel
        self._active: dict[str, AutoTuneDispatchRequest] = {}
        self._queue: deque[AutoTuneDispatchRequest] = deque()
        self._queued_keys: set[str] = set()

    @property
    def active_count(self) -> int:
        return len(self._active)

    @property
    def queued_count(self) -> int:
        return len(self._queue)

    def submit(self, request: AutoTuneDispatchRequest) -> bool:
        existing = self._active.get(request.selection_key)
        if existing is not None or request.selection_key in self._queued_keys:
            if request.on_duplicate is not None:
                request.on_duplicate(existing is not None)
            if existing is not None and request.show_dialog:
                self._raise_handle(existing.handle)
            return False

        if self.active_count < max(1, int(self._get_max_parallel())):
            self._start(request)
        else:
            self._queue.append(request)
            self._queued_keys.add(request.selection_key)
            if request.on_queued is not None:
                request.on_queued(self.queued_count)
        return True

    def has_inflight(self, selection_key: str) -> bool:
        return selection_key in self._active or selection_key in self._queued_keys

    def _start(self, request: AutoTuneDispatchRequest) -> None:
        self._active[request.selection_key] = request

        def _done() -> None:
            self._finish(request.selection_key)

        try:
            request.handle = request.start(_done)
        except Exception:
            self._active.pop(request.selection_key, None)
            self._drain_queue()
            raise

    def _finish(self, selection_key: str) -> None:
        self._active.pop(selection_key, None)
        self._drain_queue()

    def _drain_queue(self) -> None:
        while self._queue and self.active_count < max(1, int(self._get_max_parallel())):
            request = self._queue.popleft()
            self._queued_keys.discard(request.selection_key)
            self._start(request)

    @staticmethod
    def _raise_handle(handle: Any) -> None:
        if handle is None:
            return
        if not require_qt_gui_thread("raise auto-tune dialog handle", logger):
            return
        try:
            if hasattr(handle, "_show_without_activation"):
                handle._show_without_activation()
                return
            if hasattr(handle, "showNormal"):
                handle.showNormal()
            if hasattr(handle, "show"):
                handle.show()
        except Exception:
            logger.exception("Failed to raise auto-tune dialog handle")
