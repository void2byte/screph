"""Host permission capture and integrity fences for verified full Code turns."""
from dataclasses import replace
import json
import sys

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.runtime_environment import RUNTIME_ENVIRONMENT_ROLE
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
from ide_interaction.codegen.agent_core.handoff_command_authority import (
    HandoffIntegrityError, fresh_handoff, grant_host_handoff_commands, validate_handoff_command_grant,
)
from ide_interaction.codegen.agent_core.workspace_context import CodegenWorkspaceContext
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolResult
from runtime.agent_hosts.codex.permission_policy import permission_policy_for_mode


def _request(tmp_path, monkeypatch, *, mode="full_access", policy="full", approved=True):
    from tests.test_automation_project_cv import _project
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component",
                        lambda self, component: [sys.executable])
    source = _project(tmp_path)
    store = ControlStore(tmp_path / "handoff.sqlite3")
    prepared = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=source,
        adapter_profile_id="screph_code", objective="Verify the completed program", control_store=store)
    request = CodegenChatRequest(system_prompt="", user_message="", workspace_root=tmp_path,
        tool_policy=policy, terminal_access_approved=approved, permission_mode=mode,
        handoff_control_store_path=store.path, project_handoff={
            "schema": "screph.agent_handoff.v2", "schema_version": "2.0.0",
            "task": prepared.intent.task.to_dict(), "transport": prepared.bundle.transport,
            "transport_path": str(prepared.bundle.transport_path)})
    return request, prepared, source


def _grant(request):
    return grant_host_handoff_commands(request,
        captured_permission=permission_policy_for_mode(request.permission_mode))


def test_full_handoff_needs_host_grant_and_payload_cannot_supply_it(tmp_path, monkeypatch):
    request, _prepared, _source = _request(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="owner-issued"):
        CodegenWorkspaceContext._validated_tool_policy(request)
    with pytest.raises(ValueError, match="owner-issued"):
        CodegenWorkspaceContext._validated_tool_policy(replace(request, handoff_command_grant={"approved": True}))
    granted = _grant(request)
    assert CodegenWorkspaceContext._validated_tool_policy(granted) == "full"
    assert "handoff_command_grant" not in CodegenWorkspaceContext._compose_workspace_message(granted)
    with pytest.raises(ValueError, match="current host approval"):
        grant_host_handoff_commands(request, captured_permission=permission_policy_for_mode("confirm"))


@pytest.mark.parametrize("field,value", [
    ("turn_id", "foreign-turn"), ("permission_mode", "confirm"),
    ("terminal_access_approved", False), ("tool_policy", "edit"),
])
def test_grant_cannot_cross_turn_or_permission_revision(tmp_path, monkeypatch, field, value):
    request, _prepared, _source = _request(tmp_path, monkeypatch)
    granted = _grant(request)
    with pytest.raises(ValueError):
        validate_handoff_command_grant(replace(granted, **{field: value}))


@pytest.mark.parametrize("target", ["canonical", "source", "manifest", "environment"])
def test_fresh_guard_rejects_mutated_protected_input_even_with_cached_handoff(tmp_path, monkeypatch, target):
    request, prepared, source = _request(tmp_path, monkeypatch)
    granted = CodegenWorkspaceContext._with_validated_project_handoff(_grant(request))
    paths = {"canonical": prepared.bundle.canonical_path, "source": source,
             "manifest": prepared.bundle.generation_manifest_path,
             "environment": prepared.bundle.resource_paths(RUNTIME_ENVIRONMENT_ROLE)[0]}
    paths[target].write_bytes(paths[target].read_bytes() + b"\n ")
    with pytest.raises(HandoffIntegrityError):
        validate_handoff_command_grant(granted)


@pytest.mark.parametrize("failure", [None, TimeoutError, RuntimeError])
def test_command_integrity_finally_wins_over_success_timeout_or_exception(tmp_path, monkeypatch, failure):
    request, prepared, _source = _request(tmp_path, monkeypatch)
    request = _grant(request)
    tools = CodegenCodexTools(request=request, context={}, workspace_root=tmp_path,
        write_policy=request.project_handoff["task"]["write_policy"], dirty_buffer_guards=[],
        journal=WorkspaceChangeJournal(tmp_path))
    def execute(_arguments):
        prepared.bundle.canonical_path.write_bytes(b"{}")
        if failure:
            raise failure("command failure")
        return WorkspaceToolResult("completed")
    monkeypatch.setattr(tools.workspace, "execute", execute)
    with pytest.raises(HandoffIntegrityError):
        tools.call_tool("screph_command", {"command": "fixture-only"})
    assert isinstance(tools.integrity_failure, HandoffIntegrityError)
    assert tools.cancelled()


