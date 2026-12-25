"""Allowlisted promoted catalog refresh in the existing Learning surface; no models."""
from dataclasses import asdict
import hashlib
import json
import threading
from time import monotonic

from PySide6.QtCore import QThread, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .base import LiveJourneyExecution, PrerequisiteUnavailable


class _DelayedCatalogRead:
    def __init__(self, reader):
        self.reader = reader
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0
        self.affinity = []

    def __call__(self, request, checkpoint):
        self.calls += 1
        self.affinity.append(QThread.currentThread() != QApplication.instance().thread())
        if self.calls == 1:
            self.entered.set()
            if not self.release.wait(20):
                raise TimeoutError("Synthetic catalog read barrier was not released")
        return self.reader(request, checkpoint)


def _click(button):
    if not button.isEnabled() or not button.isVisible() or button.visibleRegion().isEmpty():
        raise AssertionError("Learning catalog control is not visible/enabled")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def _capture(ex, label):
    panel = ex.learning.training_panel
    status = panel.model_catalog_status
    visible_region = status.label.visibleRegion()
    visible_region_rect = visible_region.boundingRect()
    label_rect = status.label.rect()
    label_fully_visible = visible_region_rect.contains(label_rect)
    ex.check(
        "Catalog status is fully visible",
        True,
        {
            "status_visible": status.isVisible(),
            "status_rect": [
                status.x(), status.y(), status.width(), status.height()
            ],
            "label_rect": [
                label_rect.x(), label_rect.y(), label_rect.width(), label_rect.height()
            ],
            "label_visible_region_rect": [
                visible_region_rect.x(),
                visible_region_rect.y(),
                visible_region_rect.width(),
                visible_region_rect.height(),
            ],
            "label_fully_visible": label_fully_visible,
        },
        matches=status.isVisible() and label_fully_visible,
    )
    state = {"state": status.state, "text": status.label.text(), "error": status.error,
             "models": [panel.promoted_combo.itemData(i).model_id for i in range(panel.promoted_combo.count())]}
    if ex.parameters.get("screenshots", True):
        state["screenshot"] = ex.screenshot("learning-catalog-" + label)
    ex.final_evidence[label] = state


class LearningCatalogExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="learning.model-catalog", parameters=parameters,
                         journey=model_catalog, parent=parent, prepare=False)
        self.learning = self.delay = self.before = None
        self._terminal = None
        self._restored = False
        self._catalog_cleanup_deadline = None
        self._catalog_cleanup_timer = QTimer(self)
        self._catalog_cleanup_timer.setInterval(20)
        self._catalog_cleanup_timer.timeout.connect(self._poll_catalog_cleanup)
        self.defer(self._save_evidence)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        if self.before is None:
            super()._finish(error, details, blocked=blocked)
            return
        self.timer.stop()
        if self._terminal is None:
            self._terminal = (error, details, blocked)
            self._catalog_cleanup_deadline = monotonic() + 10
            self.learning._model_catalog_refresh.invalidate()
            if self.delay is not None:
                self.delay.release.set()
        self._catalog_cleanup_timer.start()
        self._poll_catalog_cleanup()

    def _poll_catalog_cleanup(self):
        if self.done:
            self._catalog_cleanup_timer.stop()
            return
        service = self.learning._model_catalog_refresh
        if service.busy:
            if monotonic() < self._catalog_cleanup_deadline:
                return
            self.context.session_tainted = True
            self._catalog_cleanup_timer.stop()
            # Production owner retains the actual thread. Do not drop it for a green result.
            super()._finish("Catalog worker did not settle for restoration", blocked=False)
            return
        if not self._restored:
            self._restored = True
            co = self.learning
            service._reader = self.before["reader"]
            try:
                co.deactivate()
                co._dispose_training_controller()
                co._close_store()
                co._workspace_root_override = self.before["override"]
                co._scope_identity = ""
                co._scope_root = None
                co._artifacts = None
                co._ensure_project_scope(open_canvas_sample=False)
                if self.before["active"]:
                    co.activate(open_canvas_sample=False)
                co.training_panel.workspace_tabs.setCurrentIndex(self.before["page"])
                self.selector.capture_tabs.setCurrentIndex(self.before["tab"])
            except Exception as error:
                self._terminal = ("Catalog restoration failed: " + str(error), "", False)
                self.context.session_tainted = True
            self._catalog_cleanup_deadline = monotonic() + 10
            if service.busy:
                return
        self._catalog_cleanup_timer.stop()
        self.final_evidence["catalog_workers_settled"] = not service.busy
        self.final_evidence["learning_context_restored"] = (
            self.learning._workspace_root_override == self.before["override"]
            and self.learning.current_store is None
            and service._reader is self.before["reader"])
        error, details, blocked = self._terminal
        if not self.final_evidence["learning_context_restored"]:
            error, blocked = "Learning context restoration did not match baseline", False
        super()._finish(error, details, blocked=blocked)

    def _save_evidence(self):
        path = self.output / "learning-catalog-evidence.json"
        self.final_evidence["evidence_path"] = str(path)
        path.write_text(json.dumps({**self.final_evidence, "steps": self.journal.steps},
                                  ensure_ascii=False, indent=2), encoding="utf-8")


