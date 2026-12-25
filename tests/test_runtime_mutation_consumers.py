"""Retained GUI/CLI mutation owners; no actual install, removal or probes."""
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from runtime.dependencies.install_operation import InstallOperationOutcome
from runtime.dependencies.install_process import InstallProcessError
from runtime.dependencies.installer import RuntimeDependencyInstallResult


@pytest.mark.parametrize("clean,primary_code", [
    (False, "removed"), (True, "removed"), (True, "install_command_failed"),
])
def test_cli_remove_retries_only_original_cleanup_and_preserves_outcome(monkeypatch, clean, primary_code):
    from runtime.dependencies import cli

    calls = []
    snapshot = SimpleNamespace(to_dict=lambda: {"synthetic": True})
    result = RuntimeDependencyInstallResult(primary_code == "removed", primary_code, "original", "fixture.log")
    original = SimpleNamespace(cleanup_error_code="install_destination_release_incomplete")

    def finish():
        calls.append(("cleanup", original))
        return clean

    original.finish_cleanup = finish
    original.outcome = lambda: InstallOperationOutcome(result, True, None)
    service = SimpleNamespace(
        manifest=SimpleNamespace(by_id=lambda: {"script.runtime": object()}),
        refresh_status=lambda **kwargs: (calls.append(("refresh", kwargs)), snapshot)[1],
    )
    target = SimpleNamespace(component_id="script.runtime", to_dict=lambda: {"id": "script.runtime"})

    class Installer:
        log = SimpleNamespace(path=Path("fixture.log"))

        def __init__(self, **kwargs):
            pass

        def build_remove_targets(self, supplied, **kwargs):
            assert supplied is snapshot
            return (target,)

        def validate_remove_targets(self, targets, **kwargs):
            return ()

        def install_group_summary(self, targets):
            return ()

        def remove_targets(self, targets, **kwargs):
            calls.append(("remove", targets))
            error = InstallProcessError("install_cleanup_pending")
            error.operation = original
            raise error

    monkeypatch.setattr(cli, "_service_for_args", lambda *a, **kw: service)
    monkeypatch.setattr(cli, "RuntimeDependencyInstaller", Installer)
    args = SimpleNamespace(component=["script.runtime"], dry_run=False)
    code, payload = cli._remove(args)
    assert args._retained_install_operation is original
    assert sum(name == "remove" for name, _ in calls) == 1
    assert [value for name, value in calls if name == "cleanup"] == [original]
    assert payload["action"] == "remove"
    if clean:
        assert code == (0 if result.ok else 3)
        assert payload["code"] == primary_code and "snapshot" in payload
        assert sum(name == "refresh" for name, _ in calls) == 2
    else:
        assert code == 3 and payload["code"] == "install_cleanup_pending"
        assert not payload["cleanup_complete"] and "snapshot" not in payload
        assert sum(name == "refresh" for name, _ in calls) == 1


class Removal:
    def __init__(self, *, pending=False, busy=False):
        self.pending = pending
        self.busy = busy
        self.cleanup_complete = False
        self.cleanup_error_code = None
        self.entered = threading.Event()
        self.release = threading.Event()
        self.runs = self.retries = self.stops = 0
        self.thread_ids = []

    def run(self, *, wait_for_cleanup):
        assert wait_for_cleanup
        self.runs += 1
        self.thread_ids.append(threading.get_ident())
        self.entered.set()
        if self.pending:
            self.cleanup_error_code = "install_destination_release_incomplete"
            assert self.release.wait(5), "test must release its original fake owner"
        self.cleanup_complete = True
        self.cleanup_error_code = None
        result = RuntimeDependencyInstallResult(
            not self.busy, "install_destination_busy" if self.busy else "removed",
            "busy" if self.busy else "removed", "fixture.log")
        return InstallOperationOutcome(result, True, None)

    def request_stop(self):
        self.stops += 1

    def retry_cleanup(self):
        self.retries += 1
        self.release.set()


