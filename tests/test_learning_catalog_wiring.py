"""Production Learning composition with real draft SQLite and synthetic catalog artifacts."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QThread, Qt

from application_test_lab.fixtures.model_catalog import create_catalog_fixture
from learning_data import ClassificationDraftStore
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.workflows import model_delivery
from project_core import ArtifactStore
from test_learning_workspace_gui import _main_window


@pytest.fixture
def workspace(qtbot, tmp_path):
    window = _main_window()
    qtbot.addWidget(window)
    binding = SimpleNamespace(project_ref="project:test", project_generation=1)
    window.temporal_project_context_provider = lambda: binding
    paths = []
    for name in ("A", "B"):
        path = tmp_path / "datasets" / name / "draft.sqlite3"
        path.parent.mkdir(parents=True)
        with ClassificationDraftStore.create(path, draft_id="dataset:"+name, name=name):
            pass
        paths.append(str(path))
    model_id, ref, digest = create_catalog_fixture(tmp_path / "artifacts")
    window.resize(1440, 900)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    gates = []
    yield SimpleNamespace(window=window, co=coordinator, binding=binding, paths=paths,
                          model_id=model_id, ref=ref, digest=digest, gates=gates)
    for gate in gates:
        gate.set()
    coordinator.shutdown()
    qtbot.waitUntil(lambda: not coordinator._model_catalog_refresh.busy, timeout=5000)


def test_real_workspace_binding_keeps_sqlite_on_gui_and_uses_visible_refresh(workspace, qtbot, monkeypatch, qapp):
    s = workspace
    co = s.co
    entered, release = threading.Event(), threading.Event()
    s.gates.append(release)
    original_digest = ArtifactStore.current_digest
    original_summary = ClassificationDraftStore.summary
    summary_threads, digest_threads = [], []
    def summary(store):
        summary_threads.append(QThread.currentThread())
        assert QThread.currentThread() == qapp.thread()
        return original_summary(store)
    def slow(store, ref):
        if str(ref) == s.ref:
            digest_threads.append(QThread.currentThread())
            assert QThread.currentThread() != qapp.thread()
            if not entered.is_set():
                entered.set()
                assert release.wait(8)
        return original_digest(store, ref)
    monkeypatch.setattr(ClassificationDraftStore, "summary", summary)
    monkeypatch.setattr(ArtifactStore, "current_digest", slow)
    co.activate(open_canvas_sample=False)
    panel = co.training_panel
    panel.workspace_tabs.setCurrentWidget(panel.model_scroll)
    qtbot.waitUntil(entered.is_set)
    assert panel.model_catalog_status.state == "checking"
    assert panel.promoted_combo.count() == 0 and not panel.export_button.isEnabled()
    assert co.current_store.draft_id == "dataset:A"
    old = co._model_catalog_refresh._thread
    combo = co.dataset_panel.dataset_combo
    combo.setCurrentIndex(combo.findData(s.paths[1]))
    assert co.current_store.draft_id == "dataset:B"
    assert co._model_catalog_refresh._thread is old
    release.set()
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "ready")
    assert panel.promoted_combo.currentData().model_id == s.model_id
    assert co._model_catalog_refresh.current_result.request.context.dataset_id == "dataset:B"
    assert summary_threads and all(t == qapp.thread() for t in summary_threads)
    assert digest_threads and all(t != qapp.thread() for t in digest_threads)

    path = co._artifacts.root_dir / s.ref
    original = path.read_bytes()
    path.write_bytes(b"tampered")
    panel.model_scroll.ensureWidgetVisible(panel.model_catalog_status.refresh_button)
    qtbot.waitUntil(lambda: not panel.model_catalog_status.refresh_button.visibleRegion().isEmpty())
    qtbot.mouseClick(panel.model_catalog_status.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "failed")
    assert "dependency changed" in panel.model_catalog_status.error
    assert not panel.export_button.isEnabled() and panel.promoted_combo.count() == 0
    path.write_bytes(original)
    qtbot.mouseClick(panel.model_catalog_status.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "ready")
    assert panel.promoted_combo.currentData().model_id == s.model_id


def test_queued_result_rechecks_exact_project_generation_before_ui(workspace, qtbot):
    s = workspace
    s.co.activate(open_canvas_sample=False)
    owner = s.co._model_catalog_refresh
    qtbot.waitUntil(lambda: s.co.training_panel.model_catalog_status.state == "ready")
    result = owner.current_result
    # Result already queued before a same-path project reopen must not update new UI.
    s.binding.project_generation += 1
    s.co.training_panel.set_project_models((), active_model_ids={}, current_task_ref="")
    model_delivery.apply_model_catalog(s.co, result)
    assert s.co.training_panel.promoted_combo.count() == 0
    s.co.sync_project_context()
    qtbot.waitUntil(lambda: s.co.training_panel.model_catalog_status.state == "ready"
                   and owner.current_result is not None)
    assert owner.current_result.request.context.project_generation == "generation:2"


def test_catalog_status_retranslation_preserves_machine_state_and_error(qtbot):
    from learning_workspace.model_catalog_status import ModelCatalogStatus
    widget = ModelCatalogStatus()
    qtbot.addWidget(widget)
    widget.resize(420, 160)
    widget.set_state("failed", "original/checkpoint: digest mismatch")
    widget.show()
    QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.state == "failed" and widget.details.toPlainText() == "original/checkpoint: digest mismatch"
    assert "Каталог моделей не прошёл проверку" in widget.label.text()
    assert widget.refresh_button.accessibleName() == "Обновить модели"
    assert widget.label.wordWrap() and widget.label.accessibleName() == widget.label.text()
    assert widget.refresh_button.isEnabled()


def test_model_activation_visible_action_uses_the_same_async_owner(workspace, qtbot):
    s = workspace
    second_id, _, _ = create_catalog_fixture(s.co._workspace_root_override / "artifacts",
                                             token="b"*32, name="Another model", active=False)
    s.co.activate(open_canvas_sample=False)
    panel = s.co.training_panel
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "ready")
    index = next(i for i in range(panel.promoted_combo.count())
                 if panel.promoted_combo.itemData(i).model_id == second_id)
    panel.workspace_tabs.setCurrentWidget(panel.model_scroll)
    panel.promoted_combo.setCurrentIndex(index)
    panel.model_scroll.ensureWidgetVisible(panel.make_active_button)
    qtbot.waitUntil(lambda: not panel.make_active_button.visibleRegion().isEmpty())
    assert panel.make_active_button.isEnabled()
    qtbot.mouseClick(panel.make_active_button, Qt.MouseButton.LeftButton)
    assert panel.model_catalog_status.state == "checking"
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "ready")
    assert panel.promoted_combo.currentData().model_id == second_id
    assert not panel.make_active_button.isEnabled()
    assert s.co._model_catalog_refresh.current_result.activated_model_id == second_id


def test_closed_store_removes_catalog_actions_and_does_not_accept_old_queued_result(workspace, qtbot):
    s = workspace
    s.co.activate(open_canvas_sample=False)
    qtbot.waitUntil(lambda: s.co.training_panel.model_catalog_status.state == "ready")
    old = s.co._model_catalog_refresh.current_result
    s.co._close_store()
    model_delivery.apply_model_catalog(s.co, old)
    assert s.co.current_store is None
    assert s.co.training_panel.model_catalog_status.state == "idle"
    assert s.co.training_panel.promoted_combo.count() == 0
    assert not s.co.training_panel.export_button.isEnabled()


def test_lab_rebinds_existing_workspace_override_instead_of_reusing_old_scope(workspace, qtbot, tmp_path):
    from application_test_lab.journeys.learning_catalog import _install_fixture_scope
    s = workspace
    co = s.co
    co.activate(open_canvas_sample=False)
    qtbot.waitUntil(lambda: co.training_panel.model_catalog_status.state == "ready")
    old_root = co._artifacts.root_dir
    fixture_root = tmp_path / "journey" / "fixture"
    database = fixture_root / "datasets" / "C" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(database, draft_id="dataset:C", name="C"):
        pass
    model_id, _, _ = create_catalog_fixture(fixture_root / "artifacts", token="c"*32)
    _install_fixture_scope(co, fixture_root)
    qtbot.waitUntil(lambda: co.training_panel.model_catalog_status.state == "ready")
    assert co._scope_identity == "workspace-override"
    assert co._artifacts.root_dir == fixture_root / "artifacts" != old_root
    assert co.current_store.draft_id == "dataset:C"
    assert co.training_panel.promoted_combo.currentData().model_id == model_id
    assert co._model_catalog_refresh.current_result.request.context.artifact_root == str(fixture_root / "artifacts")


@pytest.fixture
def occupied_catalog_capacity(qtbot):
    from PySide6.QtCore import QObject
    from learning_workspace.model_catalog_refresh import CatalogContext, CatalogResult, ModelCatalogRefresh
    entered = [threading.Event(), threading.Event()]
    releases = [threading.Event(), threading.Event()]
    owners, services = [], []
    for index in range(2):
        owner = QObject()
        owner.context = CatalogContext("project:blocker", "generation:1", "blocker", "unused",
                                       "unused", f"dataset:blocker-{index}", "classification.single_label.v1", 0)
        def reader(request, checkpoint, i=index):
            entered[i].set()
            assert releases[i].wait(10), "Capacity fixture was not released"
            checkpoint()
            return CatalogResult(request)
        service = ModelCatalogRefresh(owner, lambda obj: obj.context, reader=reader)
        owners.append(owner)
        services.append(service)
        service.request(owner.context)
    try:
        qtbot.waitUntil(lambda: all(event.is_set() for event in entered))
        yield SimpleNamespace(services=services, releases=releases)
    finally:
        for event in releases:
            event.set()
        for service in services:
            service.close()
        qtbot.waitUntil(lambda: all(not service.busy for service in services), timeout=5000)
        for owner in owners:
            owner.deleteLater()


@pytest.fixture
def capacity_workspace(occupied_catalog_capacity, workspace):
    # Construct capacity first: workspace shutdown must precede the blocking
    # fixture's event-loop cleanup, which can deliver deferred widget deletion.
    return workspace, occupied_catalog_capacity


def test_capacity_stale_pending_retires_checking_then_visible_refresh_is_fresh(
    capacity_workspace, qtbot, monkeypatch, qapp,
):
    from learning_workspace.model_catalog_refresh import read_catalogs
    s, occupied_catalog_capacity = capacity_workspace
    co, panel = s.co, s.co.training_panel
    owner = co._model_catalog_refresh
    handled, settled = [], []
    original_apply = model_delivery.apply_model_catalog
    def observe_apply(target, result):
        original_apply(target, result)
        if target is co:
            assert QThread.currentThread() == qapp.thread()
            handled.append((result, panel.model_catalog_status.state))
    monkeypatch.setattr(model_delivery, "apply_model_catalog", observe_apply)
    owner.settled.connect(lambda: settled.append(True))
    co.activate(open_canvas_sample=False)
    panel.workspace_tabs.setCurrentWidget(panel.model_scroll)
    pending = owner._pending
    assert pending is not None and owner._thread is None and owner.started_count == 0
    assert panel.model_catalog_status.state == "checking"
    # Exact provider changes without another refresh; this was the silent-drop branch.
    s.binding.project_generation += 1
    occupied_catalog_capacity.releases[0].set()
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "stale", timeout=5000)
    assert owner.discarded == 1 and owner.started_count == 0 and not owner.busy
    assert owner not in owner._registry.owners and settled == [True]
    assert owner.current_result is None and panel.promoted_combo.count() == 0
    assert not panel.export_button.isEnabled() and not panel.make_active_button.isEnabled()
    retired, state = handled[-1]
    assert retired.request == pending and retired.stale and not retired.catalogs
    assert state == "stale" and not owner.matches(pending)
    QCoreApplication.sendEvent(panel.model_catalog_status, QEvent(QEvent.Type.LanguageChange))
    assert panel.model_catalog_status.label.text() == "Контекст изменился. Обновите каталог моделей."
    assert panel.model_catalog_status.label.accessibleName() == panel.model_catalog_status.label.text()

    entered, release = threading.Event(), threading.Event()
    s.gates.append(release)
    def held_refresh(request, checkpoint):
        entered.set()
        assert release.wait(8), "Fresh catalog was not released"
        return read_catalogs(request, checkpoint)
    owner._reader = held_refresh
    button = panel.model_catalog_status.refresh_button
    panel.model_scroll.ensureWidgetVisible(button)
    qtbot.waitUntil(lambda: not button.visibleRegion().isEmpty())
    assert button.isEnabled()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    assert panel.model_catalog_status.state == "checking" and owner.started_count == 1
    count = len(handled)
    owner.result_ready.emit(retired)  # Requeue the real old terminal behind a newer UI request.
    qtbot.waitUntil(lambda: len(handled) > count)
    assert handled[-1] == (retired, "checking")
    release.set()
    qtbot.waitUntil(lambda: panel.model_catalog_status.state == "ready", timeout=5000)
    assert owner.current_result.request.generation > pending.generation
    assert owner.current_result.request.context.project_generation == "generation:2"
    assert panel.promoted_combo.currentData().model_id == s.model_id


@pytest.mark.parametrize("transition", ["unbind", "shutdown"])
def test_queued_stale_pending_cannot_overwrite_later_owner_transition(
    capacity_workspace, qtbot, monkeypatch, transition,
):
    s, occupied_catalog_capacity = capacity_workspace
    co, panel = s.co, s.co.training_panel
    owner = co._model_catalog_refresh
    handled = []
    original_apply = model_delivery.apply_model_catalog
    def observe_apply(target, result):
        original_apply(target, result)
        if target is co:
            handled.append(result)
    monkeypatch.setattr(model_delivery, "apply_model_catalog", observe_apply)
    # The coordinator slot is queued. A direct observer can invalidate it before delivery.
    def transition_before_delivery(result):
        if result.stale:
            if transition == "unbind":
                co._close_store()
            else:
                co.shutdown()
    owner.result_ready.connect(transition_before_delivery, Qt.ConnectionType.DirectConnection)
    co.activate(open_canvas_sample=False)
    assert owner._pending is not None and owner._thread is None
    s.binding.project_generation += 1
    occupied_catalog_capacity.releases[0].set()
    qtbot.waitUntil(lambda: bool(handled), timeout=5000)
    assert handled[-1].stale
    assert panel.model_catalog_status.state == "idle"
    assert owner.current_result is None and not owner.busy
    assert not owner.is_current_request(handled[-1].request)
    assert panel.promoted_combo.count() == 0
