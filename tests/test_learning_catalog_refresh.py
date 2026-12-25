"""Focused catalog I/O / Qt lifecycle tests. No training, models or external I/O."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest
from PySide6.QtCore import QObject, QThread, QTimer, Qt, Slot
from shiboken6 import isValid

from application_test_lab.fixtures.model_catalog import create_catalog_fixture
from learning_workspace import model_catalog_refresh as module
from learning_workspace.model_catalog_refresh import CatalogContext, CatalogRequest, ModelCatalogRefresh, read_catalogs
from project_core import ArtifactStore


def context(root, **changes):
    value = CatalogContext("project:test", "generation:1", "scope:test", str(root),
                           str(root / "draft.sqlite3"), "dataset:A", module.TASKS[0], 0)
    return replace(value, **changes)


class Owner(QObject):
    def __init__(self, current):
        super().__init__()
        self.current = current
        self.results, self.threads = [], []

    @Slot(object)
    def receive(self, result):
        self.results.append(result)
        self.threads.append(QThread.currentThread())


@pytest.fixture
def session(tmp_path, qtbot):
    root = tmp_path / "artifacts"
    model_id, checkpoint, digest = create_catalog_fixture(root)
    owner = Owner(context(root))
    service = ModelCatalogRefresh(owner, lambda obj: obj.current)
    service.result_ready.connect(owner.receive, Qt.ConnectionType.QueuedConnection)
    gates = []
    yield SimpleNamespace(root=root, model_id=model_id, checkpoint=checkpoint, digest=digest,
                          owner=owner, service=service, gates=gates)
    for gate in gates:
        gate.set()
    service.close()
    qtbot.waitUntil(lambda: not service.busy, timeout=5000)
    if isValid(owner):
        owner.deleteLater()


def hold_digest(session, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    session.gates.append(release)
    original = ArtifactStore.current_digest
    threads = []
    def slow(store, ref):
        if str(ref) == session.checkpoint and store.root_dir == session.root:
            threads.append(QThread.currentThread())
            if not entered.is_set():
                entered.set()
                assert release.wait(5), "Test did not release its digest barrier"
        return original(store, ref)
    monkeypatch.setattr(ArtifactStore, "current_digest", slow)
    return entered, release, threads


def test_real_digest_runs_off_gui_and_event_loop_remains_responsive(session, qtbot, monkeypatch, qapp):
    s = session
    entered, release, threads = hold_digest(s, monkeypatch)
    ticks = []
    timer = QTimer(s.owner)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(10)
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    before = len(ticks)
    qtbot.waitUntil(lambda: len(ticks) >= before + 8, timeout=500)
    assert s.service.busy and not s.owner.results
    release.set()
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    result = s.owner.results[0]
    assert not result.error and not result.cancelled
    assert dict(result.catalogs)[module.TASKS[0]].models[0].checkpoint_digest == s.digest
    assert threads and all(thread != qapp.thread() for thread in threads)
    assert s.owner.threads == [qapp.thread()]


def test_replacement_coalesces_and_only_current_dataset_receives_result(session, qtbot, monkeypatch):
    s = session
    entered, release, _ = hold_digest(s, monkeypatch)
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    first = s.service._thread
    for index in range(20):
        s.owner.current = replace(s.owner.current, dataset_id=f"dataset:{index}", binding_generation=index+1)
        s.service.request(s.owner.current)
    assert s.service._thread is first and first.isRunning()
    assert s.service.started_count == 1
    release.set()
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    assert s.owner.results[0].request.context == s.owner.current
    assert s.service.started_count == 2 and s.service.discarded == 1


@pytest.mark.parametrize("changes", [
    {"project_ref": "project:B"}, {"project_generation": "generation:2"},
    {"artifact_root": "another-root"}, {"dataset_id": "dataset:B"},
    {"database_path": "another-database"}, {"task_ref": module.TASKS[1]},
    {"binding_generation": 2}])
def test_exact_context_rejects_late_result_even_without_refresh(session, qtbot, monkeypatch, changes):
    s = session
    entered, release, _ = hold_digest(s, monkeypatch)
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    s.owner.current = replace(s.owner.current, **changes)
    release.set()
    # result_ready is queued: native finish and consumer delivery are distinct.
    qtbot.waitUntil(lambda: not s.service.busy and bool(s.owner.results))
    assert len(s.owner.results) == 1 and s.owner.results[0].stale
    assert not s.owner.results[0].catalogs and not s.owner.results[0].error
    assert s.service.current_result is None and s.service.discarded == 1


def test_integrity_error_is_not_empty_success_and_retry_rechecks_bytes(session, qtbot):
    s = session
    path = s.root / s.checkpoint
    original = path.read_bytes()
    path.write_bytes(b"changed checkpoint")
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    result = s.owner.results[0]
    assert "dependency changed" in result.error and not result.catalogs
    assert s.service.current_result is None
    path.write_bytes(original)
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 2)
    assert not s.owner.results[1].error


@pytest.mark.parametrize("destroy", [False, True])
def test_close_or_deleted_owner_retains_running_thread_until_real_finish(session, qtbot, monkeypatch, destroy):
    s = session
    entered, release, _ = hold_digest(s, monkeypatch)
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    thread = s.service._thread
    if destroy:
        s.owner.deleteLater()
        qtbot.waitUntil(lambda: not isValid(s.owner))
    else:
        started = time.monotonic()
        s.service.close()
        assert time.monotonic() - started < 0.1
    assert thread.isRunning() and thread.parent() is None
    assert s.service in s.service._registry.owners
    release.set()
    qtbot.waitUntil(lambda: not s.service.busy)
    assert not s.owner.results and s.service not in s.service._registry.owners


def test_early_finished_signal_cannot_release_native_thread_or_start_replacement(session, qtbot, monkeypatch):
    s = session
    entered, release = threading.Event(), threading.Event()
    s.gates.append(release)
    original = module._CatalogThread.run
    def run(thread):
        original(thread)
        if thread.request.generation == 1:
            entered.set()
            thread.finished.emit()  # Result available; real native thread deliberately still running.
            assert release.wait(5)
    monkeypatch.setattr(module._CatalogThread, "run", run)
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    qtbot.wait(50)
    assert s.service.busy and not s.owner.results
    assert not module.application_shutdown_barrier().forget(s.service._registry)
    s.service.request(s.owner.current)
    assert s.service.started_count == 1
    release.set()
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    assert s.owner.results[0].request.generation == 2
    assert module.application_shutdown_barrier().forget(s.service._registry)


def test_activation_is_verified_in_worker_and_preserves_exact_selected_model(session, qtbot):
    s = session
    other, _, _ = create_catalog_fixture(s.root, token="b"*32, name="B", active=False)
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    selected = next(m for m in dict(s.owner.results[-1].catalogs)[module.TASKS[0]].models if m.model_id == other)
    s.service.request(s.owner.current, preferred_model_id=other, activate_model=selected)
    qtbot.waitUntil(lambda: len(s.owner.results) == 2)
    result = s.owner.results[-1]
    assert not result.error and result.activated_model_id == other
    assert dict(result.catalogs)[module.TASKS[0]].active_model_id == other


def test_stale_error_and_queued_ui_result_are_revoked(session, qtbot):
    s = session
    entered, release = threading.Event(), threading.Event()
    s.gates.append(release)
    def reader(request, checkpoint):
        if request.generation == 1:
            entered.set()
            assert release.wait(5)
            raise OSError("delayed failure of A")
        return read_catalogs(request, checkpoint)
    s.service._reader = reader
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    s.service.request(s.owner.current)
    release.set()
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    assert not s.owner.results[0].error and s.owner.results[0].request.generation == 2
    previous = s.owner.results[0]
    s.service.invalidate()
    assert not s.service.matches(previous.request)


def test_activation_commit_is_not_erased_by_subsequent_catalog_failure(session, qtbot, monkeypatch):
    from training_experiments import set_active_promoted_model
    import training_experiments
    s = session
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    model = dict(s.owner.results[0].catalogs)[module.TASKS[0]].models[0]
    def activate_then_damage(*args, **kwargs):
        selected = set_active_promoted_model(*args, **kwargs)
        (s.root / s.checkpoint).write_bytes(b"post-commit corruption")
        return selected
    monkeypatch.setattr(training_experiments, "set_active_promoted_model", activate_then_damage)
    s.service.request(s.owner.current, activate_model=model)
    qtbot.waitUntil(lambda: len(s.owner.results) == 2)
    result = s.owner.results[-1]
    assert result.error and result.activated_model_id == model.model_id
    assert s.service.current_result is None


def test_thread_start_failure_has_one_terminal_result_and_releases_registry(session, qtbot, monkeypatch):
    s = session
    def fail_start(_thread):
        raise RuntimeError("injected Thread.start failure")
    monkeypatch.setattr(module._CatalogThread, "start", fail_start)
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    assert "Thread.start failure" in s.owner.results[0].error
    assert not s.service.busy and s.service not in s.service._registry.owners


def test_closed_workspaces_cannot_accumulate_unbounded_native_readers(tmp_path, qtbot):
    entered = [threading.Event() for _ in range(3)]
    releases = [threading.Event() for _ in range(3)]
    owners = [Owner(context(tmp_path, dataset_id=f"dataset:{i}")) for i in range(3)]
    def reader_for(index):
        def reader(request, checkpoint):
            entered[index].set()
            assert releases[index].wait(5)
            return module.CatalogResult(request)
        return reader
    services = [ModelCatalogRefresh(owner, lambda obj: obj.current, reader=reader_for(i))
                for i, owner in enumerate(owners)]
    try:
        for owner, service in zip(owners, services):
            service.request(owner.current)
        qtbot.waitUntil(lambda: entered[0].is_set() and entered[1].is_set())
        assert not entered[2].is_set() and services[2]._thread is None
        services[0].close()
        qtbot.wait(50)
        assert not entered[2].is_set()
        releases[0].set()
        qtbot.waitUntil(entered[2].is_set)
    finally:
        for release in releases:
            release.set()
        for service in services:
            service.close()
        qtbot.waitUntil(lambda: all(not service.busy for service in services))
        for owner in owners:
            owner.deleteLater()


def test_proposal_worker_revalidates_catalog_before_inference(session, monkeypatch):
    from learning_workspace.ml_process_jobs import MlProcessOperation
    from learning_workspace.workflows import inference, segmentation_proposal_jobs
    s = session
    model_id, checkpoint, _ = create_catalog_fixture(s.root, token="c"*32, task_ref=module.TASKS[2])
    called = []
    monkeypatch.setattr(inference, "inference_preview_job", lambda *a, **k: called.append(True))
    (s.root / checkpoint).write_bytes(b"changed before inference")
    with pytest.raises(Exception, match="dependency changed"):
        segmentation_proposal_jobs.segmentation_proposal_batch_job((), {
            "artifact_root": str(s.root), "samples": [{}], "model_id": model_id},
            SimpleNamespace(checkpoint=lambda: None), lambda *args: None,
            MlProcessOperation())
    assert not called


def test_application_quit_keeps_catalog_thread_owned_until_native_completion(tmp_path):
    import subprocess
    import sys
    script = """