@pytest.mark.parametrize("policy", ["read_only", "edit"])
def test_handoff_does_not_expand_file_only_authority(tmp_path, monkeypatch, policy):
    request, _prepared, _source = _request(tmp_path, monkeypatch, policy=policy, approved=False)
    assert _grant(request) is request
    assert CodegenWorkspaceContext._validated_tool_policy(request) == policy
    assert not request.handoff_command_grant


def test_normal_full_commands_are_unchanged_without_handoff(tmp_path):
    request = CodegenChatRequest(system_prompt="", user_message="", workspace_root=tmp_path,
        tool_policy="full", terminal_access_approved=True)
    assert CodegenWorkspaceContext._validated_tool_policy(request) == "full"
    validate_handoff_command_grant(request)


def test_environment_freezes_exact_selected_cv_and_host_roles(tmp_path, monkeypatch):
    request, prepared, _source = _request(tmp_path, monkeypatch)
    path = prepared.bundle.resource_paths(RUNTIME_ENVIRONMENT_ROLE)[0]
    payload = json.loads(path.read_bytes())
    assert payload["host_program"]["python_executable"] == str(__import__("pathlib").Path(sys.executable).resolve())
    assert payload["cv_worker"]["component"] == "cv.runtime"
    assert payload["cv_worker"]["python_executable"] == payload["host_program"]["python_executable"]
    assert payload["generation_id"] == prepared.intent.task.generation_id
    assert path in prepared.bundle.attachment_paths
    assert "--cv-python" in prepared.composer_message
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component",
                        lambda *args: ["unavailable"])
    assert json.loads(path.read_bytes()) == payload
    assert fresh_handoff(request)


def test_original_dependency_contract_edit_invalidates_grant(tmp_path, monkeypatch):
    from types import SimpleNamespace
    contract = tmp_path / "owner-environment.json"
    contract.write_bytes(b"{}")
    dependencies = tmp_path / "requirements.txt"
    dependencies.write_bytes(b"numpy\n")
    monkeypatch.setattr(
        "screen_selector.selector.persistence.project_python_environment_adapter.load_project_python_environment",
        lambda _path: SimpleNamespace(project_root=tmp_path, contract_path=contract,
            payload={"integrity": {"requirements.txt": {}}}))
    request, _prepared, _source = _request(tmp_path, monkeypatch)
    granted = _grant(request)
    # Originals stay editable by exact path; the grant freezes the revision they were delivered in.
    write_policy = request.project_handoff["task"]["write_policy"]
    assert str(dependencies) in write_policy["project_files"]
    assert "requirements.txt" not in write_policy["deny"]
    validate_handoff_command_grant(granted)
    dependencies.write_bytes(b"unrelated-package\n")
    with pytest.raises(HandoffIntegrityError):
        validate_handoff_command_grant(granted)


def test_new_output_requirements_are_not_protected_source_metadata(tmp_path, monkeypatch):
    request, _prepared, _source = _request(tmp_path, monkeypatch)
    granted = _grant(request)
    assert "requirements.txt" not in request.project_handoff["task"]["write_policy"]["deny"]
    (tmp_path / "requirements.txt").write_text("numpy\n", encoding="utf-8")
    validate_handoff_command_grant(granted)


def test_openhands_commands_require_transient_owner_lease_and_finally_guard(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tests.test_codegen_openhands_screph_native_tools import _import_native_tools_with_fake_openhands
    from ide_interaction.codegen.agent_core.handoff_command_authority import HandoffCommandIntegrityLease
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    request, prepared, _source = _request(tmp_path, monkeypatch)
    request = _grant(request)
    conversation = SimpleNamespace()
    executor = module.ScrephCommandExecutor(workspace_root=tmp_path, handoff_commands=True)
    action = module.ScrephCommandAction(command="fixture-only")
    with pytest.raises(ValueError, match="active host lease"):
        executor(action, conversation=conversation)
    lease = HandoffCommandIntegrityLease(conversation, request)
    def execute(_arguments):
        prepared.bundle.canonical_path.write_bytes(b"{}")
        raise TimeoutError("original command timeout")
    monkeypatch.setattr(executor.service, "execute", execute)
    try:
        with pytest.raises(HandoffIntegrityError):
            executor(action, conversation=conversation)
        assert isinstance(lease.failure, HandoffIntegrityError)
    finally:
        lease.close()
    with pytest.raises(ValueError, match="active host lease"):
        executor(action, conversation=conversation)
