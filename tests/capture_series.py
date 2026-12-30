"""Disk-backed capture fixtures for tests of already accepted frames."""
from types import SimpleNamespace

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.frame_store import AdaptiveFrameBudget, MiB


def begin_test_series(manager: FrameManager, directory, *, limit_mb=1):
    """Keep the real writer and budget calculation independent of host memory pressure."""
    memory = SimpleNamespace(total=4096 * MiB, available=1024 * MiB)
    manager._frame_store._budget = AdaptiveFrameBudget(limit_mb, sample=lambda: memory)
    manager.begin_storage_series(directory)
