"""Offline contracts for Codegen's native-Codex MCP tool lease."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from jsonschema import ValidationError

from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from runtime.agent_hosts.codex.policy import thread_policy
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer


def _tools(tmp_path, *, policy="edit", dirty_guards=(), write_policy=None):
    request = CodegenChatRequest(
        system_prompt="system",
        user_message="make a guarded edit",
        workspace_root=tmp_path,
        tool_policy=policy,
        terminal_access_approved=policy == "full",
    )
    return CodegenCodexTools(
        request=request,
        context={"selection": {"text": "selected"}},
        workspace_root=tmp_path,
        write_policy=write_policy,
        dirty_buffer_guards=list(dirty_guards),
        journal=WorkspaceChangeJournal(tmp_path, request_id="codex-tools-test"),
    )


def _mcp_call(config, name, arguments):
    async def exercise():
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        async with httpx.AsyncClient(headers=config["http_headers"], trust_env=False) as http:
            async with streamable_http_client(config["url"], http_client=http) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await session.call_tool(name, arguments)

    return asyncio.run(exercise())


def test_actual_mcp_file_mutation_is_journaled_with_native_catalog(tmp_path):
    tools = _tools(tmp_path)
    with AuthenticatedLoopbackMcpServer(
        server_name="codegen_tools_test",
        catalog=tools.catalog,
        call_tool=tools.call_tool,
        close_callback=tools.close,
    ) as server:
        assert server.config["enabled_tools"] == [
            "screph_file",
            "screph_workspace",
            "screph_search",
            "screph_context",
            "task_tracker",
        ]
        result = _mcp_call(
            server.config,
            "screph_file",
            {
                "command": "create",
                "path": "src/generated.py",
                "file_text": "answer = 42\n",
            },
        )

    assert result.is_error is False
    assert (tmp_path / "src" / "generated.py").read_text(encoding="utf-8") == "answer = 42\n"
    assert tools.calls == 1
    assert tools.journal.applied_payload() == [
        {
            "request_id": "codex-tools-test",
            "path": str((tmp_path / "src" / "generated.py").resolve()),
            "before_exists": False,
            "before_text": "",
            "after_exists": True,
            "after_text": "answer = 42\n",
            "change_kind": "created",
            "change_status": "applied",
            "operations": ["create"],
            "recovery_error": "",
            "recovery_reason": "",
        }
    ]


def test_read_only_catalog_rejects_mutation_and_payload_tool_injection(tmp_path):
    (tmp_path / "main.py").write_text("before\n", encoding="utf-8")
    tools = _tools(tmp_path, policy="read_only")
    file_spec = next(spec for spec in tools.catalog() if spec.name == "screph_file")

    assert file_spec.input_schema["properties"]["command"]["enum"] == ["view"]
    assert "screph_command" not in {spec.name for spec in tools.catalog()}
    with pytest.raises(ValidationError):
        tools.call_tool(
            "screph_file",
            {"command": "create", "path": "blocked.py", "file_text": "blocked\n"},
        )
    with pytest.raises(ValidationError):
        tools.call_tool(
            "screph_file",
            {"command": "view", "path": "main.py", "tool": "command"},
        )

    assert not (tmp_path / "blocked.py").exists()
    assert (tmp_path / "main.py").read_text(encoding="utf-8") == "before\n"


def test_dirty_editor_guard_and_write_policy_are_reported_without_mutation(tmp_path):
    target = tmp_path / "main.py"
    target.write_text("before\n", encoding="utf-8")
    tools = _tools(
        tmp_path,
        dirty_guards=({"workspace_path": "main.py", "document_id": "dirty-doc"},),
        write_policy={"roots": ["workspace://"], "allow": ["main.py", "src/**"], "deny": []},
    )

    dirty = tools.call_tool(
        "screph_file",
        {"command": "str_replace", "path": "main.py", "old_str": "before", "new_str": "after"},
    )
    denied = tools.call_tool(
        "screph_file",
        {"command": "create", "path": "docs/blocked.py", "file_text": "blocked\n"},
    )

    assert dirty.is_error is True
    assert denied.is_error is True
    assert target.read_text(encoding="utf-8") == "before\n"
    assert not (tmp_path / "docs" / "blocked.py").exists()
    assert [entry["error_code"] for entry in tools.timeline] == [
        "dirty_buffer_conflict",
        "write_policy_violation",
    ]
    assert tools.policy_violations == [
        {
            "error_code": "write_policy_violation",
            "tool_name": "screph_file",
            "summary": "screph_file: docs/blocked.py",
        }
    ]


def test_codegen_role_keeps_shared_native_host_restricted():
    policy = thread_policy("codegen")
    assert policy["model_reasoning_effort"] == "low"

    assert policy["features.code_mode_host"] is True
    assert policy["features.shell_tool"] is False
    assert policy["features.unified_exec"] is False
    assert policy["features.apply_patch_freeform"] is False
