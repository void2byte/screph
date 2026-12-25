"""One non-blocking, request-scoped owner of the Learning promoted-model read."""
from __future__ import annotations

from dataclasses import dataclass, replace
import threading
import weakref

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Qt, Signal, Slot
from runtime.qt_jobs import JobCancelled
from training_experiments import PromotedModel, PromotedModelCatalog, load_promoted_model_catalog
from ui_common.application_shutdown import application_shutdown_barrier

TASKS = ("classification.single_label.v1", "detection.axis_aligned_boxes.v1",
         "segmentation.instance_masks.v1")


@dataclass(frozen=True, slots=True)
class CatalogContext:
    project_ref: str
    project_generation: str
    scope_identity: str
    artifact_root: str
    database_path: str
    dataset_id: str
    task_ref: str
    binding_generation: int


@dataclass(frozen=True, slots=True)
class CatalogRequest:
    generation: int
    context: CatalogContext
    preferred_model_id: str | None = None
    activate_model: PromotedModel | None = None


@dataclass(frozen=True, slots=True)
class CatalogResult:
    request: CatalogRequest
    catalogs: tuple[tuple[str, PromotedModelCatalog], ...] = ()
    error: str = ""
    cancelled: bool = False
    activated_model_id: str | None = None
    stale: bool = False
    dataset_versions: tuple = ()


def read_catalogs(request: CatalogRequest, checkpoint) -> CatalogResult:
    """Only immutable request data crosses here; stores are created by the reader."""
    from training_experiments import set_active_promoted_model
    from .context_feedback.versions import read_published_versions
    catalogs = []
    activated_model_id = None
    try:
        if request.activate_model is not None:
            checkpoint()
            target = request.activate_model
            catalog = load_promoted_model_catalog(request.context.artifact_root, task_ref=target.task_ref)
            current = next((m for m in catalog.models if m.model_id == target.model_id), None)
            # Equal bytes at another ref are not the frozen user selection.
            # Only activation state/warning can change independently of that selection.
            if current is None or replace(
                current, is_active=target.is_active, activation_error=target.activation_error
            ) != target:
                raise RuntimeError("Selected model identity changed before activation")
            checkpoint()
            activated = set_active_promoted_model(request.context.artifact_root,
                model_id=target.model_id, task_ref=target.task_ref)
            activated_model_id = activated.model_id
        for task_ref in TASKS:
            checkpoint()
            catalog = load_promoted_model_catalog(request.context.artifact_root, task_ref=task_ref)
            if (not isinstance(catalog, PromotedModelCatalog)
                    or not isinstance(catalog.models, tuple)
                    or any(not isinstance(model, PromotedModel) or model.task_ref != task_ref
                           for model in catalog.models)):
                raise TypeError("Invalid promoted-model catalog result")
            catalogs.append((task_ref, catalog))
        checkpoint()
        versions = read_published_versions(request.context.artifact_root, checkpoint)
    except JobCancelled:
        raise
    except Exception as error:
        return CatalogResult(request, error=f"{type(error).__name__}: {error}",
                             activated_model_id=activated_model_id)
    return CatalogResult(request, tuple(catalogs), activated_model_id=activated_model_id, dataset_versions=versions)


class _CatalogThread(QThread):
    def __init__(self, request, reader):
        super().__init__()  # Never parent a running thread to a panel/coordinator.
        self.request = request
        self.reader = reader
        self.cancelled = threading.Event()
        self.result = None

    def checkpoint(self):
        if self.cancelled.is_set():
            raise JobCancelled("Model catalog refresh was revoked")

    def run(self):
        try:
            self.checkpoint()
            result = self.reader(self.request, self.checkpoint)
            self.checkpoint()
            if not isinstance(result, CatalogResult) or result.request != self.request:
                raise TypeError("Catalog reader returned another request")
            self.result = result
        except JobCancelled:
            self.result = CatalogResult(self.request, cancelled=True)
        except Exception as error:
            self.result = CatalogResult(self.request, error=f"{type(error).__name__}: {error}")


