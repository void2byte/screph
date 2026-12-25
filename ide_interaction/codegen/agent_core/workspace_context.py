"""SDK-independent Codegen workspace request and handoff context."""

from __future__ import annotations

import copy
import logging
from collections.abc import Mapping
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from .contracts import (
    CodegenAttachmentContext,
    CodegenChatHistoryMessage,
    CodegenChatRequest,
)
from .observability import persist_codegen_turn_artifact
from .request_context import build_attachment_contexts
from .staged_artifacts import StagedArtifactManager


logger = logging.getLogger(__name__)


class _ValidatedProjectHandoff(Mapping[str, Any]):
    """Private marker for an independently validated immutable delivery."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.__payload = copy.deepcopy(dict(payload))

    def __getitem__(self, key: str) -> Any:
        return copy.deepcopy(self.__payload[key])

    def __iter__(self):
        return iter(self.__payload)

    def __len__(self) -> int:
        return len(self.__payload)

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.__payload)


class CodegenWorkspaceContext:
    """Common workspace preparation, handoff, and request-context behavior.

    Both native engines consume the same validated delivery and host-enforced
    file policy; the runtime identity remains explicit in execution evidence.
    """

    _selection_text_limit = 2000
    _message_attachment_preview_limit = 6
    _message_diagnostics_file_limit = 8
    _history_message_limit = 12
    _history_chars_limit = 24_000
    _history_item_chars_limit = 4_000
    _handoff_adapter_profile_id = "screph_code"
    _handoff_producer = "screph_code"
    _handoff_runtime = "openhands"

    def __init__(
        self,
        *,
        project_json: Path | None,
        output_dir: Path | None,
        settings_manager: Any,
    ) -> None:
        self.project_json = project_json
        self.output_dir = output_dir
        self.settings_manager = settings_manager

    def _resolve_workspace_root(self, request: CodegenChatRequest) -> Path:
        if request.workspace_root is not None:
            return request.workspace_root
        if request.output_dir is not None:
            return request.output_dir
        if request.project_json is not None:
            return request.project_json.parent
        if self.output_dir is not None:
            return self.output_dir
        if self.project_json is not None:
            return self.project_json.parent
        return Path.cwd()
    @staticmethod
    def _is_path_within_workspace(path: Path, workspace_root: Path) -> bool:
        try:
            path.resolve().relative_to(workspace_root.resolve())
            return True
        except Exception:
            return False
    def _stage_attachment_contexts(
        self,
        request: CodegenChatRequest,
        runtime_paths,
    ) -> tuple[CodegenAttachmentContext, ...]:
        contexts = tuple(request.attachment_contexts or ())
        if not contexts and request.attachment_paths:
            contexts = build_attachment_contexts(
                attachment_paths=request.attachment_paths,
                workspace_root=runtime_paths.workspace_root,
                stale_paths=(),
            )
        if not contexts:
            return ()

        staged_items: list[CodegenAttachmentContext] = []
        artifact_manager = StagedArtifactManager(
            workspace_root=Path(runtime_paths.workspace_root),
            turn_id=request.turn_id,
        )
        for index, item in enumerate(contexts, start=1):
            raw_path = str(getattr(item, "path", "") or "").strip()
            expected = getattr(item, "expected_sha256", None)
            verified = None
            if expected is not None:
                from .request_context import verify_reviewed_attachment
                verified = verify_reviewed_attachment(raw_path, expected)
            if not raw_path:
                staged_items.append(item)
                continue
            try:
                path = Path(raw_path)
            except Exception:
                staged_items.append(replace(item, access_mode="metadata_only"))
                continue
            try:
                exists = path.exists() and path.is_file()
            except Exception:
                exists = False
            if not exists:
                staged_items.append(replace(item, access_mode="metadata_only"))
                continue
            if expected is None and self._is_path_within_workspace(path, runtime_paths.workspace_root):
                relative = getattr(item, "relative_path", None)
                if not relative:
                    try:
                        relative = path.resolve().relative_to(runtime_paths.workspace_root.resolve()).as_posix()
                    except Exception:
                        relative = str(path)
                staged_items.append(
                    replace(
                        item,
                        relative_path=relative,
                        workspace_access_path=relative,
                        access_mode="workspace_original",
                    )
                )
                continue
            staged_path = (artifact_manager.stage_attachment(path, index=index, reviewed_bytes=verified)
                           if verified is not None else artifact_manager.stage_attachment(path, index=index))
            if expected is not None:
                from .request_context import verify_reviewed_attachment
                verify_reviewed_attachment(staged_path, expected)
            staged_items.append(
                replace(
                    item,
                    workspace_access_path=artifact_manager.workspace_relative(
                        staged_path
                    ),
                    access_mode="staged_copy",
                )
            )
        return tuple(staged_items)
    def _prepare_workspace_request(
        self,
        request: CodegenChatRequest,
        runtime_paths,
    ) -> CodegenChatRequest:
        staged_contexts = self._stage_attachment_contexts(request, runtime_paths)
        prepared_attachment_paths: list[Path] = []
        seen_attachment_paths: set[str] = set()
        for index, item in enumerate(staged_contexts):
            workspace_access_path = str(getattr(item, "workspace_access_path", "") or "").strip()
            if workspace_access_path:
                candidate = Path(workspace_access_path)
                key = candidate.as_posix()
                if key not in seen_attachment_paths:
                    prepared_attachment_paths.append(candidate)
                    seen_attachment_paths.add(key)
                continue
            if index < len(request.attachment_paths or ()):
                candidate = Path(request.attachment_paths[index])
                key = candidate.as_posix() if not candidate.is_absolute() else str(candidate)
                if key not in seen_attachment_paths:
                    prepared_attachment_paths.append(candidate)
                    seen_attachment_paths.add(key)
        unsaved_buffer = request.unsaved_buffer
        open_documents = list(request.open_documents or ())
        staged_open_documents = []
        staged_by_document_id: dict[str, str] = {}
        artifact_manager = None
        for index, document in enumerate(open_documents, start=1):
            if not document.dirty or not str(document.current_text or ""):
                staged_open_documents.append(document)
                continue
            if artifact_manager is None:
                artifact_manager = StagedArtifactManager(
                    workspace_root=Path(runtime_paths.workspace_root),
                    turn_id=request.turn_id,
                )
            staged_path = artifact_manager.stage_unsaved_buffer(
                file_path=document.file_path,
                text=document.current_text,
                artifact_key=f"{index:02d}_{document.document_id}",
            )
            workspace_access_path = artifact_manager.workspace_relative(staged_path)
            staged_by_document_id[str(document.document_id)] = workspace_access_path
            staged_open_documents.append(
                replace(
                    document,
                    workspace_access_path=workspace_access_path,
                    access_mode="staged_copy",
                )
            )
        if (
            unsaved_buffer is not None
            and unsaved_buffer.dirty
            and str(unsaved_buffer.current_text or "")
        ):
            staged_match = staged_by_document_id.get(
                str(unsaved_buffer.document_id or "")
            )
            if staged_match:
                unsaved_buffer = replace(
                    unsaved_buffer,
                    workspace_access_path=staged_match,
                    access_mode="staged_copy",
                )
            else:
                if artifact_manager is None:
                    artifact_manager = StagedArtifactManager(
                        workspace_root=Path(runtime_paths.workspace_root),
                        turn_id=request.turn_id,
                    )
                staged_unsaved = artifact_manager.stage_unsaved_buffer(
                    file_path=unsaved_buffer.file_path,
                    text=unsaved_buffer.current_text,
                    artifact_key="active",
                )
                unsaved_buffer = replace(
                    unsaved_buffer,
                    workspace_access_path=artifact_manager.workspace_relative(
                        staged_unsaved
                    ),
                    access_mode="staged_copy",
                )
        if (
            not staged_contexts
            and unsaved_buffer is request.unsaved_buffer
            and tuple(staged_open_documents) == tuple(request.open_documents or ())
        ):
            return request
        return replace(
            request,
            attachment_paths=tuple(prepared_attachment_paths),
            attachment_contexts=staged_contexts,
            unsaved_buffer=unsaved_buffer,
            open_documents=tuple(staged_open_documents),
        )
    @staticmethod
    def _serialize_context_item(item: object | None) -> dict[str, Any]:
        if item is None:
            return {}
        if isinstance(item, dict):
            return dict(item)
        try:
            return asdict(item)
        except Exception:
            if hasattr(item, "__dict__"):
                return dict(getattr(item, "__dict__", {}) or {})
        return {}
    @classmethod
    def _serialize_open_document(cls, item: object) -> dict[str, Any]:
        payload = cls._serialize_context_item(item)
        current_text = str(payload.pop("current_text", "") or "")
        saved_text = str(payload.pop("saved_text", "") or "")
        payload["current_chars"] = len(current_text)
        payload["saved_chars"] = len(saved_text)
        return payload
    @staticmethod
    def _relative_workspace_path(path_like: object, workspace_root: Path) -> str:
        value = str(path_like or "").strip()
        if not value:
            return ""
        try:
            path = Path(value)
        except Exception:
            return value
        try:
            return path.resolve().relative_to(workspace_root.resolve()).as_posix()
        except Exception:
            if not path.is_absolute():
                return path.as_posix()
        return value
    def _build_screph_diagnostics_context(
        self,
        request: CodegenChatRequest,
        runtime_paths,
    ) -> dict[str, Any]:
        payload = self._serialize_context_item(request.diagnostics_bundle)
        if not payload:
            return {}

        workspace_root = Path(runtime_paths.workspace_root)
        bundle_dir_value = str(payload.get("bundle_dir") or "").strip()
        payload["workspace_bundle_dir"] = ""
        payload["workspace_files"] = []
        payload["access_mode"] = "metadata_only"

        if not bundle_dir_value:
            return payload

        try:
            bundle_dir = Path(bundle_dir_value)
        except Exception:
            return payload

        try:
            bundle_exists = bundle_dir.exists() and bundle_dir.is_dir()
        except Exception:
            bundle_exists = False
        if not bundle_exists:
            return payload

        declared_files = tuple(
            str(item)
            for item in list(payload.get("files") or ())
            if str(item or "").strip()
        )
        if not declared_files:
            return payload

        if self._is_path_within_workspace(bundle_dir, workspace_root):
            accessible_dir = bundle_dir
            accessible_files = tuple(
                (bundle_dir / Path(relative)).resolve(strict=True)
                for relative in declared_files
            )
            for source in accessible_files:
                source.relative_to(bundle_dir.resolve())
                if not source.is_file():
                    raise ValueError(
                        f"diagnostic artifact is not a file: {source}"
                    )
            access_mode = "workspace_original"
        else:
            artifact_manager = StagedArtifactManager(
                workspace_root=workspace_root,
                turn_id=request.turn_id,
            )
            accessible_dir, accessible_files = (
                artifact_manager.stage_diagnostics_bundle(
                    bundle_dir=bundle_dir,
                    files=declared_files,
                    bundle_name=str(
                        payload.get("bundle_name")
                        or bundle_dir.name
                        or "bundle"
                    ),
                )
            )
            access_mode = "staged_copy"

        payload["access_mode"] = access_mode
        payload["workspace_bundle_dir"] = accessible_dir.resolve().relative_to(
            workspace_root.resolve()
        ).as_posix()

        workspace_files: list[dict[str, Any]] = []
        for source in sorted(accessible_files):
            relative = source.resolve().relative_to(workspace_root.resolve()).as_posix()
            workspace_files.append(
                {
                    "name": source.name,
                    "workspace_access_path": relative,
                    "size_bytes": int(source.stat().st_size),
                }
            )
        payload["workspace_files"] = workspace_files
        return payload
    def _build_screph_context_payload(
        self,
        request: CodegenChatRequest,
        runtime_paths,
    ) -> dict[str, Any]:
        workspace_root = Path(runtime_paths.workspace_root)
        attachments: list[dict[str, Any]] = []
        for item in list(request.attachment_contexts or ()):
            payload = self._serialize_context_item(item)
            if not payload:
                continue
            payload.setdefault("workspace_access_path", "")
            payload.setdefault("access_mode", "metadata_only")
            attachments.append(payload)

        return {
            "workspace_root": str(workspace_root),
            "current_folder": str(request.current_folder or ""),
            "active_document": self._serialize_context_item(request.active_document),
            "open_documents": [
                self._serialize_open_document(item)
                for item in list(request.open_documents or ())
            ],
            "current_file": self._serialize_context_item(request.current_file),
            "selection": self._serialize_context_item(request.selection),
            "unsaved_buffer": self._serialize_context_item(request.unsaved_buffer),
            "runtime_debug": self._serialize_context_item(request.runtime_debug),
            "diagnostics_bundle": self._build_screph_diagnostics_context(
                request,
                runtime_paths,
            ),
            "attachments": attachments,
            "project_handoff": self._validated_project_handoff(request) or {},
            "action_requests": self._action_request_context(request),
        }
    @staticmethod
    def _dirty_buffer_write_guards(
        request: CodegenChatRequest,
        runtime_paths,
    ) -> list[dict[str, Any]]:
        workspace_root = Path(runtime_paths.workspace_root).resolve()
        guards: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        buffers = list(request.open_documents or ())
        if request.unsaved_buffer is not None:
            buffers.append(request.unsaved_buffer)
        for buffer in buffers:
            if not bool(getattr(buffer, "dirty", False)):
                continue
            file_path = str(getattr(buffer, "file_path", "") or "").strip()
            if not file_path:
                continue
            raw_path = Path(file_path)
            candidate = raw_path if raw_path.is_absolute() else workspace_root / raw_path
            try:
                workspace_path = candidate.resolve().relative_to(
                    workspace_root
                ).as_posix()
            except Exception:
                continue
            if workspace_path in seen_paths:
                continue
            seen_paths.add(workspace_path)
            guards.append(
                {
                    "workspace_path": workspace_path,
                    "document_id": str(
                        getattr(buffer, "document_id", "") or ""
                    ),
                    "staged_snapshot_path": str(
                        getattr(buffer, "workspace_access_path", "") or ""
                    ),
                }
            )
        return guards
    @staticmethod
    def _action_request_context(request: CodegenChatRequest) -> list[dict[str, Any]]:
        if request.action_request_store_path is None:
            return []
        try:
            from ..agent_ide import AgentIdeActionRequestStore

            records = AgentIdeActionRequestStore(
                request.action_request_store_path
            ).list_records(
                session_id=str(request.session_id or "") or None,
                conversation_id=str(request.conversation_id or "") or None,
                targets=("user", "ai_agent", "screph"),
            )[-20:]
        except Exception:
            return []
        return [record.as_dict() for record in records]
    @classmethod
    def _validated_project_handoff(
        cls,
        request: CodegenChatRequest,
    ) -> dict[str, Any] | None:
        handoff = request.project_handoff
        if not handoff:
            return None
        if isinstance(handoff, _ValidatedProjectHandoff):
            return handoff.to_dict()
        if not isinstance(handoff, Mapping):
            raise ValueError("project_handoff must be an object")
        normalized = dict(handoff)
        if (
            normalized.get("schema") != "screph.agent_handoff.v2"
            or normalized.get("schema_version") != "2.0.0"
        ):
            raise ValueError("unsupported project_handoff schema/version")
        task = normalized.get("task")
        transport = normalized.get("transport")
        if not isinstance(task, Mapping):
            raise ValueError("v2 project handoff is missing task")
        if not isinstance(transport, Mapping):
            raise ValueError("v2 project handoff is missing transport")
        transport_path_value = normalized.get("transport_path")
        if not isinstance(transport_path_value, (str, Path)):
            raise ValueError("v2 project handoff is missing transport_path")
        workspace = request.workspace_root or request.output_dir
        if workspace is None:
            raise ValueError("v2 project handoff requires workspace_root")
        from ide_interaction.agent_handoff_v2.adapters import (
            load_and_validate_delivery_bundle,
        )
        from ide_interaction.agent_handoff_v2.contracts import AgentTask

        expected_task = AgentTask.from_dict(task)
        transport_path = Path(transport_path_value)
        validated_transport, validated_task, _ = (
            load_and_validate_delivery_bundle(
                transport_path=transport_path,
                workspace=Path(workspace),
                expected_task=expected_task,
                expected_transport=transport,
            )
        )
        profile = validated_transport.get("adapter_profile")
        from ide_interaction.agent_handoff_v2.adapters import (
            get_adapter_profile,
        )

        registered_profile = get_adapter_profile(cls._handoff_adapter_profile_id)
        if (
            validated_task != expected_task
            or not isinstance(profile, Mapping)
            or profile.get("id") != cls._handoff_adapter_profile_id
            or profile.get("version") != "2.0.0"
            or tuple(profile.get("transport_capabilities") or ())
            != tuple(
                item.value
                for item in registered_profile.transport_capabilities
            )
            or tuple(profile.get("agent_environment_capabilities") or ())
            != tuple(
                item.value
                for item in registered_profile.agent_environment_capabilities
            )
            or tuple(profile.get("host_enforced_guarantees") or ())
            != registered_profile.host_enforced_guarantees
            or tuple(profile.get("observable_events") or ())
            != registered_profile.observable_events
        ):
            raise ValueError(
                "v2 project handoff is not an exact Screph Code/OpenHands delivery"
            )
        required_execution = set(
            validated_task.capabilities.get("required_to_execute") or ()
        )
        available_execution = {
            item.value
            for item in registered_profile.agent_environment_capabilities
        }
        unmet_execution = sorted(required_execution - available_execution)
        if unmet_execution:
            raise ValueError(
                "capability_missing: OpenHands cannot execute this task: "
                + ", ".join(unmet_execution)
            )
        control_store_path = request.handoff_control_store_path
        if control_store_path is None:
            raise ValueError(
                "v2 project handoff has no trusted control-store reference"
            )
        from ide_interaction.agent_handoff_v2.control_store import ControlStore

        stored_task = ControlStore(Path(control_store_path)).task_for_delivery(
            str(validated_transport.get("delivery_id") or "")
        )
        if stored_task != validated_task:
            raise ValueError(
                "v2 project handoff task differs from the control-plane task"
            )
        normalized["task"] = validated_task.to_dict()
        normalized["transport"] = validated_transport
        normalized["transport_path"] = str(transport_path.resolve(strict=True))
        return normalized
    @classmethod
    def _with_validated_project_handoff(
        cls,
        request: CodegenChatRequest,
    ) -> CodegenChatRequest:
        if isinstance(request.project_handoff, _ValidatedProjectHandoff):
            return request
        normalized = cls._validated_project_handoff(request)
        if normalized is None:
            return request
        return replace(
            request,
            project_handoff=_ValidatedProjectHandoff(normalized),
        )
    @classmethod
    def _validated_delivery_id(cls, request: CodegenChatRequest) -> str:
        handoff = cls._validated_project_handoff(request)
        if handoff is None:
            return ""
        transport = handoff.get("transport")
        if not isinstance(transport, Mapping):
            return ""
        return str(transport.get("delivery_id") or "").strip()
    @classmethod
    def _record_handoff_started(cls, request: CodegenChatRequest) -> None:
        delivery_id = cls._validated_delivery_id(request)
        if not delivery_id:
            return
        from ide_interaction.agent_handoff_v2.control_store import ControlStore

        if request.handoff_control_store_path is None:
            raise ValueError("verified handoff has no control-store reference")
        ControlStore(request.handoff_control_store_path).record_external_evidence(
            delivery_id=delivery_id,
            kind="turn_started",
            producer=cls._handoff_producer,
            strength="runtime",
            summary={"runtime": cls._handoff_runtime, "phase": "execute_chat"},
            delivery_state="running",
        )
    @classmethod
    def _accept_handoff_delivery(
        cls,
        request: CodegenChatRequest,
        *,
        runtime_request_id: str,
    ) -> None:
        """Commit adapter acceptance only at the runtime execution boundary."""

        delivery_id = cls._validated_delivery_id(request)
        if not delivery_id:
            return
        if request.handoff_control_store_path is None:
            raise ValueError("verified handoff has no control-store reference")
        from ide_interaction.agent_handoff_v2.control_store import ControlStore

        store = ControlStore(request.handoff_control_store_path)
        state = str(
            store.delivery_snapshot(delivery_id)["delivery"]["state"]
        )
        if state in {
            "adapter_accepted",
            "prepared_for_user",
            "running",
            "terminal",
        }:
            return
        if state != "ready_for_dispatch":
            raise ValueError(
                "handoff delivery is not ready for OpenHands acceptance: "
                + state
            )
        claimed = store.claim_delivery(
            delivery_id,
            lease_owner=f"{cls._handoff_producer}:{runtime_request_id}",
        )
        try:
            store.add_evidence(
                claimed=claimed,
                kind="bundle_materialized",
                producer=cls._handoff_producer,
                strength="producer",
                summary={
                    "runtime_request_id": str(runtime_request_id),
                    "phase": "runtime_accept",
                },
            )
            store.add_evidence(
                claimed=claimed,
                kind="transport_accepted",
                producer=cls._handoff_producer,
                strength="host",
                summary={
                    "runtime_request_id": str(runtime_request_id),
                    "runtime": cls._handoff_runtime,
                },
            )
            store.complete_attempt(
                claimed,
                delivery_state="adapter_accepted",
                transport_request_id=str(runtime_request_id),
            )
        except Exception as exc:
            try:
                store.fail_attempt(
                    claimed,
                    error_code="runtime_accept_failed",
                    error_message=str(exc),
                    retryable=False,
                )
            except Exception:
                pass
            raise
    def _run_handoff_verification(
        self,
        request: CodegenChatRequest,
    ) -> tuple[dict[str, Any], ...]:
        from .handoff_command_authority import fresh_handoff, validate_handoff_command_grant
        handoff = fresh_handoff(request)
        if handoff is None:
            return ()
        if request.tool_policy == "full":
            validate_handoff_command_grant(request)
        from ide_interaction.agent_handoff_v2.contracts import AgentTask
        from ide_interaction.agent_handoff_v2.verification import (
            HostVerificationExecutor,
        )

        task = AgentTask.from_dict(handoff["task"])
        workspace = request.workspace_root or request.output_dir
        if workspace is None:
            raise ValueError("verified handoff has no workspace")
        return HostVerificationExecutor(
            workspace=Path(workspace),
            settings_manager=self.settings_manager,
        ).execute(
            task_target=task.target,
            verification=task.verification,
        )
    @classmethod
    def _handoff_write_policy(
        cls,
        request: CodegenChatRequest,
    ) -> dict[str, Any] | None:
        handoff = cls._validated_project_handoff(request)
        if handoff is None:
            return None
        task = handoff["task"]
        write_policy = task.get("write_policy")
        if not isinstance(write_policy, Mapping):
            raise ValueError("v2 project handoff is missing task.write_policy")
        return dict(write_policy)
    @classmethod
    def _validated_tool_policy(
        cls,
        request: CodegenChatRequest,
    ) -> str:
        policy = str(request.tool_policy or "").strip()
        if policy not in {"read_only", "edit", "full"}:
            raise ValueError(
                "tool_policy must be one of: read_only, edit, full"
            )
        terminal_approved = bool(request.terminal_access_approved)
        if terminal_approved and policy != "full":
            raise ValueError(
                "terminal_access_approved is valid only for tool_policy=full"
            )
        if policy == "full" and not terminal_approved:
            raise ValueError(
                "tool_policy=full requires explicit terminal_access_approved"
            )
        if (
            policy == "full"
            and any(
                bool(getattr(item, "dirty", False))
                and bool(str(getattr(item, "file_path", "") or "").strip())
                for item in (
                    *tuple(request.open_documents or ()),
                    request.unsaved_buffer,
                )
                if item is not None
            )
        ):
            raise ValueError(
                "tool_policy=full is incompatible with dirty Monaco buffers; "
                "save or discard every file-backed dirty tab before granting "
                "terminal access"
            )
        if policy == "full" and cls._validated_project_handoff(request) is not None:
            from .handoff_command_authority import validate_handoff_command_grant
            validate_handoff_command_grant(request)
        return policy
    @classmethod
    def _terminal_tool_enabled(cls, request: CodegenChatRequest) -> bool:
        return cls._validated_tool_policy(request) == "full"
    @staticmethod
    def _pending_action_requests(request: CodegenChatRequest) -> list[dict[str, Any]]:
        if request.action_request_store_path is None:
            return []
        try:
            from ..agent_ide import AgentIdeActionRequestStore

            records = AgentIdeActionRequestStore(
                request.action_request_store_path
            ).list_records(
                statuses=("pending",),
                targets=("user", "ai_agent", "screph"),
                session_id=str(request.session_id or "") or None,
                conversation_id=str(request.conversation_id or "") or None,
            )
        except Exception:
            return []
        return [record.as_dict() for record in records]
    @staticmethod
    def _clip_context_text(text: str, *, limit: int) -> str:
        value = str(text or "")
        if len(value) <= int(limit):
            return value
        return value[: int(limit)] + "\n..."
    @staticmethod
    def _format_attachment_path_for_message(
        path_like: object,
        *,
        workspace_root: Path | None = None,
    ) -> str:
        value = str(path_like or "").strip()
        if not value:
            return ""
        try:
            path = Path(value)
        except Exception:
            return value
        if workspace_root is not None:
            try:
                return path.resolve().relative_to(workspace_root.resolve()).as_posix()
            except Exception:
                pass
        if not path.is_absolute():
            return path.as_posix()
        return str(path)
    @classmethod
    def _format_history_for_message(
        cls,
        history_messages: tuple[CodegenChatHistoryMessage, ...],
    ) -> list[str]:
        filtered = [
            item
            for item in list(history_messages or ())
            if str(item.content or "").strip()
        ]
        if not filtered:
            return []

        selected = filtered[-cls._history_message_limit :]
        dropped = max(0, len(filtered) - len(selected))
        lines: list[str] = []
        if dropped:
            lines.append(f"[older history messages dropped: {dropped}]")

        remaining = cls._history_chars_limit
        for item in selected:
            role = str(item.role or "").strip() or "unknown"
            content = str(item.content or "").strip()
            if len(content) > cls._history_item_chars_limit:
                content = content[: cls._history_item_chars_limit].rstrip()
                content += "\n... [truncated]"
            block = f"{role}:\n{content}"
            if len(block) > remaining:
                if remaining <= 0:
                    lines.append("[history truncated by budget]")
                    break
                block = block[:remaining].rstrip()
                block += "\n... [history budget truncated]"
            lines.append(block)
            remaining -= len(block)
            if remaining <= 0:
                lines.append("[history truncated by budget]")
                break
        return lines
    @classmethod
    def _compose_workspace_message(cls, request: CodegenChatRequest) -> str:
        parts: list[str] = []
        meta_lines: list[str] = []
        if request.workspace_root is not None:
            meta_lines.append(f"workspace_root: {request.workspace_root}")
        elif request.output_dir is not None:
            meta_lines.append(f"workspace_root: {request.output_dir}")
        if request.current_folder:
            meta_lines.append(f"current_folder: {request.current_folder}")

        if request.attachment_paths:
            workspace_root = request.workspace_root or request.output_dir
            meta_lines.append(
                "attachment_paths: "
                + ", ".join(
                    cls._format_attachment_path_for_message(
                        path,
                        workspace_root=workspace_root,
                    )
                    for path in list(request.attachment_paths or ())
                )
            )

        handoff = cls._validated_project_handoff(request) or {}
        if handoff:
            task = handoff.get("task")
            transport = handoff.get("transport")
            if (
                handoff.get("schema") == "screph.agent_handoff.v2"
                and handoff.get("schema_version") == "2.0.0"
                and isinstance(task, dict)
                and isinstance(transport, dict)
            ):
                meta_lines.extend(
                    [
                        "handoff_schema: screph.agent_handoff.v2",
                        f"handoff_task_id: {task.get('task_id') or 'unavailable'}",
                        (
                            "handoff_delivery_id: "
                            f"{transport.get('delivery_id') or 'unavailable'}"
                        ),
                        (
                            "handoff_generation_id: "
                            f"{task.get('generation_id') or 'unavailable'}"
                        ),
                        (
                            "handoff_objective: "
                            f"{task.get('objective') or 'unavailable'}"
                        ),
                    ]
                )

        if meta_lines:
            parts.append("Structured context:\n" + "\n".join(meta_lines))
        tool_policy = cls._validated_tool_policy(request)
        screph_lines: list[str] = [
            f"tool_policy: {tool_policy}",
            "available_tools: screph_workspace, screph_search, screph_context, "
            "task_tracker",
        ]
        if tool_policy in {"edit", "full"}:
            screph_lines.append(
                "workspace_mutation_tool: screph_file"
            )
        else:
            screph_lines.append(
                "workspace_mutation_tool: unavailable"
            )
        if tool_policy == "full":
            screph_lines.append(
                "terminal_tool: screph_command (explicitly approved; command-side "
                "writes are outside the file write policy and rollback journal)"
            )
            screph_lines.append(
                "Run shell commands with screph_command, including builds and tests. "
                "Native exec/unified_exec is intentionally disabled; its absence does "
                "not mean terminal access is unavailable. Each command uses a fresh "
                "PowerShell (Windows) or bash process in cwd and returns stdout, stderr "
                "and exit_code. It does not attach to the user's interactive terminals."
            )
        else:
            screph_lines.append("terminal_tool: unavailable")
            screph_lines.append(
                "This turn permits file tools only. If a shell is needed, explain that "
                "the user can select the chat's files-and-terminal access mode and "
                "approve terminal access before sending a new turn. Do not claim "
                "Screph Code has no terminal support. Do not request access changes for "
                "verified project handoffs; respect this request's captured permissions."
            )
        action_request_available = bool(
            request.action_request_store_path is not None
            and str(request.session_id or "").strip()
            and str(request.conversation_id or "").strip()
        )
        screph_lines.append(
            "action_request_tool: "
            + ("screph_request_action" if action_request_available else "unavailable")
        )
        current_file = request.current_file or request.active_document
        if current_file is not None and getattr(current_file, "file_path", None):
            screph_lines.append(f"active_file: {current_file.file_path}")
        if current_file is not None and getattr(current_file, "language", None):
            screph_lines.append(f"active_language: {current_file.language}")
        open_documents = tuple(request.open_documents or ())
        if open_documents:
            dirty_count = sum(
                1 for item in open_documents if bool(getattr(item, "dirty", False))
            )
            screph_lines.append(f"open_documents: {len(open_documents)}")
            screph_lines.append(f"dirty_open_documents: {dirty_count}")
            for item in open_documents[:12]:
                identity = str(
                    getattr(item, "file_path", None)
                    or getattr(item, "document_id", "")
                )
                screph_lines.append(
                    "open_document: "
                    f"{identity} dirty={str(bool(getattr(item, 'dirty', False))).lower()} "
                    f"active={str(bool(getattr(item, 'active', False))).lower()}"
                )
        selection = request.selection
        if selection is not None:
            selected_text = str(selection.selected_text or "")
            screph_lines.append(f"selection_chars: {len(selected_text)}")
            if selection.start is not None or selection.end is not None:
                screph_lines.append(
                    "selection_range: "
                    f"start={'' if selection.start is None else selection.start}, "
                    f"end={'' if selection.end is None else selection.end}"
                )
        unsaved_buffer = request.unsaved_buffer
        if unsaved_buffer is not None:
            screph_lines.append(
                f"unsaved_buffer_dirty: {str(bool(getattr(unsaved_buffer, 'dirty', False))).lower()}"
            )
            current_text = str(getattr(unsaved_buffer, "current_text", "") or "")
            if current_text:
                screph_lines.append(f"unsaved_buffer_chars: {len(current_text)}")
            unsaved_access_path = str(
                getattr(unsaved_buffer, "workspace_access_path", "") or ""
            ).strip()
            if unsaved_access_path:
                screph_lines.append(
                    f"unsaved_buffer_workspace_path: {unsaved_access_path}"
                )
            if bool(getattr(unsaved_buffer, "dirty", False)):
                screph_lines.append(
                    "dirty_buffer_write_guard: active-file mutations are blocked; "
                    "request save/discard through screph_request_action before editing"
                )
        runtime_debug = request.runtime_debug
        if runtime_debug is not None:
            runtime_state = str(getattr(runtime_debug, "state", "") or "").strip()
            if runtime_state:
                screph_lines.append(f"runtime_state: {runtime_state}")
            runner_id = str(getattr(runtime_debug, "runner_id", "") or "").strip()
            if runner_id:
                screph_lines.append(f"runtime_runner: {runner_id}")
        diagnostics_bundle = request.diagnostics_bundle
        if diagnostics_bundle is not None:
            bundle_name = str(getattr(diagnostics_bundle, "bundle_name", "") or "").strip()
            if bundle_name:
                screph_lines.append(f"diagnostics_bundle: {bundle_name}")
            files = [
                str(item)
                for item in list(getattr(diagnostics_bundle, "files", ()) or ())
                if str(item or "").strip()
            ]
            if files:
                screph_lines.append(
                    "diagnostics_files: " + ", ".join(files[: cls._message_diagnostics_file_limit])
                )
        if request.attachment_contexts:
            screph_lines.append(f"attachments_count: {len(list(request.attachment_contexts or ()))}")
            for item in list(request.attachment_contexts or ())[: cls._message_attachment_preview_limit]:
                line_parts = []
                if getattr(item, "name", None):
                    line_parts.append(f"name={item.name}")
                if getattr(item, "relative_path", None):
                    line_parts.append(f"relative={item.relative_path}")
                if getattr(item, "workspace_access_path", None):
                    line_parts.append(f"workspace_access_path={item.workspace_access_path}")
                if getattr(item, "access_mode", None):
                    line_parts.append(f"access_mode={item.access_mode}")
                if bool(getattr(item, "stale", False)):
                    line_parts.append("stale=true")
                if line_parts:
                    screph_lines.append("attachment: " + ", ".join(line_parts))
        parts.append("Screph context tool:\n" + "\n".join(screph_lines))
        history_lines = cls._format_history_for_message(request.history_messages)
        if history_lines:
            parts.append("History:\n" + "\n\n".join(history_lines))
        parts.append("User task:\n" + str(request.user_message or "").strip())
        return "\n\n".join(parts).strip()
    @staticmethod
    def _persist_turn_observability(
        *,
        request: CodegenChatRequest,
        outcome: str,
        tool_policy: str,
        steps: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        usage: Mapping[str, Any],
        cost: Mapping[str, Any],
        workspace_changes: list[dict[str, Any]],
        recovery: Mapping[str, Any],
    ) -> str:
        if request.persistence_dir is None or not request.conversation_id:
            return ""
        try:
            persist_codegen_turn_artifact(
                persistence_dir=request.persistence_dir,
                conversation_id=request.conversation_id,
                turn_id=request.turn_id,
                outcome=outcome,
                tool_policy=tool_policy,
                steps=steps,
                timeline=timeline,
                usage=usage,
                cost=cost,
                workspace_changes=workspace_changes,
                recovery=recovery,
            )
        except Exception as exc:
            logger.exception("Failed to persist Codegen turn observability")
            return f"{type(exc).__name__}: {exc}"
        return ""