import json, threading
from PySide6.QtCore import QCoreApplication, QObject, QTimer
from learning_workspace.model_catalog_refresh import CatalogContext, CatalogResult, ModelCatalogRefresh
app = QCoreApplication([])
owner = QObject()
context = CatalogContext('project:test','generation:1','test','unused','unused','dataset:test','classification.single_label.v1',0)
entered, release = threading.Event(), threading.Event()
def read(request, checkpoint):
    entered.set()
    if not release.wait(10):
        raise RuntimeError('Catalog test barrier was not released')
    return CatalogResult(request)
service = ModelCatalogRefresh(owner, lambda obj: context, reader=read)
service.request(context)
ticks = []
def tick():
    if entered.is_set() and not ticks:
        ticks.append(True)
        app.quit()
        QTimer.singleShot(150, release.set)
timer = QTimer(); timer.timeout.connect(tick); timer.start(10)
QTimer.singleShot(12000, lambda: app.exit(2))
code = app.exec()
print(json.dumps({'exit':code,'closed':service.closed,'busy':service.busy,'owners':len(app._learning_catalog_registry.owners),'barrier':release.is_set()}))
"""
    result = subprocess.run([sys.executable, '-u', '-c', script], cwd=Path(__file__).parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    import json
    outcome = json.loads(result.stdout.strip().splitlines()[-1])
    assert outcome == {'exit':0,'closed':True,'busy':False,'owners':0,'barrier':True}
    assert 'Destroyed while' not in result.stderr


def test_rejected_application_quit_preserves_catalog_read_and_publication(tmp_path):
    import json
    import os
    import subprocess
    import sys
    script = """
