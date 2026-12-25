"""Selected real Workbench/CAS/control clients behind Agent and HTTP fixtures."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.action_registry import AgentActionRegistry
from ai_agent.adapters.run_inspection import RunInspectionAgentAdapter
from ai_agent.adapters.run_inspection_schemas import PREFIX, run_inspection_specs
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionStatus
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.history import AgentHistoryStore
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from runtime.control import (AckStatus, CapabilityEffect, ControlAck, ControlCapabilityDescriptor,
                             RuntimeTargetDescriptor, validate_command_route)
from runtime.control.client import InProcessRuntimeControlClient
from runtime.workbench import (OwnedRuntimeTargetHandle, RuntimeCapabilityRef, RuntimeCatalogContext,
    RuntimeRiskClass, RuntimeTargetCatalog, RunInspectionController)
from runtime.workbench.command_operations import RuntimeCommandOutcome
from runtime.workbench.owner_port import RunInspectionPort
from runtime.workbench.plugin_ports import RuntimeWorkspacePort
from tests.test_ai_agent_capture_core_mutations import _FakeSettingsManager
from tests.test_agent_capture_export_operations import _rpc
from tests.test_runtime_workbench_foundation import _Backend, _Provider


EMPTY = {"type": "object", "additionalProperties": False}
RUN = {"type": "object", "additionalProperties": False, "required": ["amount"],
       "properties": {"amount": {"type": "integer", "minimum": 1, "maximum": 3}}}


class Backend(_Backend):
    def __init__(self):
        super().__init__()
        self.jobs = {}
        self.calls = []
        self.global_stops = 0
        self.cancelled = []
        self.bad_outcome = False

    def describe_target(self):
        return RuntimeTargetDescriptor(target_kind="fixture", target_instance_id="target-instance-1",
            owner_id="fixture", display_name="Fixture Runtime", state_schema_version="1",
            capabilities=tuple(ControlCapabilityDescriptor(capability_id="fixture." + name, version="1",
                effect=CapabilityEffect.READ_ONLY if name == "read" else CapabilityEffect.SIDE_EFFECTING,
                command_payload_schema=RUN if name == "run" else EMPTY)
                for name in ("read", "run", "stop")))

    def submit(self, session, command):
        validate_command_route(self.describe_target(), command, actual_state_revision=self.revision)
        self.calls.append(command)
        if command.capability_id == "fixture.run":
            self.jobs[command.command_id] = {"command": command, "state": "running", "result": {}}
            self.state = "running"
            self.revision += 1
        elif command.capability_id == "fixture.stop":
            self.global_stops += 1
        return ControlAck(command.command_id, command.correlation_id,
            AckStatus.ACCEPTED if command.capability_id == "fixture.run" else AckStatus.APPLIED,
            self.revision, owner_result_ref="fixture://commands/" + command.command_id)

    def finish(self, identity, state="completed"):
        self.jobs[identity].update(state=state, result={"observed": True} if state == "completed" else {})
        self.revision += 1
        self.state = "idle"


class Operations:
    supports_cancel = True
    def __init__(self, backend):
        self.backend = backend

    def command_status(self, session, command_id, correlation_id):
        job = self.backend.jobs[command_id]
        assert job["command"].correlation_id == correlation_id
        current = self.backend._session()
        if self.backend.bad_outcome:
            current = replace(current, target_instance_id="foreign")
        return RuntimeCommandOutcome(current, command_id, correlation_id, job["state"],
            job["state"] in {"completed", "failed", "cancelled"}, result=job["result"],
            error_code="fixture.failed" if job["state"] == "failed" else "",
            owner_result_ref="fixture://commands/" + command_id)

    def cancel_command(self, session, command_id, correlation_id, *, expected_revision):
        assert self.backend.revision == expected_revision
        if self.backend.jobs[command_id]["state"] == "running":
            self.backend.cancelled.append(command_id)
            self.backend.finish(command_id, "cancelled")
        return self.command_status(session, command_id, correlation_id)


class Provider(_Provider):
    def __init__(self, *, observed=True):
        super().__init__()
        self.observed = observed
    def descriptors(self, context):
        descriptor = super().descriptors(context)[0]
        return (replace(descriptor, actions=tuple(RuntimeCapabilityRef(name, "fixture." + name, "1")
                                                  for name in ("read", "run", "stop"))),)
    def open_target(self, request, context):
        self.last_backend = Backend()
        client = InProcessRuntimeControlClient(self.last_backend, close_backend=True)
        return OwnedRuntimeTargetHandle(descriptor=self.descriptors(context)[0], control_client=client,
            command_operations=Operations(self.last_backend) if self.observed else None,
            close_callback=client.close)


def setup_runtime(tmp_path, *, observed=True, enabled=True):
    provider = Provider(observed=observed)
    owner = RunInspectionController(RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(program_mode="general"))
    owner.open_selected(configuration={"subject_id": "fixture"})
    registry = AgentActionRegistry()
    for spec in run_inspection_specs():
        registry.register(spec)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({
        "ai_agent.policy.automation_execution_enabled": enabled}), action_registry=registry,
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl", mirror_project_history=False,
                                       auto_save_turn_docs=False))
    runtime.attach("runtime_workbench", owner)
    adapter = runtime.action_router.adapters["runtime_workbench"]
    port = adapter.port
    context = AgentContextSnapshot("runtime_workbench", competence="automation", session_id="chat",
                                    metadata=adapter.context_metadata())
    return owner, provider, port, adapter, runtime, context


def arguments(port, name="run", payload=None):
    snapshot = port.snapshot()
    return {"owner_id": snapshot["owner_id"], "session_id": snapshot["session"]["session_id"],
        "target_instance_id": snapshot["session"]["target_instance_id"], "expected_revision": snapshot["revision"],
        "action_id": name, "payload": {"amount": 1} if payload is None else payload}


def apply_run(runtime, context, port):
    request = ActionRequest(PREFIX + "execute_action", arguments(port), context=context, confirmed=True)
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


@pytest.mark.parametrize("terminal", ["completed", "failed", "cancelled"])
def test_http_real_owner_ack_is_not_terminal_and_exact_optional_result_is_observed(qtbot, tmp_path, terminal):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    external = ExternalAgentSession(runtime, status_provider=lambda: {})
    request = AgentChatRequest("first", context.session_id, "Run fixture", invocation_context={"competence": "automation"})
    external.begin_turn(request, context)
    results = []
    external.result.connect(results.append)
    server = AuthenticatedLoopbackMcpServer(server_name="runtime-fixture", catalog=external_catalog, call_tool=external.call)
    try:
        with server:
            connection = tmp_path / "private" / "connection.json"
            write_connection(connection, server.config)
            client = ScrephClient(connection)
            response = _rpc(qtbot, client, "screph_call", {"name": PREFIX + "execute_action", "arguments": arguments(port)})
            assert response["status"] == "preview" and not provider.last_backend.calls
            qtbot.waitUntil(lambda: bool(results))
            proposal = results[-1].proposed_actions[0]
            applied = runtime.apply_action(ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
                request_id=proposal["action_id"], confirmed=True, preview_token=proposal["preview_token"]))
            assert applied.status is ActionStatus.APPLIED, applied
            receipt = applied.output_payload
            assert receipt["status"] == "accepted" and receipt["state"] == "unobserved"
            assert receipt["terminal"] is False and receipt["execution_verified"] is False
            assert owner.state.last_ack.command_id == receipt["command_id"]
            external.begin_turn(replace(request, request_id="result"), context)
            identity = {key: receipt[key] for key in ("command_id", "correlation_id")}
            if terminal == "cancelled":
                preview = _rpc(qtbot, client, "screph_call", {"name": PREFIX + "cancel_command",
                    "arguments": {**identity, "expected_revision": port.snapshot()["revision"]}})
                assert preview["status"] == "preview"
                qtbot.waitUntil(lambda: len(results) == 2)
                proposal = results[-1].proposed_actions[0]
                cancelled = runtime.apply_action(ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
                    request_id=proposal["action_id"], confirmed=True, preview_token=proposal["preview_token"]))
                assert cancelled.output_payload["state"] == "cancelled"
                external.begin_turn(replace(request, request_id="cancelled-result"), context)
            else:
                provider.last_backend.finish(receipt["command_id"], terminal)
            observed = _rpc(qtbot, client, "screph_call", {"name": PREFIX + "command_status", "arguments": identity})
            assert observed["status"] == "applied", observed
            assert observed["output"]["state"] == terminal
            assert observed["output"]["terminal"] and observed["output"]["cleanup_complete"]
            assert observed["output"]["execution_verified"] is (terminal == "completed")
            assert bool(observed["output"]["result"]) is (terminal == "completed")
            assert provider.last_backend.global_stops == 0
    finally:
        external.cancel()
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())
        owner.close()


def test_missing_owner_gates_schema_effect_boundary_and_one_use_preview(qapp, tmp_path):
    baseline = RunInspectionAgentAdapter()
    assert len(run_inspection_specs()) == 6
    assert not any(baseline.action_is_available(spec) for spec in run_inspection_specs())
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path, enabled=False)
    try:
        request = ActionRequest(PREFIX + "execute_action", arguments(port), context=context, confirmed=True)
        assert runtime.preview_action(request).status is ActionStatus.BLOCKED
        runtime.settings_manager.set_setting("ai_agent.policy.automation_execution_enabled", True)
        request = replace(request, input_payload=arguments(port))
        preview = runtime.preview_action(request)
        assert preview.status is ActionStatus.PREVIEW
        assert runtime.apply_action(request).status is ActionStatus.BLOCKED
        changed = replace(request, input_payload={**request.input_payload, "payload": {"amount": 2}}, preview_token=preview.preview_token)
        assert runtime.apply_action(changed).status is ActionStatus.BLOCKED
        assert runtime.apply_action(replace(request, preview_token=preview.preview_token)).status is ActionStatus.BLOCKED
        assert not provider.last_backend.calls
        readonly = runtime.action_router.registry.get(PREFIX + "read_action")
        with pytest.raises(ValidationError):
            Draft202012Validator(readonly.input_schema).validate(arguments(port))
        with pytest.raises(ValidationError):
            Draft202012Validator(runtime.action_router.registry.get(PREFIX + "execute_action").input_schema).validate(
                arguments(port, payload={"amount": 1, "confirmed": True}))
    finally:
        owner.close()


@pytest.mark.parametrize("change", ["revision", "session_reused", "foreign_context", "catalog", "revoke"])
def test_preview_and_old_turn_cannot_target_changed_or_foreign_scope(qapp, tmp_path, change):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        request = ActionRequest(PREFIX + "execute_action", arguments(port), context=context, confirmed=True)
        preview = runtime.preview_action(request)
        revision = adapter.capture_turn_revision()
        if change == "revision":
            provider.last_backend.revision += 1
        elif change == "session_reused":
            previous = owner.state.session
            owner.close_active()
            owner.open_selected(configuration={"subject_id": "fixture"})
            assert owner.state.session.session_id == previous.session_id
        elif change == "foreign_context":
            request = replace(request, context=replace(context, metadata={**context.metadata, "runtime_workbench_owner_id": "foreign"}))
        elif change == "catalog":
            previous = provider.last_backend.describe_target()
            provider.last_backend.describe_target = lambda: replace(previous, capabilities=tuple(
                replace(cap, command_payload_schema=EMPTY) if cap.capability_id == "fixture.run" else cap
                for cap in previous.capabilities))
        else:
            adapter.revoke()
        result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
        assert result.status is ActionStatus.BLOCKED
        assert not provider.last_backend.calls
        if change in {"session_reused", "catalog", "revoke"}:
            with pytest.raises(ValueError, match="scope_changed"):
                adapter.require_turn_revision(revision)
    finally:
        owner.close()


def test_stop_and_status_cannot_address_foreign_or_later_commands(qapp, tmp_path):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        first = apply_run(runtime, context, port)
        provider.last_backend.finish(first["command_id"])
        second = apply_run(runtime, context, port)
        assert adapter.cancel_owned_command(first["command_id"], first["correlation_id"])["state"] == "completed"
        with pytest.raises(ValueError, match="not_owned"):
            adapter.cancel_owned_command(second["command_id"], "foreign-correlation")
        assert not provider.last_backend.cancelled
        cancelled = adapter.cancel_owned_command(second["command_id"], second["correlation_id"])
        assert cancelled["state"] == "cancelled" and provider.last_backend.cancelled == [second["command_id"]]
        assert provider.last_backend.global_stops == 0
        provider.last_backend.bad_outcome = True
        blocked = runtime.apply_action(ActionRequest(PREFIX + "command_status",
            {key: second[key] for key in ("command_id", "correlation_id")}, context=context))
        assert blocked.status is ActionStatus.BLOCKED and not blocked.output_payload
    finally:
        owner.close()


@pytest.mark.parametrize("change", ["schema", "safety"])
def test_host_stop_retains_exact_issued_command_after_catalog_change(qapp, tmp_path, change):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        issued = apply_run(runtime, context, port)
        revision = adapter.capture_turn_revision()
        backend = provider.last_backend
        previous = backend.describe_target()
        update = ({"command_payload_schema": EMPTY} if change == "schema"
                  else {"safety_metadata": {"requires_review": True}})
        backend.describe_target = lambda: replace(previous, capabilities=tuple(
            replace(cap, **update) if cap.capability_id == "fixture.run" else cap
            for cap in previous.capabilities))
        with pytest.raises(ValueError, match="scope_changed"):
            adapter.require_turn_revision(revision)
        blocked = runtime.preview_action(ActionRequest(PREFIX + "execute_action",
            arguments(port), context=context, confirmed=True))
        assert blocked.status is ActionStatus.BLOCKED
        assert len(backend.calls) == 1
        cancelled = adapter.cancel_owned_command(issued["command_id"], issued["correlation_id"])
        assert cancelled["state"] == "cancelled" and cancelled["cleanup_complete"] is True
        assert backend.cancelled == [issued["command_id"]]
        assert backend.global_stops == 0
    finally:
        owner.close()


def test_unobserved_ack_and_plugin_lease_cannot_become_completion_or_stop(qapp, tmp_path):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path, observed=False)
    active = {"value": True}
    def require_active():
        if not active["value"]:
            raise RuntimeError("lease_revoked")
    plugin = RuntimeWorkspacePort(owner, require_active=require_active)
    try:
        receipt = apply_run(runtime, context, port)
        assert port.command_status(receipt["command_id"], receipt["correlation_id"])["terminal"] is False
        assert receipt["observation_supported"] is False and receipt["cancel_supported"] is False
        assert adapter.cancel_owned_command(receipt["command_id"], receipt["correlation_id"]) is False
        active["value"] = False
        with pytest.raises(RuntimeError, match="lease_revoked"):
            plugin.snapshot()
        assert port.snapshot()["session"] is not None
        assert not provider.last_backend.global_stops and not provider.last_backend.closed
        assert runtime.apply_action(ActionRequest(PREFIX + "inspect", context=context)).status is ActionStatus.APPLIED
    finally:
        owner.close()


def test_optional_outcome_rejects_terminal_without_cleanup_and_unbounded_schemas(qapp, tmp_path):
    from ai_agent.adapters.run_inspection_schemas import finite_payload_schema
    from runtime.control import RuntimeSessionRef
    session = RuntimeSessionRef("target", "session", 0, "0.1")
    with pytest.raises(ValueError, match="terminal_requires_cleanup"):
        RuntimeCommandOutcome(session, "command", "correlation", "completed", False)
    for schema in ({}, {"type": "object"}, {"type": "object", "additionalProperties": False,
                 "properties": {"run": {"$ref": "https://untrusted.example/schema"}}}):
        with pytest.raises(ValueError):
            finite_payload_schema(schema)
    assert finite_payload_schema(EMPTY) == EMPTY


def test_attach_none_revokes_old_tools_without_stopping_unrelated_owner(qapp, tmp_path):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        receipt = apply_run(runtime, context, port)
        runtime.attach("runtime_workbench", None)
        assert runtime.action_router.adapters["runtime_workbench"] is not adapter
        assert not adapter.action_is_available(runtime.action_router.registry.get(PREFIX + "inspect"))
        with pytest.raises(RuntimeError, match="scope_revoked"):
            port.command_status(receipt["command_id"], receipt["correlation_id"])
        assert not provider.last_backend.closed and not provider.last_backend.cancelled
        assert not provider.last_backend.global_stops
    finally:
        owner.close()


def test_malformed_ack_retains_issued_identity_and_cannot_grant_foreign_cancel(qapp, tmp_path):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    backend = provider.last_backend
    submit = backend.submit
    backend.submit = lambda session, command: replace(submit(session, command), command_id="foreign", correlation_id="foreign")
    try:
        request = ActionRequest(PREFIX + "execute_action", arguments(port), context=context, confirmed=True)
        preview = runtime.preview_action(request)
        result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
        assert result.status is ActionStatus.FAILED
        assert result.error_code == "runtime.workbench.ack_identity_mismatch"
        assert result.output_payload["command_id"] == backend.calls[0].command_id
        assert result.output_payload["ack_valid"] is False and result.output_payload["terminal"] is False
        with pytest.raises(ValueError, match="not_owned"):
            adapter.cancel_owned_command("foreign", "foreign")
        assert runtime.apply_action(replace(request, preview_token=preview.preview_token)).status is ActionStatus.BLOCKED
        assert len(backend.calls) == 1 and not backend.cancelled
        owned = result.output_payload
        assert adapter.cancel_owned_command(owned["command_id"], owned["correlation_id"])["state"] == "cancelled"
        observed = runtime.apply_action(ActionRequest(PREFIX + "command_status",
            {key: owned[key] for key in ("command_id", "correlation_id")}, context=context))
        assert observed.status is ActionStatus.APPLIED and observed.output_payload["state"] == "cancelled"
        assert observed.output_payload["ack_valid"] is False  # The original invalid ACK remains diagnostic evidence.
        assert not backend.global_stops
    finally:
        owner.close()


def test_readonly_action_is_finite_immediate_and_never_changes_runtime_state(qapp, tmp_path):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        result = runtime.apply_action(ActionRequest(PREFIX + "read_action", arguments(port, "read", {}), context=context))
        assert result.status is ActionStatus.APPLIED and not result.preview_token
        assert provider.last_backend.calls[-1].capability_id == "fixture.read"
        assert provider.last_backend.revision == 0 and provider.last_backend.state == "idle"
        assert result.output_payload["terminal"] is False and result.output_payload["status"] == "applied"
        assert not provider.last_backend.cancelled and not provider.last_backend.global_stops
    finally:
        owner.close()


@pytest.mark.parametrize("operation", ["submit", "cancel"])
@pytest.mark.parametrize("foreign_field", ["target_instance_id", "session_id"])
def test_wrong_fresh_session_at_same_revision_is_rejected_before_effect(qapp, tmp_path, monkeypatch, operation, foreign_field):
    owner, provider, port, adapter, runtime, context = setup_runtime(tmp_path)
    try:
        if operation == "cancel":
            apply_run(runtime, context, port)
        expected = owner.state.session
        client = owner._attachment.handle.control_client
        get_state = client.get_state
        def wrong_session(session):
            snapshot = get_state(session)
            return replace(snapshot, session=replace(snapshot.session, **{foreign_field: "foreign"}))
        monkeypatch.setattr(client, "get_state", wrong_session)
        before = len(provider.last_backend.calls)
        with pytest.raises(RuntimeError, match="runtime_session_changed"):
            if operation == "submit":
                owner.submit_scoped_action("run", {"amount": 1}, expected_session=expected,
                    expected_revision=expected.state_revision, expected_generation=owner.attachment_generation)
            else:
                owner.command_operation(provider.last_backend.calls[0], cancel=True,
                    expected_revision=expected.state_revision, expected_generation=owner.attachment_generation)
        assert len(provider.last_backend.calls) == before
        assert not provider.last_backend.cancelled and not provider.last_backend.global_stops
    finally:
        owner.close()
