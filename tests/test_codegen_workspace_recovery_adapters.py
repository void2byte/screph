"""Offline adapter receipts using real Codex tools and installed OpenHands SDK."""

from __future__ import annotations

from pathlib import Path
import socket

import pytest

from ide_interaction.codegen.agent_core import workspace_tools
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    attempts = []

    def deny(*args, **kwargs):
        attempts.append("connect")
        raise AssertionError("This file-transaction test must not use the network")

    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    yield
    assert not attempts


def _adapter(tmp_path, engine):
    journal = WorkspaceChangeJournal(tmp_path)
    if engine == "codex":
        from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
        from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest

        tools = CodegenCodexTools(
            request=CodegenChatRequest(system_prompt="test", user_message="test",
                workspace_root=tmp_path, tool_policy="edit"),
            context={}, workspace_root=tmp_path, write_policy=None,
            dirty_buffer_guards=(), journal=journal,
        )
        return tools.workspace, journal, lambda request: tools.call_tool("screph_file", request), tools.close

    from ide_interaction.codegen.agent_core.openhands_screph_native_tools import (
        ScrephFileAction, ScrephFileExecutor, ScrephFileObservation,
    )
    from openhands.sdk.tool import Observation

    assert issubclass(ScrephFileObservation, Observation)
    assert Observation.__module__.startswith("openhands.")
    executor = ScrephFileExecutor(workspace_root=tmp_path)

    def call(request):
        observation = executor(ScrephFileAction(**request))
        # Exercise the actual persisted SDK DTO, including CRLF and error receipts.
        restored = ScrephFileObservation.model_validate_json(observation.model_dump_json())
        assert restored.mutation_applied == observation.mutation_applied
        assert restored.old_content == observation.old_content
        assert restored.new_content == observation.new_content
        journal.record_observation(tool_name="screph_file", observation=restored)
        return restored

    return executor.service, journal, call, lambda: None


@pytest.mark.parametrize("engine", ["codex", "openhands"])
@pytest.mark.parametrize("command", ["create", "str_replace", "insert", "undo_edit"])
@pytest.mark.parametrize("stage", ["before", "after"])
def test_real_adapter_keeps_applied_mutation_on_error(tmp_path, monkeypatch, engine, command, stage):
    service, journal, call, close = _adapter(tmp_path, engine)
    path = tmp_path / "main.py"
    original = b"agent=0\r\nuser=0\r\n"
    request = {"command": command, "path": path.name}
    if command == "create":
        original = None
        request["file_text"] = "agent=1\r\nuser=0\r\n"
    elif command == "undo_edit":
        assert not service.execute({"tool": "file", "command": "create",
            "path": path.name, "file_text": original.decode("utf-8")}).is_error
    else:
        path.write_bytes(original)
        if command == "str_replace":
            request.update(old_str="agent=0", new_str="agent=1")
        else:
            request.update(insert_line=0, new_str="inserted=1\r\n")

    def fail(*args, **kwargs):
        raise PermissionError("injected adapter " + stage + " publication")

    class FailingPop(list):
        def pop(self, *args):
            super().pop(*args)
            raise OSError("injected after undo deletion")

    real_unlink = Path.unlink

    def fail_delete(target, *args, **kwargs):
        if target == path:
            return fail()
        return real_unlink(target, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            if stage == "before":
                if command == "undo_edit":
                    patch.setattr(Path, "unlink", fail_delete)
                else:
                    patch.setattr(workspace_tools.os, "link" if command == "create" else "replace", fail)
            elif command == "undo_edit":
                service._undo_stack[str(path)] = FailingPop(service._undo_stack[str(path)])
            else:
                patch.setattr(service, "_push_undo", fail)
            result = call(request)
        assert result.is_error
        assert len(journal.changes()) == (1 if stage == "after" else 0)
    finally:
        close()
    rollback = journal.rollback()
    assert rollback.success
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.parametrize("engine", ["codex", "openhands"])
def test_adapter_request_cancel_preserves_interleaved_external_edit(tmp_path, engine):
    service, journal, call, close = _adapter(tmp_path, engine)
    path = tmp_path / "main.py"
    try:
        assert not call({"command": "create", "path": path.name,
                         "file_text": "agent=1\r\nuser=0\r\n"}).is_error
        path.write_bytes(b"agent=1\r\nuser=1\r\n")
        assert not call({"command": "str_replace", "path": path.name,
                         "old_str": "agent=1", "new_str": "agent=2"}).is_error
    finally:
        close()
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.read_bytes() == b"agent=2\r\nuser=1\r\n"