import json, threading
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from learning_workspace.model_catalog_refresh import CatalogContext, CatalogResult, ModelCatalogRefresh
from ui_common.application_shutdown import application_shutdown_barrier
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
class Owner(QWidget):
    allow_close = False
    def closeEvent(self, event):
        if self.allow_close:
            event.accept()
        else:
            event.ignore()
owner = Owner(); owner.show()
context = CatalogContext('project:test','generation:1','test','unused','unused','dataset:test','classification.single_label.v1',0)
entered, release = threading.Event(), threading.Event()
def read(request, checkpoint):
    entered.set()
    if not release.wait(6):
        raise RuntimeError('Catalog test barrier was not released')
    return CatalogResult(request)
service = ModelCatalogRefresh(owner, lambda obj: context, reader=read)
results = []; service.result_ready.connect(results.append)
service.request(context)
state = {'quit_requested':False, 'preserved':False, 'published':False, 'released':False}
def after_veto():
    state['preserved'] = (owner.isVisible() and not service.closed and service.busy
        and not service._registry.quitting and not service._thread.cancelled.is_set()
        and not application_shutdown_barrier().quitting)
    release.set()
def tick():
    if entered.is_set() and not state['quit_requested']:
        state['quit_requested'] = True
        app.quit()
        QTimer.singleShot(0, after_veto)
    elif release.is_set() and not service.busy:
        state['published'] = len(results) == 1 and not results[0].cancelled
        state['released'] = application_shutdown_barrier().snapshot()['resource_count'] == 0
        owner.allow_close = True
        owner.close()
        app.quit()
