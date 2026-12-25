"""Capture writes and sidecars settle before the shared Qt exit barrier."""
from PySide6.QtCore import QEvent, QObject
from shiboken6 import delete

from screen_selector.capture.domain.frame_store_lifetime import _FrameStoreRegistry
from ui_common.application_shutdown import ApplicationShutdownBarrier


def test_quit_waits_for_writer_and_sidecar_finalization(qapp, qtbot):
    trace = []

    class Store:
        pending = active = True

        def close(self):
            trace.append("store_closed")

    class Owner(QObject):
        def _poll_storage(self):
            trace.append("sidecars_finalized")

    barrier = ApplicationShutdownBarrier(qapp, exit_callback=lambda: trace.append("quit"))
    registry = _FrameStoreRegistry(qapp, shutdown_barrier=barrier)
    store, owner = Store(), Owner()
    try:
        registry.register(store, owner)
        assert barrier.eventFilter(qapp, QEvent(QEvent.Type.Quit)) is True
        assert registry.quitting and trace == ["store_closed"]
        store.pending = False
        registry._poll()
        assert store in registry.stores and trace == ["store_closed"]
        store.active = False
        registry._poll()
        qtbot.waitUntil(lambda: trace[-1] == "quit")
        assert trace == ["store_closed", "sidecars_finalized", "quit"]
        assert barrier.snapshot()["resource_count"] == 0
        registry.register(store, owner)  # Finalization of an already idle store.
        assert not registry.stores
    finally:
        qapp.removeEventFilter(barrier)
        registry.timer.stop()
        barrier._timer.stop()
        delete(registry)
        delete(barrier)
        delete(owner)