def _gui(tmp_path, monkeypatch, resource):
    from gui import runtime_dependencies_tab as module
    from test_runtime_dependencies import _FakeSettingsManager

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    confirmations, messages, refreshes, constructions = [], [], [], []
    target = SimpleNamespace(component_id="script.runtime", title="Synthetic runtime")

    class Installer:
        def __init__(self, **kwargs):
            pass

        def build_remove_targets(self, snapshot, **kwargs):
            return (target,)

        def build_targets(self, snapshot, **kwargs):
            return (target,)

        def validate_remove_targets(self, targets, **kwargs):
            return ()

        def create_remove_operation(self, targets, *, snapshot):
            constructions.append((targets, snapshot))
            return resource

        def create_install_operation(self, targets, *, component_states):
            constructions.append((targets, component_states))
            return resource

        def remove_targets(self, *args, **kwargs):
            pytest.fail("GUI must dispatch the retained operation, never blocking remove")

    monkeypatch.setattr(module, "RuntimeDependencyInstaller", Installer)
    monkeypatch.setattr(module.QMessageBox, "question", lambda *args: (
        confirmations.append(threading.get_ident()), module.QMessageBox.StandardButton.Yes)[1])
    monkeypatch.setattr(module.notifications, "information", lambda *args: messages.append(("ok", args[-1])))
    monkeypatch.setattr(module.notifications, "critical", lambda *args: messages.append(("error", args[-1])))
    monkeypatch.setattr(module.notifications, "warning", lambda *args: messages.append(("warning", args[-1])))
    tab = module.RuntimeDependenciesTab(_FakeSettingsManager())
    monkeypatch.setattr(tab, "_selected_component_ids", lambda: {"script.runtime"})

    def refresh(**kwargs):
        assert resource.cleanup_complete
        refreshes.append(threading.get_ident())
        return tab._snapshot

    monkeypatch.setattr(tab._service, "refresh_status", refresh)
    tab.show()
    return module, tab, confirmations, messages, refreshes, constructions


def test_gui_remove_keeps_owner_and_retries_cleanup_without_repeating_action(qtbot, tmp_path, monkeypatch):
    resource = Removal(pending=True)
    module, tab, confirmations, messages, refreshes, constructions = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    job = tab._install_job
    try:
        qtbot.mouseClick(tab.remove_local_button, module.Qt.MouseButton.LeftButton)
        qtbot.waitUntil(resource.entered.is_set)
        qtbot.waitUntil(lambda: job.cleanup_error_code is not None)
        assert tab._install_operation is resource and not refreshes
        assert tab._install_request.operation == "runtime_dependency_remove"
        assert resource.thread_ids == [resource.thread_ids[0]] and resource.thread_ids[0] != threading.get_ident()
        assert confirmations == [threading.get_ident()] and len(constructions) == 1
        assert "Повторить" in tab.install_local_button.text()
        assert not tab.remove_local_button.isEnabled()
        tab._remove_local_dependencies()  # Admission still blocks a direct slot invocation.
        assert len(constructions) == 1
        qtbot.mouseClick(tab.install_local_button, module.Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not job.is_running)
        assert resource.runs == resource.retries == 1
        assert tab._install_operation is None
        assert refreshes == resource.thread_ids
        assert messages and messages[-1][0] == "ok" and "Удаление" in messages[-1][1]
    finally:
        resource.release.set()
        qtbot.waitUntil(lambda: not job.is_running)


def test_gui_busy_remove_is_reported_without_queue_or_replay(qtbot, tmp_path, monkeypatch):
    resource = Removal(busy=True)
    module, tab, confirmations, messages, refreshes, constructions = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    qtbot.mouseClick(tab.remove_local_button, module.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messages))
    qtbot.waitUntil(lambda: not tab._install_job.is_running)
    assert len(confirmations) == len(constructions) == resource.runs == 1
    assert resource.retries == 0 and refreshes == []
    assert messages[-1][0] == "error" and "install_destination_busy" in messages[-1][1]


def test_gui_deleted_remove_owner_stays_available_for_same_resource_retry(qtbot, tmp_path, monkeypatch):
    from runtime.qt_jobs import _job_registry
    from shiboken6 import isValid

    resource = Removal(pending=True)
    module, tab, _, messages, _, _ = _gui(tmp_path, monkeypatch, resource)
    job = tab._install_job
    try:
        qtbot.mouseClick(tab.remove_local_button, module.Qt.MouseButton.LeftButton)
        qtbot.waitUntil(resource.entered.is_set)
        qtbot.waitUntil(lambda: job.cleanup_error_code is not None)
        tab.deleteLater()
        registry = _job_registry()
        qtbot.waitUntil(lambda: not isValid(tab) and bool(registry.notices))
        assert resource.stops and not resource.cleanup_complete
        notice = next(iter(registry.notices.values()))
        qtbot.mouseClick(notice.dialog.retry_button, module.Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not registry.jobs)
        assert resource.cleanup_complete and resource.runs == resource.retries == 1
        assert messages == []
    finally:
        resource.release.set()
        qtbot.waitUntil(lambda: not job.is_running)


