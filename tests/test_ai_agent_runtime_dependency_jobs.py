"""Exact Agent mutation controls over retained Qt/native operation owners."""
import gc
import threading
import weakref
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.permissions import AgentPolicy
from runtime.dependencies.install_operation import InstallOperationOutcome
from runtime.dependencies.installer import RuntimeDependencyInstallResult
from runtime.qt_jobs import _job_registry
from tests.test_ai_agent_runtime_dependencies_live import (
    _FakeRuntimeDependencyService, _FakeRuntimeDependencyTarget, _FakeSettingsManager,
)


class RetainedOperation:
    def __init__(self, *, code="installed", pending=False):
        self.cleanup_complete = False
        self.cleanup_error_code = None
        self.code = code
        self.pending = pending
        self.entered = threading.Event()
        self.release = threading.Event()
        self.runs = self.retries = self.stops = 0
        self.worker_ids = []
        self.result = None
        self.refreshed_snapshot = None

    def run(self, *, wait_for_cleanup):
        assert wait_for_cleanup
        self.runs += 1
        self.worker_ids.append(threading.get_ident())
        if self.pending:
            self.cleanup_error_code = "install_lease_cleanup_incomplete"
        self.entered.set()
        assert self.release.wait(8), "test must release its original owner"
        self.result = RuntimeDependencyInstallResult(
            self.code in {"installed", "removed"}, self.code,
            "Synthetic original receipt", "synthetic.log",
            refreshed_snapshot=self.refreshed_snapshot,
        )
        self.cleanup_error_code = None
        self.cleanup_complete = True
        return self.outcome()

    def outcome(self):
        return InstallOperationOutcome(
            self.result if self.cleanup_complete else None,
            self.cleanup_complete, self.cleanup_error_code,
        )

    def request_stop(self):
        self.stops += 1

    def retry_cleanup(self):
        self.retries += 1
        self.release.set()


def make_adapter(operation, *, refresh_fails=False):
    service = _FakeRuntimeDependencyService()
    calls = []
    target = _FakeRuntimeDependencyTarget()

    class Installer:
        def build_targets(self, snapshot, *, include_valid):
            assert snapshot is service.snapshot
            return (target,)

        def build_remove_targets(self, snapshot, *, selected_component_ids):
            assert snapshot is service.snapshot
            return (target,)

        def create_install_operation(self, targets, *, component_states):
            calls.append(("repair", targets, component_states))
            return operation

        def create_remove_operation(self, targets, *, snapshot):
            calls.append(("remove", targets, snapshot))
            return operation

        def validate_target_payloads(self, targets):
            return ()  # Native preview validates; apply uses the retained worker.

        def validate_remove_targets(self, targets, *, snapshot):
            return ()  # Native preview validates; apply uses the retained worker.

    def refresh():
        assert operation.cleanup_complete
        calls.append(("refresh", threading.get_ident()))
        if refresh_fails:
            raise OSError("synthetic readiness unavailable")
        return service.snapshot

    service.refresh_status = refresh
    adapter = RuntimeDependenciesAgentAdapter(
        settings_manager=_FakeSettingsManager(), service=service,
        installer_factory=lambda _service: Installer(),
    )
    return adapter, calls


def action(adapter, suffix, *, job_id=None, preview=False):
    kind = f"runtime_dependency.{suffix}"
    spec = build_default_action_registry().get(kind)
    payload = {"job_id": job_id} if job_id is not None else {"component_id": "voice.local"}
    request = ActionRequest(kind=kind, input_payload=payload, confirmed=True)
    if preview:
        return adapter.preview(request, spec)
    if spec.risk_level.value != 'read_only':
        proposal = adapter.preview(request, spec)
        if proposal.status != ActionStatus.PREVIEW:
            return proposal
        request = replace(request, preview_token=proposal.preview_token)
    return adapter.apply(request, spec)


