from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff

from ..agent_core.contracts import (
    CODEGEN_TOOL_POLICIES,
    CodegenActiveDocument,
    CodegenChatHistoryMessage,
    CodegenChatRequest,
    CodegenDiagnosticsBundleContext,
    CodegenOpenDocumentContext,
    CodegenRuntimeDebugContext,
)
from ..agent_core.request_context import (
    build_attachment_contexts,
    build_current_file_context,
    build_selection_context,
    build_unsaved_buffer_context,
)
from ..session_runtime import (
    conversation_id_for_session,
    ensure_current_process_codegen_session,
)
from llm.core.codegen_selection import resolve_codegen_backend
from llm.core.profiles import LLMProfileService
from runtime.agent_hosts.codex.settings import selected_source
from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
from ..target_files import resolve_codegen_target_profile
from .chat import build_system_prompt


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentRequestBuildInput:
    user_message: str
    project_json: Path | None
    output_dir: Path | None
    current_code_file: str
    current_code: str
    active_file_path: Path | None
    active_snapshot: object | None
    selected_code: str
    open_snapshots: tuple[object, ...] = ()
    history_messages: tuple[CodegenChatHistoryMessage, ...] = ()
    attachment_paths: tuple[Path, ...] = ()
    stale_attachment_paths: tuple[Path, ...] = ()
    expected_attachment_sha256: dict[str, str] = field(default_factory=dict)
    guide_paths: tuple[Path, ...] = ()
    tool_policy: str = "edit"
    terminal_access_approved: bool = False
    runtime_debug: CodegenRuntimeDebugContext | None = None
    diagnostics_bundle: CodegenDiagnosticsBundleContext | None = None
    settings_manager: object | None = None
    external_handoff_schema: str = ""
    external_handoff_payload: dict[str, Any] = field(default_factory=dict)
    external_handoff_attachment_paths: tuple[Path, ...] = ()
    include_project_json: bool = True
    preferred_backend: str = ""
    selected_skill_paths: tuple[str, ...] = ()
    conversation_identity: object | None = None
    project_file_policy: dict | None = None


