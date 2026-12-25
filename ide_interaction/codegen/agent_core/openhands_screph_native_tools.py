"""OpenHands adapters for Screph's SDK-independent workspace tools."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator
from .workspace_tools import WorkspaceToolResult, WorkspaceToolService
from openhands.sdk.tool import (
    Action,
    DeclaredResources,
    Observation,
    ToolAnnotations,
    ToolDefinition,
    ToolExecutor,
    register_tool,
)

if TYPE_CHECKING:
    from openhands.sdk.conversation.state import ConversationState


def _request(action: Action, tool: str) -> dict[str, Any]:
    payload = (
        action.model_dump() if hasattr(action, "model_dump") else dict(action.__dict__)
    )
    # The executor owns this discriminator.  An SDK DTO that preserves an
    # unknown ``tool`` field must not redirect a file action into a command.
    return {**payload, "tool": tool}


def _text_observation(observation_type, result: WorkspaceToolResult):
    return observation_type.from_text(
        text=result.text,
        is_error=result.is_error,
        error_code=result.error_code,
        **result.data,
    )


class ScrephFileAction(Action):
    command: Literal["view", "create", "str_replace", "insert", "undo_edit"] = Field(
        description="File operation: view, create, str_replace, insert, or undo_edit."
    )
    path: str = Field(
        description="Workspace-relative path or an absolute path inside the workspace."
    )
    file_text: str | None = Field(
        default=None, description="Full content required by create."
    )
    old_str: str | None = Field(
        default=None, description="Exact block required by str_replace."
    )
    new_str: str | None = Field(
        default=None, description="Replacement or inserted text."
    )
    insert_line: int | None = Field(
        default=None, ge=0, description="Insert after this 1-based line."
    )
    view_range: list[int] | None = Field(
        default=None, description="Optional [start, end] line range; -1 means end."
    )


class ScrephFileObservation(Observation):
    command: Literal["view", "create", "str_replace", "insert", "undo_edit"]
    path: str | None = None
    prev_exist: bool = True
    old_content: str | None = None
    new_content: str | None = None
    mutation_applied: bool = False
    truncated: bool = False
    error_code: str = ""


class ScrephFileExecutor(ToolExecutor[ScrephFileAction, ScrephFileObservation]):
    def __init__(
        self,
        *,
        workspace_root: Path,
        write_policy: WritePolicyEvaluator | None = None,
        dirty_buffer_guards: Sequence[dict[str, Any]] | None = None,
        owner_reserved_roots: Sequence[str] = (),
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.service = WorkspaceToolService(
            workspace_root=self.workspace_root,
            write_policy=write_policy,
            dirty_buffer_guards=dirty_buffer_guards,
            owner_reserved_roots=owner_reserved_roots,
        )

    def __call__(
        self, action: ScrephFileAction, conversation=None
    ) -> ScrephFileObservation:  # noqa: ARG002
        result = self.service.execute(_request(action, "file"))
        if result.image_data_url:
            from openhands.sdk.llm import ImageContent, TextContent

            return ScrephFileObservation(
                content=[
                    TextContent(text=result.text),
                    ImageContent(image_urls=[result.image_data_url]),
                ],
                is_error=result.is_error,
                error_code=result.error_code,
                **result.data,
            )
        return _text_observation(ScrephFileObservation, result)


SCREPH_FILE_TOOL_DESCRIPTION = """Screph-native workspace file editor.