class _CatalogRegistry(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.owners = set()
        self.quitting = False
        self._shutdown_barrier = application_shutdown_barrier()
        self.dispatcher = QTimer(self)
        self.dispatcher.setInterval(20)
        self.dispatcher.timeout.connect(self.dispatch)
        app.aboutToQuit.connect(self.begin_shutdown)

    def retain(self, owner):
        self._shutdown_barrier.retain(self, request_stop=self.begin_shutdown,
                                      is_stopped=lambda: not self.owners)
        self.owners.add(owner)

    @Slot()
    def begin_shutdown(self):
        self.quitting = True
        self.close()

    @Slot()
    def close(self):
        for owner in tuple(self.owners):
            owner.close()

    @Slot()
    def dispatch(self):
        if not self.quitting:
            for owner in tuple(self.owners):
                owner._start_pending()
        if not any(owner._pending is not None and owner._thread is None for owner in self.owners):
            self.dispatcher.stop()

    def release(self, owner):
        self.owners.discard(owner)
        if not self.quitting and any(
                item._pending is not None and item._thread is None for item in self.owners):
            self.dispatcher.start()
        if not self.owners:
            self.dispatcher.stop()
            self._shutdown_barrier.forget(self)


def _registry():
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Model catalog refresh requires a Qt application")
    if not hasattr(app, "_learning_catalog_registry"):
        app._learning_catalog_registry = _CatalogRegistry(app)
    return app._learning_catalog_registry


class ModelCatalogRefresh(QObject):
    """One running read plus last pending request; publication only after native finish."""
    result_ready = Signal(object)
    settled = Signal()

    def __init__(self, owner, context_reader, *, reader=read_catalogs):
        registry = _registry()
        super().__init__(registry)
        self._registry = registry
        self._owner = weakref.ref(owner)
        self._context_reader = context_reader  # Free function, not a bound QWidget method.
        self._reader = reader
        self._generation = 0
        self._desired = self._pending = self._thread = None
        self._closed = False
        self.current_result = None
        self.discarded = 0
        self.started_count = 0
        self._reaper = QTimer(self)
        self._reaper.setInterval(20)
        self._reaper.timeout.connect(self._finish_thread)
        owner.destroyed.connect(self.close)

    @property
    def busy(self):
        return self._thread is not None or self._pending is not None

    @property
    def closed(self):
        return self._closed

    def is_current_request(self, request):
        """Generation ownership only; never authorizes catalog/model publication."""
        return (not self._closed and self._owner() is not None
                and request == self._desired and request.generation == self._generation)

    def matches(self, request):
        if not self.is_current_request(request):
            return False
        owner = self._owner()
        try:
            return self._context_reader(owner) == request.context
        except (RuntimeError, ValueError):
            return False

    def request(self, context, *, preferred_model_id=None, activate_model=None):
        if self._closed or self._registry.quitting or self._registry._shutdown_barrier.quitting:
            return None
        self._registry.retain(self)
        self._generation += 1
        request = CatalogRequest(self._generation, context, preferred_model_id, activate_model)
        self._desired = self._pending = request
        self.current_result = None
        if self._thread is not None:
            self._thread.cancelled.set()
        else:
            self._start_pending()
        return request

    def invalidate(self):
        self._generation += 1
        self._desired = self._pending = None
        self.current_result = None
        if self._thread is not None:
            self._thread.cancelled.set()
        else:
            self._registry.release(self)

    def _start_pending(self):
        if self._closed or self._thread is not None or self._pending is None:
            return
        if sum(item._thread is not None for item in self._registry.owners) >= 2:
            self._registry.dispatcher.start()
            return  # Across closed/recreated workspaces, at most two native readers.
        request, self._pending = self._pending, None
        if not self.matches(request):
            self._retire_stale_request(request)
            self._settle_if_idle()
            return
        thread = _CatalogThread(request, self._reader)
        thread.finished.connect(self._finish_thread, Qt.ConnectionType.QueuedConnection)
        self._thread = thread
        self.started_count += 1
        try:
            thread.start()
        except Exception as error:
            thread.result = CatalogResult(request, error=f"{type(error).__name__}: {error}")
            self._reaper.start()

    @Slot()
    def _finish_thread(self):
        thread = self._thread
        if thread is None:
            self._reaper.stop()
            return
        # Zero-time completion probe: finished can precede native thread-local teardown.
        if not thread.wait(0):
            self._reaper.start()
            return
        self._reaper.stop()
        result = thread.result or CatalogResult(thread.request, error="Catalog worker returned no result")
        self._thread = None
        thread.deleteLater()
        if not result.cancelled and self.matches(result.request):
            self.current_result = result if not result.error else None
            self.result_ready.emit(result)
        else:
            self._retire_stale_request(result.request)
        # A result consumer may have submitted or closed a request synchronously.
        self._start_pending()
        self._settle_if_idle()

    def _retire_stale_request(self, request):
        self.discarded += 1
        if self.is_current_request(request):
            self.current_result = None
            # Data are discarded; the still-current request nevertheless has a terminal.
            self.result_ready.emit(CatalogResult(request, stale=True))

    def _settle_if_idle(self):
        if self.busy:
            return
        registered = self in self._registry.owners
        self._registry.release(self)
        if registered:
            self.settled.emit()
        if self._closed:
            self.deleteLater()

    @Slot()
    def close(self):
        if self._closed:
            return
        self._closed = True
        self.invalidate()
        if self._thread is None:
            self._registry.release(self)
            self.deleteLater()
