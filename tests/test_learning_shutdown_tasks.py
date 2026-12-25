"""ML exit warnings and nonblocking runtime preparation retirement."""
from types import SimpleNamespace
import threading

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QWidget
from shiboken6 import delete, isValid

from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.training_controller import ImageTrainingController
from learning_workspace.training_environment_dialog import (
    TrainingEnvironmentDialog, _TrainingRuntimeInstallWorker,
    _TrainingRuntimeDownloadWorker,
)
from runtime.dependencies.state_store import RuntimeDependencyComponentState, RuntimeDependencySnapshot


@pytest.mark.parametrize("policy", ["attached", "detached", "ray"])
def test_training_warning_matches_existing_shutdown_policy(qtbot, tmp_path, policy):
    controller = ImageTrainingController(workspace_root=tmp_path)
    stopped = []
    if policy == "ray":
        controller._external_record = SimpleNamespace(is_terminal=False)
    else:
        controller._run_control = object()
        if policy == "attached":
            controller._supervisor_lane = SimpleNamespace(close=lambda: stopped.append(True))
    messages = controller.describe_shutdown_tasks()
    assert len(messages) == 1
    assert ("продолжится" in messages[0]) is (policy != "attached")
    controller.request_shutdown()
    assert stopped == ([True] if policy == "attached" else [])
    assert controller.describe_shutdown_tasks() == []
    controller.deleteLater()


def test_workspace_warns_about_import_and_assistant_between_jobs():
    owner = SimpleNamespace(
        _training_controller=None,
        _job_controller=SimpleNamespace(is_running=True),
        _job_kind="capture-import-materialize",
        dataset_assistant=SimpleNamespace(is_busy=True),
        demo_training_suite=SimpleNamespace(is_running=False),
        tr=lambda text: text,
    )
    messages = LearningWorkspaceCoordinator.describe_shutdown_tasks(owner)
    assert len(messages) == 2
    assert "Импорт датасета" in messages[0]
    assert "Непринятые результаты" in messages[1]
    owner._job_controller.is_running = False
    assert len(LearningWorkspaceCoordinator.describe_shutdown_tasks(owner)) == 1


class Service:
    def load_snapshot(self):
        return RuntimeDependencySnapshot(components=(RuntimeDependencyComponentState(
            id="ml.runtime", title="ML dependencies", group="ml", feature_gate="ml_analysis",
            selected_source="local", effective_source="local", status="missing",
            local_status="missing", global_status="missing", enabled=True,
        ),))


def test_runtime_install_shutdown_keeps_event_loop_and_receiver_alive(qtbot, monkeypatch):
    host = QWidget()
    qtbot.addWidget(host)
    dialog = TrainingEnvironmentDialog(service=Service(), parent=host)
    jobs = dialog._jobs
    worker = _TrainingRuntimeInstallWorker(targets=(), component_states={})
    entered, release = threading.Event(), threading.Event()

    def install(_self, *_args, **_kwargs):
        entered.set()
        release.wait(5)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(
        "learning_workspace.training_environment_dialog.RuntimeDependencyInstaller.install_targets",
        install,
    )
    thread = jobs.create_thread(worker)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.completed.connect(dialog._on_install_completed)
    worker.finished.connect(thread.quit)
    worker.finished.connect(worker.deleteLater)
    dialog._install_thread, dialog._install_worker = thread, worker
    successors = []
    monkeypatch.setattr(dialog, "_start_status_refresh", lambda **kwargs: successors.append(kwargs))
    try:
        thread.start()
        qtbot.waitUntil(entered.is_set)
        assert "после окончания установки" in dialog.describe_shutdown_tasks()[0]
        host.hide()
        assert jobs.barrier.active_task_descriptions(host) == dialog.describe_shutdown_tasks()
        dialog.shutdown()
        assert jobs.barrier.active_task_descriptions(host) == []
        assert thread in jobs.jobs and isValid(dialog)
        assert dialog.parentWidget() is None
        delete(host)
        assert isValid(dialog) and thread.isRunning()
        turns = []
        QTimer.singleShot(0, lambda: turns.append(True))
        qtbot.waitUntil(lambda: turns == [True])
        assert jobs.barrier.forget(jobs) is False
        assert successors == []
    finally:
        if isValid(dialog):
            dialog.shutdown()
        release.set()
        qtbot.waitUntil(lambda: not isValid(jobs), timeout=5000)
    assert not isValid(dialog) and not successors


def test_shutdown_revokes_runtime_download_followup(qtbot):
    dialog = TrainingEnvironmentDialog(service=Service())
    worker = _TrainingRuntimeDownloadWorker(
        archive_url="unused", expected_signer_thumbprint="unused", require_trusted_chain=False,
    )
    thread = dialog._jobs.create_thread(worker, request_stop=worker.cancel)
    assert "отменена" in dialog.describe_shutdown_tasks()[0]
    # A not-yet-started job is still safely retired and cannot launch install.
    dialog.shutdown()
    assert worker._cancel_requested
    dialog._on_download_completed(SimpleNamespace(archive_path="unused"))
    QCoreApplication.processEvents()
    assert not dialog._status_followup