@pytest.mark.parametrize("command,receipt_key,code", [
    ("repair", "install_result", "installed"),
    ("remove_local", "remove_result", "removed"),
])
def test_long_mutation_is_nonblocking_exact_job_controls_and_single_cleanup_retry(
    qtbot, command, receipt_key, code,
):
    operation = RetainedOperation(code=code, pending=True)
    adapter, calls = make_adapter(operation)
    try:
        result = action(adapter, command)
        assert result.status is ActionStatus.APPLIED
        assert result.output_payload["state"] == "running"
        assert result.output_payload["request_accepted"] is True
        assert receipt_key not in result.output_payload
        job_id = result.output_payload["job_id"]
        qtbot.waitUntil(operation.entered.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        assert operation.worker_ids == [operation.worker_ids[0]]
        assert operation.worker_ids[0] != threading.get_ident()
        status = action(adapter, "job_status", job_id=job_id).output_payload
        assert status["state"] == "cleanup_pending" and not status["cleanup_complete"]
        assert receipt_key not in status and len(calls) == 1
        assert action(adapter, command).error_code == "agent.runtime_dependency.job_busy"
        assert len(calls) == 1  # No second installer/operation admission.
        for control in ("job_status", "cancel_job", "retry_cleanup"):
            stale = action(adapter, control, job_id="foreign")
            assert stale.error_code == "agent.runtime_dependency.job_unknown"
        assert operation.stops == operation.retries == 0
        for control in ("cancel_job", "retry_cleanup"):
            assert action(adapter, control, job_id=job_id, preview=True).status is ActionStatus.PREVIEW
        assert operation.stops == operation.retries == 0
        assert action(adapter, "retry_cleanup", job_id=job_id).output_payload["cleanup_retry_requested"]
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
        terminal = action(adapter, "job_status", job_id=job_id).output_payload
        assert terminal["state"] == "succeeded" and terminal["cleanup_complete"]
        assert terminal[receipt_key]["code"] == code
        assert operation.runs == operation.retries == 1
        assert calls[-1] == ("refresh", operation.worker_ids[0])
        assert not action(adapter, "retry_cleanup", job_id=job_id).output_payload["cleanup_retry_requested"]
        assert not action(adapter, "cancel_job", job_id=job_id).output_payload["cancel_requested"]
    finally:
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)


@pytest.mark.parametrize("code,expected", [
    ("install_cancelled", "cancelled"), ("install_command_failed", "failed"), ("installed", "succeeded"),
])
def test_cancel_does_not_overwrite_original_receipt_or_failed_readiness(qtbot, code, expected):
    operation = RetainedOperation(code=code)
    adapter, _ = make_adapter(operation, refresh_fails=True)
    try:
        job_id = action(adapter, "repair").output_payload["job_id"]
        qtbot.waitUntil(operation.entered.is_set)
        assert action(adapter, "cancel_job", job_id=job_id).output_payload["cancel_requested"]
        assert operation.stops == 1 and not operation.cleanup_complete
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
        status = action(adapter, "job_status", job_id=job_id).output_payload
        assert status["state"] == expected
        assert status["install_result"]["code"] == code
        assert status["refresh_status"] == "failed"
        assert status["refresh_error_code"] == "runtime_dependency_refresh_failed"
    finally:
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)


