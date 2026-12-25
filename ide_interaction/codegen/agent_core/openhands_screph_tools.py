from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from openhands.sdk.tool import (
    Action,
    Observation,
    ToolAnnotations,
    ToolDefinition,
    ToolExecutor,
    register_tool,
)


if TYPE_CHECKING:
    from openhands.sdk.conversation.state import ConversationState


ScrephContextCommand = Literal[
    "get_editor_snapshot",
    "get_open_documents",
    "get_selection",
    "get_unsaved_buffer",
    "get_runtime_debug",
    "get_diagnostics_bundle",
    "get_project_handoff",
    "get_action_requests",
    "list_attachments",
]


class ScrephContextAction(Action):
    command: ScrephContextCommand = Field(
        description=(
            "Structured Screph context command. "
            "Use it to inspect active editor state, open Monaco documents, current selection, unsaved buffer, "
            "runtime diagnostics, diagnostics bundle metadata, or staged chat attachments."
        )
    )


class ScrephContextObservation(Observation):
    command: ScrephContextCommand = Field(
        description="The Screph context command that was executed."
    )
    payload: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured Screph context payload returned by the tool.",
    )


class ScrephContextExecutor(ToolExecutor[ScrephContextAction, ScrephContextObservation]):
    def __init__(
        self,
        *,
        workspace_root: str | Path,
        context: dict[str, Any] | None,
    ) -> None:
        self.workspace_root = Path(workspace_root)
        self.context = dict(context or {})

    def __call__(
        self,
        action: ScrephContextAction,
        conversation=None,  # noqa: ARG002
    ) -> ScrephContextObservation:
        payload = self._payload_for_command(action.command)
        return ScrephContextObservation.from_text(
            text=json.dumps(payload, ensure_ascii=False, indent=2),
            command=action.command,
            payload=payload,
        )

    def _payload_for_command(self, command: ScrephContextCommand) -> dict[str, Any]:
        editor_payload = {
            "workspace_root": str(self.context.get("workspace_root") or ""),
            "current_folder": str(self.context.get("current_folder") or ""),
            "active_document": dict(self.context.get("active_document") or {}),
            "open_documents": self._open_documents(),
            "current_file": dict(self.context.get("current_file") or {}),
            "selection_summary": self._selection_summary(),
            "unsaved_buffer_summary": self._unsaved_buffer_summary(),
        }
        if command == "get_editor_snapshot":
            return editor_payload
        if command == "get_open_documents":
            return {
                "count": len(self._open_documents()),
                "documents": self._open_documents(),
            }
        if command == "get_selection":
            return dict(self.context.get("selection") or {})
        if command == "get_unsaved_buffer":
            return dict(self.context.get("unsaved_buffer") or {})
        if command == "get_runtime_debug":
            return dict(self.context.get("runtime_debug") or {})
        if command == "get_diagnostics_bundle":
            return dict(self.context.get("diagnostics_bundle") or {})
        if command == "get_project_handoff":
            return dict(self.context.get("project_handoff") or {})
        if command == "get_action_requests":
            return {
                "requests": [
                    dict(item)
                    for item in list(self.context.get("action_requests") or [])
                    if isinstance(item, dict)
                ]
            }
        if command == "list_attachments":
            return {
                "count": len(list(self.context.get("attachments") or [])),
                "attachments": [dict(item) for item in list(self.context.get("attachments") or [])],
            }
        return {
            "error": f"Unsupported command: {command}",
        }

    def _selection_summary(self) -> dict[str, Any]:
        selection = dict(self.context.get("selection") or {})
        selected_text = str(selection.get("selected_text") or "")
        return {
            "start": selection.get("start"),
            "end": selection.get("end"),
            "selected_chars": len(selected_text),
            "has_selection": bool(selected_text.strip()),
        }

    def _open_documents(self) -> list[dict[str, Any]]:
        return [
            dict(item)
            for item in list(self.context.get("open_documents") or [])
            if isinstance(item, dict)
        ]

    def _unsaved_buffer_summary(self) -> dict[str, Any]:
        unsaved_buffer = dict(self.context.get("unsaved_buffer") or {})
        current_text = str(unsaved_buffer.get("current_text") or "")
        saved_text = str(unsaved_buffer.get("saved_text") or "")
        return {
            "document_id": unsaved_buffer.get("document_id"),
            "file_path": unsaved_buffer.get("file_path"),
            "dirty": bool(unsaved_buffer.get("dirty")),
            "current_chars": len(current_text),
            "saved_chars": len(saved_text),
        }


SCREPH_CONTEXT_TOOL_DESCRIPTION = """Structured Screph editor/runtime context tool.

Use this tool whenever the task depends on Screph-specific state that may differ
from saved files on disk.

It provides:
- active editor metadata and current file path
- all open Monaco documents, active tab and dirty state
- current selection details
- unsaved editor buffer snapshot
- runtime execution debug context
- diagnostics bundle metadata and workspace-accessible bundle paths
- project handoff with canonical/planning documents and target file contract
- pending and resolved agent-to-user/Agent/Screph action requests
- staged chat attachment metadata and workspace paths

Important:
- Prefer this tool over assumptions when the active editor may contain unsaved changes
- If this tool returns a workspace path, inspect it further with screph_workspace or screph_file
- Attachments and diagnostics may be staged under `.screph_openhands/...`
"""


class ScrephContextTool(ToolDefinition[ScrephContextAction, ScrephContextObservation]):
    name = "screph_context"

    @classmethod
    def create(
        cls,
        conv_state: "ConversationState",
        *,
        context: dict[str, Any] | None = None,
    ) -> Sequence["ScrephContextTool"]:
        workspace_root = (
            str((context or {}).get("workspace_root") or "").strip()
            or str(conv_state.workspace.working_dir)
        )
        executor = ScrephContextExecutor(
            workspace_root=workspace_root,
            context=context,
        )
        return [
            cls(
                description=SCREPH_CONTEXT_TOOL_DESCRIPTION,
                action_type=ScrephContextAction,
                observation_type=ScrephContextObservation,
                annotations=ToolAnnotations(
                    title="screph_context",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=executor,
            )
        ]


register_tool(ScrephContextTool.name, ScrephContextTool)
