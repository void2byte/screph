"""Keep finite capture writes alive through owner disposal and normal Qt quit."""
from PySide6.QtCore import QCoreApplication, QObject, QTimer
import weakref
from shiboken6 import isValid
from ui_common.application_shutdown import application_shutdown_barrier


class _FrameStoreRegistry(QObject):
    def __init__(self, app, *, shutdown_barrier=None):
        super().__init__(app)
        self.stores = {}
        self.quitting = False
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._poll)
        self._shutdown_barrier = shutdown_barrier or application_shutdown_barrier()
        app.aboutToQuit.connect(self._begin_shutdown)

    def register(self, store, owner):
        if self.quitting:
            store.close()
            # Finalization can repeat finish_storage after this registry has
            # sealed its writers. Existing or already idle stores need no new
            # ownership and must not make that finalization fail.
            if store in self.stores or not (store.pending or store.active):
                return
            raise RuntimeError("capture_storage_shutdown_in_progress")
        self._shutdown_barrier.retain(
            self, request_stop=self._begin_shutdown, is_stopped=lambda: not self.stores)
        self.stores[store] = weakref.ref(owner)
        self.timer.start()

    def _begin_shutdown(self):
        self.quitting = True
        for store in tuple(self.stores):
            store.close()

    def _poll(self):
        for store, reference in tuple(self.stores.items()):
            if store.pending or store.active:
                continue
            owner = reference()
            if owner is not None and isValid(owner):
                # Finalize action sidecars before releasing the normal Qt quit
                # barrier, rather than waiting for the owner's slower UI timer.
                owner._poll_storage()
            self.stores.pop(store, None)
        if not self.stores:
            self.timer.stop()
            self._shutdown_barrier.forget(self)


def retain_frame_store(store, owner):
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Capture storage requires a Qt application")
    if not hasattr(app, "_capture_frame_store_registry"):
        app._capture_frame_store_registry = _FrameStoreRegistry(app)
    app._capture_frame_store_registry.register(store, owner)
