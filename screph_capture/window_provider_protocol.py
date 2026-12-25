"""Blocking window provider boundary used only by the session's worker.

Factories construct inert providers. Native resources begin in ``open`` and
remain owned until ``close`` returns literal True, including after exceptions.
Each operation honors its finite timeout and the owner's cancellation predicate.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from .window_contracts import WindowFrame, WindowInfo
from .window_target import WindowReference


class WindowProvider(Protocol):
    error_codes: frozenset[str]

    @property
    def authority(self) -> str | None: ...

    def open(self, *, timeout: float, cancelled: Callable[[], bool]) -> None: ...

    def enumerate_windows(
        self, exclude_process_id: int | None = None, *,
        timeout: float, cancelled: Callable[[], bool],
    ) -> list[WindowInfo]: ...

    def foreground_window(
        self, exclude_process_id: int | None = None, *,
        timeout: float, cancelled: Callable[[], bool],
    ) -> WindowInfo | None: ...

    def resolve(
        self, reference: WindowReference, *,
        timeout: float, cancelled: Callable[[], bool],
    ) -> WindowInfo: ...

    def capture(
        self, reference: WindowReference, *, cursor_capture: bool, after_ns: int,
        frame_wait: float, timeout: float, cancelled: Callable[[], bool],
    ) -> WindowFrame: ...

    def suspend_capture(
        self, *, timeout: float, cancelled: Callable[[], bool],
    ) -> None: ...

    def close(self, timeout: float) -> bool: ...


WindowProviderFactory = Callable[[], WindowProvider]