class CodegenAgentRequestBuilder:
    """Build one validated agent turn without depending on Qt widget state."""

    def build(self, build_input: AgentRequestBuildInput) -> CodegenChatRequest:
        tool_policy = str(build_input.tool_policy or "").strip()
        terminal_access_approved = bool(build_input.terminal_access_approved)
        self._validate_tool_policy(
            tool_policy=tool_policy,
            terminal_access_approved=terminal_access_approved,
            external_handoff_schema=build_input.external_handoff_schema,
        )
        dirty_file_snapshots = tuple(
            snapshot
            for snapshot in build_input.open_snapshots
            if bool(getattr(snapshot, "dirty", False))
            and bool(str(getattr(snapshot, "file_path", "") or "").strip())
        )
        active_dirty_file = bool(
            getattr(build_input.active_snapshot, "dirty", False)
        ) and bool(
            str(
                getattr(build_input.active_snapshot, "file_path", "")
                or build_input.active_file_path
                or ""
            ).strip()
        )
        if tool_policy == "full" and (dirty_file_snapshots or active_dirty_file):
            raise ValueError(
                "tool_policy=full is incompatible with dirty Monaco buffers; "
                "save or discard every file-backed dirty tab before granting "
                "terminal access"
            )

        workspace_root = self._workspace_root(build_input)
        current_folder = self._current_folder(
            active_file_path=build_input.active_file_path,
            workspace_root=workspace_root,
        )
        current_code_file = (
            str(build_input.active_file_path)
            if build_input.active_file_path is not None
            else str(build_input.current_code_file or "")
        )
        attachment_paths = tuple(Path(path) for path in build_input.attachment_paths)
        handoff_payload: dict[str, Any] = {}
        handoff_control_store_path: Path | None = None
        request_project_json = build_input.project_json
        context_source = "structured"

        from ..target_files import CodegenTargetProfile
        target_profile = CodegenTargetProfile()
        if not build_input.external_handoff_payload:
            target_profile = resolve_codegen_target_profile(
                settings_manager=build_input.settings_manager,
                project_json_path=build_input.project_json,
                output_dir=build_input.output_dir,
                current_file=build_input.active_file_path,
                guide_paths=list(build_input.guide_paths),
            )

        if (
            build_input.external_handoff_schema == "screph.agent_handoff.v2"
            and build_input.external_handoff_payload
        ):
            handoff_payload = dict(build_input.external_handoff_payload)
            from ide_interaction.agent_handoff_v2.control_store import ControlStore

            handoff_control_store_path = ControlStore().path
            context_source = "agent_handoff_v2:screph_code"
            transport_path = Path(str(handoff_payload["transport_path"]))
            from ide_interaction.agent_handoff_v2.project_files import resolve_transport_project_ref
            handoff_canonical = resolve_transport_project_ref(transport_path, handoff_payload["transport"],
                str(handoff_payload["transport"]["documents"]["canonical_ref"]))
            request_project_json = (
                handoff_canonical if build_input.include_project_json else None
            )
            attachment_paths = self._dedupe_paths(
                (*attachment_paths, *build_input.external_handoff_attachment_paths)
            )
        elif (
            workspace_root is not None
            and build_input.project_json is not None
            and tool_policy != "full"
        ):
            from screen_selector.selector.persistence.project_location import resolve_project_location

            # The editor opens the root result descriptor as an ordinary file.
            # Handoff resolves the selected canonical source or copy, never that descriptor.
            location = resolve_project_location(build_input.project_json)
            preparation = prepare_agent_handoff(
                workspace=workspace_root,
                canonical_project_path=location.canonical_path,
                guide_paths=list(build_input.guide_paths),
                adapter_profile_id="screph_code",
                objective=build_input.user_message,
                settings_manager=build_input.settings_manager,
                project_file_policy=build_input.project_file_policy,
            )
            handoff_payload = {
                "schema": "screph.agent_handoff.v2",
                "schema_version": "2.0.0",
                "task": preparation.intent.task.to_dict(),
                "transport": dict(preparation.bundle.transport),
                "transport_path": str(preparation.bundle.transport_path),
            }
            handoff_control_store_path = preparation.control_store.path
            context_source = "agent_handoff_v2:screph_code"
            request_project_json = (
                None
                if preparation.projection_strategy_id == "simplified_documents"
                else preparation.bundle.canonical_path
            )
            attachment_paths = self._dedupe_paths(
                (*attachment_paths, *preparation.bundle.attachment_paths)
            )

        if handoff_payload:
            from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
            from ide_interaction.agent_handoff_v2.contracts import AgentTask
            _transport, owned_task, _paths = load_and_validate_delivery_bundle(
                transport_path=Path(handoff_payload["transport_path"]),
                workspace=workspace_root,
                expected_task=AgentTask.from_dict(handoff_payload["task"]),
            )
            target = owned_task.target
            target_profile = replace(
                target_profile, mode=target["target_id"],
                display_name={"ros2": "ROS 2", "generic": "Общий проект"}.get(target["target_id"], target["language"]),
                primary_filename=target["primary_file"], code_fence=target["language"],
            )

        active_document = CodegenActiveDocument(
            document_id=getattr(build_input.active_snapshot, "document_id", None),
            file_path=current_code_file,
            uri=getattr(build_input.active_snapshot, "uri", None),
            language=getattr(build_input.active_snapshot, "language", None),
            dirty=getattr(build_input.active_snapshot, "dirty", None),
        )
        active_document_id = str(
            getattr(build_input.active_snapshot, "document_id", "") or ""
        )
        open_documents = tuple(
            CodegenOpenDocumentContext(
                document_id=str(getattr(snapshot, "document_id", "") or ""),
                file_path=(
                    str(getattr(snapshot, "file_path", "") or "").strip() or None
                ),
                uri=str(getattr(snapshot, "uri", "") or "").strip() or None,
                language=(
                    str(getattr(snapshot, "language", "") or "").strip() or None
                ),
                dirty=bool(getattr(snapshot, "dirty", False)),
                active=(
                    str(getattr(snapshot, "document_id", "") or "")
                    == active_document_id
                ),
                current_text=(
                    str(getattr(snapshot, "current_text", "") or "")
                    if bool(getattr(snapshot, "dirty", False))
                    else ""
                ),
                saved_text=(
                    str(getattr(snapshot, "saved_text", "") or "")
                    if bool(getattr(snapshot, "dirty", False))
                    else ""
                ),
            )
            for snapshot in build_input.open_snapshots
            if str(getattr(snapshot, "document_id", "") or "").strip()
        )
        current_file_context = build_current_file_context(
            active_snapshot=build_input.active_snapshot,
            fallback_file_path=current_code_file,
        )
        selection = build_selection_context(
            active_snapshot=build_input.active_snapshot,
            selected_code=build_input.selected_code,
        )
        unsaved_buffer = build_unsaved_buffer_context(
            active_snapshot=build_input.active_snapshot,
            fallback_file_path=current_code_file,
            current_code=build_input.current_code,
        )
        attachment_contexts = build_attachment_contexts(
            attachment_paths=attachment_paths,
            workspace_root=workspace_root,
            stale_paths=build_input.stale_attachment_paths,
            expected_sha256=build_input.expected_attachment_sha256,
        )
        session = ensure_current_process_codegen_session()
        effective_backend = resolve_codegen_backend(
            build_input.settings_manager,
            build_input.preferred_backend,
        )
        role_selection = (
            LLMProfileService(settings_manager=build_input.settings_manager).get_role_selection("codegen")
            if build_input.settings_manager is not None
            else None
        )
        permission_policy = capture_permission_policy(build_input.settings_manager)
        selected_profile_id = (
            role_selection.profile_id if role_selection is not None else ""
        )
        selected_model_id = (
            role_selection.model_id if role_selection is not None else ""
        )
        if (
            build_input.settings_manager is not None
            and effective_backend == "codex"
        ):
            try:
                if selected_source(build_input.settings_manager) == "opencodex":
                    selected_profile_id = "opencodex"
                    selected_model_id = str(
                        build_input.settings_manager.get_setting(
                            "codex_cli.model", ""
                        )
                        or ""
                    ).strip()
            except Exception:
                pass
        if not context_source.startswith("agent_handoff_v2:"):
            context_source = f"structured_{effective_backend}"
        logger.info(
            "agent.request backend=%s source=%s policy=%s attachments=%s",
            effective_backend,
            context_source,
            tool_policy,
            len(attachment_paths),
        )
        conversation_id = conversation_id_for_session(session.session_id, backend=effective_backend,
            profile_id=selected_profile_id, workspace_root=workspace_root)
        persistence_dir = session.conversations_dir
        if build_input.conversation_identity is not None:
            from ..agent_core.conversation_replay import current_codegen_conversation_identity
            from ..agent_core.conversation_history import CodegenConversationHistory
            scope = current_codegen_conversation_identity(settings_manager=build_input.settings_manager,
                backend=effective_backend, workspace_root=workspace_root)
            owned = CodegenConversationHistory(scope).identity(build_input.conversation_identity.conversation_id)
            if (owned.backend != effective_backend
                    or owned.persistence_dir != build_input.conversation_identity.persistence_dir):
                raise ValueError("Selected Code conversation scope changed before dispatch.")
            conversation_id, persistence_dir = owned.conversation_id, owned.persistence_dir
        request = CodegenChatRequest(
            system_prompt=build_system_prompt(
                target_display_name=target_profile.display_name,
                primary_filename=target_profile.primary_filename,
                code_fence=target_profile.code_fence,
            ),
            user_message=str(build_input.user_message or ""),
            mode="agent",
            project_json=request_project_json,
            output_dir=build_input.output_dir,
            workspace_root=workspace_root,
            current_folder=current_folder,
            history_messages=build_input.history_messages,
            active_document=active_document,
            open_documents=open_documents,
            current_file=current_file_context,
            selection=selection,
            unsaved_buffer=unsaved_buffer,
            runtime_debug=build_input.runtime_debug,
            diagnostics_bundle=build_input.diagnostics_bundle,
            attachment_paths=attachment_paths,
            attachment_contexts=attachment_contexts,
            project_handoff=handoff_payload,
            handoff_control_store_path=handoff_control_store_path,
            context_source=context_source,
            preferred_backend=effective_backend,
            selected_profile_id=selected_profile_id,
            selected_model_id=selected_model_id,
            selected_skill_paths=tuple(build_input.selected_skill_paths),
            tool_policy=tool_policy,
            terminal_access_approved=terminal_access_approved,
            permission_mode=permission_policy.mode,
            current_code=build_input.current_code,
            session_id=session.session_id,
            conversation_id=conversation_id,
            persistence_dir=persistence_dir,
            action_request_store_path=session.action_requests_dir,
        )

        from ..agent_core.handoff_command_authority import grant_host_handoff_commands
        return grant_host_handoff_commands(request, captured_permission=permission_policy)

    @staticmethod
    def _validate_tool_policy(
        *,
        tool_policy: str,
        terminal_access_approved: bool,
        external_handoff_schema: str,
    ) -> None:
        if tool_policy not in CODEGEN_TOOL_POLICIES:
            raise ValueError("tool_policy must be one of: read_only, edit, full")
        if terminal_access_approved and tool_policy != "full":
            raise ValueError(
                "terminal_access_approved is valid only for tool_policy=full"
            )
        if tool_policy == "full" and not terminal_access_approved:
            raise ValueError(
                "tool_policy=full requires explicit terminal_access_approved"
            )

    @staticmethod
    def _workspace_root(build_input: AgentRequestBuildInput) -> Path | None:
        if build_input.output_dir is not None:
            return build_input.output_dir
        if build_input.project_json is not None:
            return build_input.project_json.parent
        return None

    @staticmethod
    def _current_folder(
        *,
        active_file_path: Path | None,
        workspace_root: Path | None,
    ) -> str | None:
        if active_file_path is not None:
            return str(active_file_path.parent)
        if workspace_root is not None:
            return str(workspace_root)
        return None

    @staticmethod
    def _dedupe_paths(paths: tuple[Path, ...]) -> tuple[Path, ...]:
        deduped: list[Path] = []
        seen: set[str] = set()
        for raw_path in paths:
            path = Path(raw_path)
            # Preserve each approved lexical attachment identity across source
            # redirects; resolving here could collapse it into an unapproved row.
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(path)
        return tuple(deduped)