@pytest.mark.parametrize("primary_code", ["install_command_failed", "install_cancelled"])
def test_gui_partial_install_facts_survive_failure_or_cancellation(qtbot, tmp_path, monkeypatch, primary_code):
    from runtime.dependencies.state_store import RuntimeDependencySnapshot

    resource = Removal()
    _, tab, _, messages, _, _ = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    snapshot = RuntimeDependencySnapshot(components=())
    saves = []

    def run(*, wait_for_cleanup):
        resource.cleanup_complete = True
        result = RuntimeDependencyInstallResult(
            False, primary_code, "original failure", "partial.log", refreshed_snapshot=snapshot)
        return InstallOperationOutcome(result, True, None)

    monkeypatch.setattr(resource, "run", run)
    monkeypatch.setattr(tab._service.state_store, "save", lambda value: saves.append((value, resource.cleanup_complete)))
    tab._start_runtime_mutation(resource, kind="install")
    qtbot.waitUntil(lambda: not tab._install_job.is_running)
    assert saves == [(snapshot, True)]
    if primary_code == "install_cancelled":
        assert messages == []
    else:
        assert messages[-1][0] == "error" and primary_code in messages[-1][1]
        assert "partial.log" in messages[-1][1]


@pytest.mark.parametrize("consumer", ["gui", "cli"])
def test_confirmed_remove_is_not_reclassified_when_status_refresh_fails(qtbot, tmp_path, monkeypatch, consumer):
    def failed_refresh(**kwargs):
        raise RuntimeError("synthetic projection failure")

    if consumer == "cli":
        from runtime.dependencies import cli

        result = RuntimeDependencyInstallResult(True, "removed", "confirmed", "removed.log")
        payload = cli._mutation_payload(SimpleNamespace(refresh_status=failed_refresh), result,
                                        action="remove", plan={})
        assert payload["ok"] and payload["code"] == "removed"
        assert payload["status_refreshed"] is False and "snapshot" not in payload
        assert payload["status_refresh_error"] == "synthetic projection failure"
        assert payload["log_path"] == "removed.log"
        return
    resource = Removal()
    module, tab, _, messages, _, _ = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    monkeypatch.setattr(tab._service, "refresh_status", failed_refresh)
    qtbot.mouseClick(tab.remove_local_button, module.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messages))
    qtbot.waitUntil(lambda: not tab._install_job.is_running)
    assert resource.runs == 1 and resource.cleanup_complete
    assert messages[-1][0] == "warning"
    assert "Операция завершена, статус не обновлён" in messages[-1][1]
    assert "synthetic projection failure" in messages[-1][1] and "fixture.log" in messages[-1][1]


@pytest.mark.parametrize("kind", ["install", "remove"])
def test_gui_stale_cached_policy_blocks_factory_and_dispatch(qtbot, tmp_path, monkeypatch, kind):
    from runtime.dependencies.service import RuntimeDependencyServiceError

    resource = Removal()
    module, tab, confirmations, messages, refreshes, constructions = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    reviewed = tab._snapshot
    guarded = []

    def stale(snapshot):
        assert snapshot is reviewed
        assert len(confirmations) == (1 if kind == "remove" else 0)
        guarded.append(snapshot)
        raise RuntimeDependencyServiceError("runtime_dependency_policy_stale")

    monkeypatch.setattr(tab._service, "require_current_policy", stale)
    button = tab.remove_local_button if kind == "remove" else tab.install_local_button
    qtbot.mouseClick(button, module.Qt.MouseButton.LeftButton)
    assert guarded == [reviewed]
    assert not constructions and not resource.runs and not refreshes
    assert not tab._install_job.is_running
    assert messages[-1][0] == "error" and "runtime_dependency_policy_stale" in messages[-1][1]


@pytest.mark.parametrize("kind", ["install", "remove"])
def test_gui_admission_keeps_reviewed_snapshot_and_selection_without_refresh(qtbot, tmp_path, monkeypatch, kind):
    from runtime.dependencies.state_store import RuntimeDependencySnapshot
    from test_runtime_install_operation import state

    resource = Removal(busy=True)
    module, tab, confirmations, messages, refreshes, constructions = _gui(tmp_path, monkeypatch, resource)
    qtbot.addWidget(tab)
    component = state("script.runtime", tmp_path / "venv/Scripts/python.exe")
    reviewed = RuntimeDependencySnapshot(components=(component,))
    tab._snapshot = reviewed
    guarded = []

    def accept(snapshot):
        assert snapshot is reviewed
        assert len(confirmations) == (1 if kind == "remove" else 0)
        guarded.append(snapshot)
        tab._snapshot = RuntimeDependencySnapshot(components=())
        monkeypatch.setattr(tab, "_selected_component_ids", lambda: pytest.fail("selection reread after admission"))

    monkeypatch.setattr(tab._service, "require_current_policy", accept)
    button = tab.remove_local_button if kind == "remove" else tab.install_local_button
    qtbot.mouseClick(button, module.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messages))
    qtbot.waitUntil(lambda: not tab._install_job.is_running)
    assert guarded == [reviewed] and resource.runs == 1 and not refreshes
    assert len(constructions) == 1
    if kind == "install":
        assert constructions[0][1] == {component.id: component}
    else:
        assert constructions[0][1] is reviewed
    assert messages[-1][0] == "error" and "install_destination_busy" in messages[-1][1]