Use this tool to view workspace text and images, list directories, create a new
file, replace an exact text block, insert text after a line, or undo its last
Screph edit. Relative paths remain inside the workspace. An absolute external
file is accessible only through the host's exact project_files or read_files grant.
read_files permits viewing a guide or immutable input and never permits editing it.
"""


class ScrephFileTool(ToolDefinition[ScrephFileAction, ScrephFileObservation]):
    name = "screph_file"

    def declared_resources(self, action: Action) -> DeclaredResources:
        if not isinstance(action, ScrephFileAction):
            raise TypeError(f"Expected ScrephFileAction, got {type(action).__name__}")
        return DeclaredResources(keys=(f"file:{action.path}",), declared=True)

    @classmethod
    def create(
        cls,
        conv_state: "ConversationState",
        *,
        write_policy: dict[str, Any] | None = None,
        dirty_buffer_guards: Sequence[dict[str, Any]] | None = None,
        owner_reserved_roots: Sequence[str] = (),
    ) -> Sequence["ScrephFileTool"]:
        workspace_root = Path(conv_state.workspace.working_dir)
        evaluator = (
            WritePolicyEvaluator.from_payload(
                workspace_root=workspace_root, write_policy=write_policy
            )
            if write_policy is not None
            else None
        )
        description = SCREPH_FILE_TOOL_DESCRIPTION
        if evaluator is not None:
            description += "\nThis request has a host-enforced task write policy. Mutations require workspace-relative allow-listed paths or an exact owner project_files grant. read_files only permits reading. Explicit task denies remain binding; project grants never cover the control manifest or CAS baseline.\n"
        if dirty_buffer_guards:
            description += "\nOne or more Monaco documents are dirty. Their mutations are host-blocked until resolved.\n"
        return [
            cls(
                description=description,
                action_type=ScrephFileAction,
                observation_type=ScrephFileObservation,
                annotations=ToolAnnotations(
                    title="screph_file",
                    readOnlyHint=False,
                    destructiveHint=True,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=ScrephFileExecutor(
                    workspace_root=workspace_root,
                    write_policy=evaluator,
                    dirty_buffer_guards=dirty_buffer_guards,
                    owner_reserved_roots=owner_reserved_roots,
                ),
            )
        ]


class ScrephSearchAction(Action):
    pattern: str = Field(
        description="Regex pattern to search for in workspace text files."
    )
    path: str | None = Field(
        default=None, description="Optional workspace-relative directory or file path."
    )
    include: str | None = Field(
        default=None, description="Optional glob filter such as *.py."
    )
    case_sensitive: bool = Field(
        default=False, description="Use case-sensitive matching."
    )
    max_results: int = Field(
        default=60, ge=1, le=120, description="Maximum matches to return."
    )


class ScrephSearchObservation(Observation):
    pattern: str
    search_path: str
    include_pattern: str | None = None
    matches: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False
    error_code: str = ""
    backend: str = ""
    fallback_reason: str = ""
    scan_complete: bool = False
    stop_reason: str = ""
    cancelled: bool = False
    timed_out: bool = False
    searched_files: int = 0
    skipped_files: int = 0
    process_cleanup: str = "not_started"
    process_cleanup_error: str = ""
    stderr: str = ""
    stderr_truncated: bool = False
    processes_started: int = 0


class ScrephSearchExecutor(ToolExecutor[ScrephSearchAction, ScrephSearchObservation]):
    def __init__(self, *, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
    def __call__(
        self, action: ScrephSearchAction, conversation=None
    ) -> ScrephSearchObservation:
        from .workspace_search_control import search_cancellation
        service = WorkspaceToolService(workspace_root=self.workspace_root,
                                       should_stop=search_cancellation(conversation))
        return _text_observation(
            ScrephSearchObservation, service.execute(_request(action, "search"))
        )


SCREPH_SEARCH_TOOL_DESCRIPTION = """Screph-native workspace content search.

Searches workspace text files by regex and returns a bounded list of matching
path, line number, and preview. It never follows workspace indirections.
"""


class ScrephSearchTool(ToolDefinition[ScrephSearchAction, ScrephSearchObservation]):
    name = "screph_search"

    def declared_resources(self, action: Action) -> DeclaredResources:
        if not isinstance(action, ScrephSearchAction):
            raise TypeError(f"Expected ScrephSearchAction, got {type(action).__name__}")
        return DeclaredResources(keys=(), declared=True)

    @classmethod
    def create(cls, conv_state: "ConversationState") -> Sequence["ScrephSearchTool"]:
        return [
            cls(
                description=SCREPH_SEARCH_TOOL_DESCRIPTION,
                action_type=ScrephSearchAction,
                observation_type=ScrephSearchObservation,
                annotations=ToolAnnotations(
                    title="screph_search",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=ScrephSearchExecutor(
                    workspace_root=Path(conv_state.workspace.working_dir)
                ),
            )
        ]


class ScrephWorkspaceAction(Action):
    command: Literal["summary", "list", "tree", "stat"] = Field(
        description="Workspace inspection command."
    )
    path: str | None = Field(
        default=None, description="Workspace-relative path; defaults to workspace root."
    )
    depth: int = Field(default=2, ge=0, le=6, description="Tree depth.")
    include_hidden: bool = Field(
        default=False, description="Include dot-prefixed entries."
    )
    glob: str | None = Field(default=None, description="Optional glob filter.")
    max_entries: int = Field(default=80, ge=1, le=200, description="Maximum entries.")


class ScrephWorkspaceObservation(Observation):
    command: Literal["summary", "list", "tree", "stat"]
    workspace_root: str
    path: str
    entries: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False
    stats: dict[str, Any] = Field(default_factory=dict)


class ScrephWorkspaceExecutor(
    ToolExecutor[ScrephWorkspaceAction, ScrephWorkspaceObservation]
):
    def __init__(self, *, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.service = WorkspaceToolService(workspace_root=self.workspace_root)

    def __call__(
        self, action: ScrephWorkspaceAction, conversation=None
    ) -> ScrephWorkspaceObservation:  # noqa: ARG002
        return _text_observation(
            ScrephWorkspaceObservation,
            self.service.execute(_request(action, "workspace")),
        )


SCREPH_WORKSPACE_TOOL_DESCRIPTION = """Screph-native workspace inspector.