def test_adapter_disappearance_and_shutdown_keep_original_operation(qtbot, monkeypatch):
    operation = RetainedOperation(pending=True, code="install_cancelled")
    adapter, calls = make_adapter(operation)
    replacement = None
    jobs = None
    registry = _job_registry()
    monkeypatch.setattr(registry, "quitting", False)
    try:
        job_id = action(adapter, "repair").output_payload["job_id"]
        jobs = adapter._mutation_jobs
        assert jobs.parent() is QApplication.instance()
        qtbot.waitUntil(operation.entered.is_set)
        reference = weakref.ref(adapter)
        del adapter
        gc.collect()
        assert reference() is None
        assert jobs.busy and any(entry[3] is operation for entry in registry.jobs.values())
        replacement, _ = make_adapter(RetainedOperation())
        assert action(replacement, "retry_cleanup", job_id=job_id).error_code == "agent.runtime_dependency.job_unknown"
        registry.request_shutdown()
        assert operation.stops and not operation.cleanup_complete
        assert any(entry[3] is operation for entry in registry.jobs.values())
        assert jobs.retry_cleanup(job_id)["cleanup_retry_requested"]
        qtbot.waitUntil(lambda: not jobs.busy)
        assert operation.runs == operation.retries == 1
        assert jobs.snapshot(job_id)["install_result"]["code"] == "install_cancelled"
        assert len([call for call in calls if call[0] == "repair"]) == 1
    finally:
        operation.release.set()
        if jobs is not None:
            qtbot.waitUntil(lambda: not jobs.busy)


def test_completed_old_id_never_controls_next_job(qtbot):
    first = RetainedOperation()
    first.release.set()
    adapter, _ = make_adapter(first)
    old_id = action(adapter, "repair").output_payload["job_id"]
    qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
    second = RetainedOperation(pending=True)
    replacement, _ = make_adapter(second)
    adapter._installer_factory = replacement._installer_factory
    adapter._service = replacement._service
    try:
        current_id = action(adapter, "repair").output_payload["job_id"]
        qtbot.waitUntil(second.entered.is_set)
        assert current_id != old_id
        for control in ("job_status", "cancel_job", "retry_cleanup"):
            assert action(adapter, control, job_id=old_id).error_code == "agent.runtime_dependency.job_unknown"
        assert second.stops == second.retries == 0
    finally:
        second.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)


@pytest.mark.parametrize("save_fails", [False, True])
def test_partial_receipt_snapshot_is_published_or_reports_separate_projection_failure(qtbot, save_fails):
    operation = RetainedOperation(code="install_command_failed")
    adapter, calls = make_adapter(operation)
    service = adapter._service
    original = service.snapshot
    refreshed = replace(original, last_probe_at="synthetic-partial-refresh")
    operation.refreshed_snapshot = refreshed
    saves = []

    def save(snapshot):
        assert operation.cleanup_complete
        saves.append((snapshot, threading.get_ident()))
        if save_fails:
            raise OSError("synthetic snapshot store unavailable")
        service.snapshot = snapshot

    service.state_store = SimpleNamespace(save=save)
    try:
        job_id = action(adapter, "repair").output_payload["job_id"]
        qtbot.waitUntil(operation.entered.is_set)
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
        status = action(adapter, "job_status", job_id=job_id).output_payload
        assert saves == [(refreshed, operation.worker_ids[0])]
        assert status["state"] == "failed"
        assert status["install_result"]["code"] == "install_command_failed"
        assert service.load_snapshot() is (original if save_fails else refreshed)
        assert status["refresh_status"] == ("failed" if save_fails else "succeeded")
        assert ("refresh_error_code" in status) is save_fails
        assert len(calls) == 1  # No second probe/mutation after a returned snapshot.
    finally:
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)


def native_session(adapter, *, allowed):
    policy = AgentPolicy(runtime_dependency_execute_enabled=False)
    router = AgentActionRouter(
        registry=build_default_action_registry(),
        adapters={"runtime_dependencies": adapter}, policy=policy,
    )
    settings = SimpleNamespace(enabled=True, policy=policy)
    runtime = SimpleNamespace(
        settings_manager=adapter.settings_manager,
        _attachments={},
        action_router=router, apply_action=router.apply, preview_action=router.preview,
        settings_access=SimpleNamespace(load=lambda: settings, load_policy=lambda: policy,
                                        competence_enabled=lambda _name: True),
    )
    return AgentToolSession(
        runtime,
        AgentChatRequest("runtime-job-turn", "runtime-job-session", "Read accepted job", invocation_context={
            "allowed_actions": allowed, "policy_gates": {"enforce_allowed_actions": True},
        }),
        AgentContextSnapshot(source="agent", competence="runtime_dependencies"),
    )