timer = QTimer(); timer.timeout.connect(tick); timer.start(10)
QTimer.singleShot(8000, release.set)
QTimer.singleShot(9000, lambda: app.exit(2))
state['exit'] = app.exec()
print('CATALOG_VETO=' + json.dumps(state), flush=True)
"""
    result = subprocess.run([sys.executable, '-X', 'utf8', '-u', '-c', script],
        cwd=Path(__file__).parents[1], env={**os.environ, 'QT_QPA_PLATFORM':'offscreen'},
        capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = next(line[len('CATALOG_VETO='):] for line in result.stdout.splitlines()
                   if line.startswith('CATALOG_VETO='))
    assert json.loads(receipt) == {
        'quit_requested':True, 'preserved':True, 'published':True, 'released':True, 'exit':0}
    assert 'Destroyed while' not in result.stderr


@pytest.mark.parametrize("relocated", ["manifest", "checkpoint"])
def test_pending_activation_rejects_same_byte_artifact_relocation(session, qtbot, monkeypatch, relocated):
    import training_experiments
    s = session
    other, _, _ = create_catalog_fixture(s.root, token="b"*32, name="B", active=False)
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    selected = next(m for m in dict(s.owner.results[0].catalogs)[module.TASKS[0]].models
                    if m.model_id == other)
    entered, release = threading.Event(), threading.Event()
    s.gates.append(release)
    def hold_previous(request, checkpoint):
        if request.activate_model is None:
            entered.set()
            assert release.wait(8), "Test must release its pending activation barrier"
            checkpoint()
        return read_catalogs(request, checkpoint)
    s.service._reader = hold_previous
    s.service.request(s.owner.current)
    qtbot.waitUntil(entered.is_set)
    pending = s.service.request(s.owner.current, activate_model=selected)
    assert s.service._pending == pending and s.service.started_count == 2

    artifacts = ArtifactStore(s.root)
    pointer = s.root / "models/active-classification.json"
    pointer_before = pointer.read_bytes()
    original_manifest = (s.root / selected.manifest_ref).read_bytes()
    original_checkpoint = (s.root / selected.checkpoint_ref).read_bytes()
    producer = "test.catalog.exact-selection"
    if relocated == "manifest":
        alias = artifacts.write_bytes("models/aliases/b/manifest.json", original_manifest,
                                      file_ext="json", producer=producer)
    else:
        copied_checkpoint = artifacts.write_bytes("models/aliases/b/model.pt", original_checkpoint,
                                                 file_ext="pt", producer=producer)
        manifest = artifacts.load_json(selected.manifest_ref)
        manifest["checkpoint_ref"] = copied_checkpoint.artifact_ref
        alias = artifacts.write_json("models/aliases/b/manifest.json", manifest, producer=producer)
        assert copied_checkpoint.content_sha256 == selected.checkpoint_digest
    registration_ref = "models/promoted/" + "b"*32 + "/registration.json"
    registration = artifacts.load_json(registration_ref)
    registration.update(manifest_ref=alias.artifact_ref, manifest_digest=alias.content_sha256)
    artifacts.replace_json(registration_ref, registration,
        expected_current_digest=artifacts.current_digest(registration_ref), producer=producer)
    profile = artifacts.load_json(selected.application_profile_ref)
    profile.update(model_manifest_ref=alias.artifact_ref, model_manifest_digest=alias.content_sha256,
                   revision=profile["revision"]+1, previous_profile_digest=selected.application_profile_digest)
    artifacts.replace_json(selected.application_profile_ref, profile,
        expected_current_digest=selected.application_profile_digest, producer=producer)
    # The new closure is valid: refusal must be selection conflict, not invalid fixture data.
    current = next(m for m in module.load_promoted_model_catalog(s.root, task_ref=selected.task_ref).models
                   if m.model_id == selected.model_id)
    assert current.checkpoint_digest == selected.checkpoint_digest
    if relocated == "manifest":
        assert current.manifest_digest == selected.manifest_digest
        assert current.manifest_ref != selected.manifest_ref
    else:
        assert current.checkpoint_ref != selected.checkpoint_ref
    preserved = {str(path.relative_to(s.root)): path.read_bytes() for path in
                 (s.root / registration_ref, s.root / selected.application_profile_ref,
                  s.root / alias.artifact_ref)}
    setter_calls = []
    real_setter = training_experiments.set_active_promoted_model
    def record_setter(*args, **kwargs):
        setter_calls.append((args, kwargs))
        return real_setter(*args, **kwargs)
    monkeypatch.setattr(training_experiments, "set_active_promoted_model", record_setter)
    release.set()
    qtbot.waitUntil(lambda: len(s.owner.results) == 2, timeout=5000)
    result = s.owner.results[-1]
    assert result.request == pending
    assert "Selected model identity changed before activation" in result.error
    assert result.activated_model_id is None and not result.catalogs
    assert not setter_calls and pointer.read_bytes() == pointer_before
    assert (s.root / selected.manifest_ref).read_bytes() == original_manifest
    assert (s.root / selected.checkpoint_ref).read_bytes() == original_checkpoint
    assert all((s.root / ref).read_bytes() == data for ref, data in preserved.items())


def test_independent_activation_status_is_not_frozen_artifact_identity(session, qtbot):
    import training_experiments
    s = session
    other, _, _ = create_catalog_fixture(s.root, token="b"*32, active=False)
    s.service.request(s.owner.current)
    qtbot.waitUntil(lambda: len(s.owner.results) == 1)
    selected = next(m for m in dict(s.owner.results[0].catalogs)[module.TASKS[0]].models if m.model_id == other)
    # Independent pointer update is allowed; refs and all frozen model/profile fields remain exact.
    training_experiments.set_active_promoted_model(s.root, model_id=other, task_ref=selected.task_ref)
    s.service.request(s.owner.current, activate_model=replace(selected, activation_error="old warning"))
    qtbot.waitUntil(lambda: len(s.owner.results) == 2)
    assert not s.owner.results[-1].error and s.owner.results[-1].activated_model_id == other