Use summary, list, tree, or stat to inspect only paths inside the workspace.
"""


class ScrephWorkspaceTool(
    ToolDefinition[ScrephWorkspaceAction, ScrephWorkspaceObservation]
):
    name = "screph_workspace"

    def declared_resources(self, action: Action) -> DeclaredResources:
        if not isinstance(action, ScrephWorkspaceAction):
            raise TypeError(
                f"Expected ScrephWorkspaceAction, got {type(action).__name__}"
            )
        return DeclaredResources(keys=(), declared=True)

    @classmethod
    def create(cls, conv_state: "ConversationState") -> Sequence["ScrephWorkspaceTool"]:
        return [
            cls(
                description=SCREPH_WORKSPACE_TOOL_DESCRIPTION,
                action_type=ScrephWorkspaceAction,
                observation_type=ScrephWorkspaceObservation,
                annotations=ToolAnnotations(
                    title="screph_workspace",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=ScrephWorkspaceExecutor(
                    workspace_root=Path(conv_state.workspace.working_dir)
                ),
            )
        ]


class ScrephCommandAction(Action):
    command: str = Field(
        description="One shell command to run inside the current workspace."
    )
    cwd: str | None = Field(
        default=None, description="Workspace-relative subdirectory."
    )
    timeout_seconds: float | None = Field(
        default=30.0, ge=0.1, le=600.0, description="Hard timeout in seconds."
    )


class ScrephCommandObservation(Observation):
    command: str
    cwd: str
    shell: str
    exit_code: int | None = None
    timed_out: bool = False
    duration_ms: int = 0
    stdout: str = ""
    stderr: str = ""
    error_code: str = ""
    cancelled: bool = False
    process_tree_cleanup: str = ""
    process_tree_cleanup_error: str = ""


class ScrephCommandExecutor(
    ToolExecutor[ScrephCommandAction, ScrephCommandObservation]
):
    def __init__(self, *, workspace_root: Path, handoff_commands: bool = False) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.service = WorkspaceToolService(workspace_root=self.workspace_root)
        self.handoff_commands = handoff_commands

    def __call__(
        self, action: ScrephCommandAction, conversation=None
    ) -> ScrephCommandObservation:  # noqa: ARG002
        guard = None
        if self.handoff_commands:
            from .handoff_command_authority import command_integrity_guard
            guard = command_integrity_guard(conversation)
        try:
            if guard:
                guard()
            return _text_observation(
                ScrephCommandObservation, self.service.execute(_request(action, "command"))
            )
        finally:
            if guard:
                guard()


SCREPH_COMMAND_TOOL_DESCRIPTION = """Screph-native host command runner.

Runs one command inside the workspace in a fresh PowerShell (Windows) or bash
process and returns bounded stdout, stderr, exit code, and working directory.
"""


class ScrephCommandTool(ToolDefinition[ScrephCommandAction, ScrephCommandObservation]):
    name = "screph_command"

    def declared_resources(self, action: Action) -> DeclaredResources:
        if not isinstance(action, ScrephCommandAction):
            raise TypeError(
                f"Expected ScrephCommandAction, got {type(action).__name__}"
            )
        return DeclaredResources(keys=("workspace:command",), declared=True)

    @classmethod
    def create(cls, conv_state: "ConversationState", *, handoff_commands: bool = False) -> Sequence["ScrephCommandTool"]:
        return [
            cls(
                description=SCREPH_COMMAND_TOOL_DESCRIPTION,
                action_type=ScrephCommandAction,
                observation_type=ScrephCommandObservation,
                annotations=ToolAnnotations(
                    title="screph_command",
                    readOnlyHint=False,
                    destructiveHint=True,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=ScrephCommandExecutor(
                    workspace_root=Path(conv_state.workspace.working_dir),
                    handoff_commands=handoff_commands,
                ),
            )
        ]


register_tool(ScrephFileTool.name, ScrephFileTool)
register_tool(ScrephSearchTool.name, ScrephSearchTool)
register_tool(ScrephWorkspaceTool.name, ScrephWorkspaceTool)
register_tool(ScrephCommandTool.name, ScrephCommandTool)