def _install_fixture_scope(co, root):
    """Rebind the supported override even when both scopes are workspace-override."""
    if co._model_catalog_refresh.busy:
        raise RuntimeError("Previous catalog reader must settle before fixture setup")
    co._dispose_training_controller()
    co._close_store()
    co._workspace_root_override = root
    co._scope_identity = ""
    co._scope_root = None
    co._artifacts = None
    co._ensure_project_scope(open_canvas_sample=False)


def model_catalog(ex):
    from learning_data import ClassificationDraftStore
    from ..fixtures.model_catalog import create_catalog_fixture
    from learning_workspace.model_catalog_refresh import read_catalogs
    if (QApplication.platformName() != "windows"
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("Learning catalog requires managed Windows Test Lab")
    co = ex.selector.learning_workspace
    co._ensure_project_scope(open_canvas_sample=False)
    yield ex.wait(lambda: not co._model_catalog_refresh.busy, "Existing catalog read settled")
    if co.current_store is not None or co._dataset_choices or co._job_controller.is_running or co._training_data_locked():
        raise PrerequisiteUnavailable("Catalog fixture requires an empty idle Learning project in this disposable Lab")
    ex.learning = co
    ex.before = {"override": co._workspace_root_override, "active": co.active,
                 "page": co.training_panel.workspace_tabs.currentIndex(),
                 "tab": ex.selector.capture_tabs.currentIndex(), "reader": co._model_catalog_refresh._reader}
    fixture_root = ex.output / "learning-fixture"
    for name in ("A", "B"):
        database = fixture_root / "datasets" / name / "draft.sqlite3"
        database.parent.mkdir(parents=True)
        with ClassificationDraftStore.create(database, draft_id="dataset:"+name, name="Catalog fixture "+name):
            pass
    model_id, checkpoint_ref, checkpoint_digest = create_catalog_fixture(fixture_root / "artifacts")
    ex.delay = _DelayedCatalogRead(read_catalogs)
    co._model_catalog_refresh._reader = ex.delay
    _install_fixture_scope(co, fixture_root)
    co.activate(open_canvas_sample=False)
    panel = co.training_panel
    panel.workspace_tabs.setCurrentWidget(panel.model_scroll)
    panel.model_scroll.ensureWidgetVisible(panel.model_catalog_status)
    ticks = []
    timer = QTimer(ex)
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(monotonic()))
    timer.start()
    ex.defer(timer.stop)
    yield ex.wait(ex.delay.entered.is_set, "Synthetic delay entered before real catalog validation")
    before = len(ticks)
    yield ex.wait(lambda: len(ticks) >= before + 10, "GUI timer continues while catalog read waits", 3)
    panel.model_scroll.ensureWidgetVisible(panel.model_catalog_status.label)
    yield ex.settle()
    _capture(ex, "checking")
    service = co._model_catalog_refresh
    first_thread = service._thread
    combo = co.dataset_panel.dataset_combo
    co.dataset_scroll.ensureWidgetVisible(combo)
    yield ex.settle()
    if not combo.isVisible() or combo.visibleRegion().isEmpty():
        raise AssertionError("Real Learning dataset combo is not visible")
    _click(combo)
    QTest.keyClick(combo, Qt.Key.Key_End)
    QTest.keyClick(combo, Qt.Key.Key_Return)
    ex.check("Visible dataset selection changed to B", "dataset:B", co.current_store.draft_id,
             matches=co.current_store.draft_id == "dataset:B")
    ex.check("Replacement does not start another running reader", True, service.started_count,
             matches=service._thread is first_thread and first_thread.isRunning())
    ex.delay.release.set()
    yield ex.wait(lambda: panel.model_catalog_status.state == "ready", "Only the current request reached the model list")
    result = service.current_result
    ex.check("Catalog is projected for current dataset", "dataset:B", result.request.context.dataset_id,
             matches=result.request.context.dataset_id == "dataset:B" and panel.promoted_combo.currentData().model_id == model_id)
    panel.model_scroll.ensureWidgetVisible(panel.model_catalog_status)
    yield ex.settle()
    _capture(ex, "ready")
    checkpoint = fixture_root / "artifacts" / checkpoint_ref
    original = checkpoint.read_bytes()
    ex.defer(checkpoint.write_bytes, original)
    checkpoint.write_bytes(b"intentional synthetic digest mismatch")
    _click(panel.model_catalog_status.refresh_button)
    yield ex.wait(lambda: panel.model_catalog_status.state == "failed", "Real checkpoint digest mismatch is visible")
    ex.check("Integrity error cannot leave a usable model", 0, panel.promoted_combo.count(),
             matches=panel.promoted_combo.count() == 0 and not panel.export_button.isEnabled())
    _capture(ex, "integrity-error")
    checkpoint.write_bytes(original)
    _click(panel.model_catalog_status.refresh_button)
    yield ex.wait(lambda: panel.model_catalog_status.state == "ready", "Visible refresh revalidates repaired fixture")
    _capture(ex, "refreshed")
    ex.final_evidence.update(
        qualification="real Learning coordinator/panels/SQLite on GUI -> frozen request -> original catalog/digest -> queued result; synthetic checkpoint is not an inference model",
        model_calls=False, checkpoint_ref=checkpoint_ref, checkpoint_sha256=checkpoint_digest,
        restored_checkpoint_sha256="sha256:"+hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
        context=asdict(service.current_result.request.context), gui_heartbeats=len(ticks),
        worker_affinity=ex.delay.affinity, discarded=service.discarded,
        pending_reader_count=int(service._pending is not None))