def test_native_job_catalog_has_bounded_schemas_and_keeps_controls_out_of_read_execution(qtbot):
    from jsonschema import Draft202012Validator

    operation = RetainedOperation()
    adapter, _ = make_adapter(operation)
    names = tuple(f"runtime_dependency.{suffix}" for suffix in ("job_status", "cancel_job", "retry_cleanup"))
    session = native_session(adapter, allowed=names)
    try:
        catalog = {tool["name"]: tool for tool in session.catalog}
        assert set(catalog) == set(names)
        valid_id = "00000000-0000-4000-8000-000000000001"
        invalid = ({}, {"job_id": 1}, {"job_id": ""}, {"job_id": "x" * 1000},
                   {"job_id": valid_id + " "}, {"job_id": valid_id, "component_id": "voice.local"})
        for name in names:
            tool = catalog[name]
            assert tool["execution"] == ("read" if name.endswith("job_status") else "prepare_for_confirmation")
            schema = tool["input_schema"]
            Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema)
            assert validator.is_valid({"job_id": valid_id})
            for payload in invalid:
                assert not validator.is_valid(payload)
                assert session.invoke(name, payload).payload["error_code"] == "agent.invalid_tool_arguments"
        assert operation.runs == operation.stops == operation.retries == 0
    finally:
        session.cancel()


def test_native_readonly_grant_can_observe_exact_job_without_mutation_controls(qtbot):
    operation = RetainedOperation(pending=True)
    adapter, _ = make_adapter(operation)
    session = None
    try:
        job_id = action(adapter, "repair").output_payload["job_id"]
        qtbot.waitUntil(operation.entered.is_set)
        session = native_session(adapter, allowed=("runtime_dependency.job_status",))
        assert [tool["name"] for tool in session.catalog] == ["runtime_dependency.job_status"]
        observed = session.invoke("runtime_dependency.job_status", {"job_id": job_id})
        assert observed.payload["status"] == "applied"
        assert observed.payload["output"]["state"] == "cleanup_pending"
        assert not observed.proposed_actions
        for suffix in ("cancel_job", "retry_cleanup"):
            denied = session.invoke(f"runtime_dependency.{suffix}", {"job_id": job_id})
            assert denied.payload["error_code"] == "agent.tool_not_allowed"
        assert operation.runs == 1 and operation.stops == operation.retries == 0
    finally:
        if session is not None:
            session.cancel()
        operation.release.set()
        qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)


@pytest.mark.parametrize("command", ["repair", "remove_local"])
def test_stale_cached_policy_rejects_before_installer_or_operation(command):
    from runtime.dependencies.service import RuntimeDependencyPolicyError

    service = _FakeRuntimeDependencyService()
    checks = []

    def require_current_policy(snapshot):
        checks.append(snapshot)
        raise RuntimeDependencyPolicyError("runtime_dependency_policy_stale")

    def forbidden_factory(_service):
        pytest.fail("Stale policy must fail before installer/factory/native admission")

    def forbidden_refresh():
        pytest.fail("Policy admission cannot launch a readiness probe")

    service.require_current_policy = require_current_policy
    service.refresh_status = forbidden_refresh
    adapter = RuntimeDependenciesAgentAdapter(
        settings_manager=_FakeSettingsManager(), service=service,
        installer_factory=forbidden_factory,
    )
    # Isolate native policy admission from the separately tested preview owner.
    kind = 'runtime_dependency.' + command
    result = adapter._apply_action(
        ActionRequest(kind, input_payload={'component_id': 'voice.local'}, confirmed=True),
        build_default_action_registry().get(kind))
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == 'runtime_dependency_policy_stale'
    assert checks == [service.snapshot]
    assert adapter._mutation_jobs is None
