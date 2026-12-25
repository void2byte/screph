from pathlib import Path

from ide_interaction.codegen.agent_core.contracts import (
    CodegenChatHistoryMessage,
    CodegenChatRequest,
)
from ide_interaction.codegen.agent_core.openhands_backend import OpenHandsCodegenChatBackend


def test_format_attachment_path_for_message_keeps_relative_paths_posix():
    formatted = OpenHandsCodegenChatBackend._format_attachment_path_for_message(
        Path(".screph_openhands") / "attachments" / "01_note.txt"
    )

    assert formatted == ".screph_openhands/attachments/01_note.txt"


def test_format_attachment_path_for_message_relativizes_workspace_paths(tmp_path):
    workspace_root = tmp_path / "workspace"
    attachment_path = workspace_root / "docs" / "note.txt"

    formatted = OpenHandsCodegenChatBackend._format_attachment_path_for_message(
        attachment_path,
        workspace_root=workspace_root,
    )

    assert formatted == "docs/note.txt"


def test_format_attachment_path_for_message_keeps_external_absolute_paths(tmp_path):
    workspace_root = tmp_path / "workspace"
    external_path = tmp_path / "external" / "note.txt"

    formatted = OpenHandsCodegenChatBackend._format_attachment_path_for_message(
        external_path,
        workspace_root=workspace_root,
    )

    assert formatted == str(external_path)


def test_compose_workspace_message_limits_history_budget():
    history = tuple(
        CodegenChatHistoryMessage(role="user", content=f"message {idx}")
        for idx in range(20)
    )
    request = CodegenChatRequest(
        system_prompt="system",
        user_message="final task",
        history_messages=history,
    )

    message = OpenHandsCodegenChatBackend._compose_workspace_message(request)

    assert "older history messages dropped: 8" in message
    assert "message 0" not in message
    assert "message 8" in message
    assert "final task" in message
    assert "System instructions:" not in message


def test_format_history_for_message_truncates_large_items():
    history = (
        CodegenChatHistoryMessage(role="assistant", content="x" * 5000),
    )

    lines = OpenHandsCodegenChatBackend._format_history_for_message(history)

    assert len(lines) == 1
    assert "... [truncated]" in lines[0]
    assert len(lines[0]) < 4100
