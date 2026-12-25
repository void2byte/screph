from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from PySide6.QtCore import QByteArray

from ..editor_documents import DocumentStore, atomic_write_editor_file
from ..file_runner import CodegenFileRunnerManager
from ..local_state_service import CodegenLocalStateService
from .chat import ChatTranscript
from .edit_history import EditHistory
from .tasks import TaskManager


logger = logging.getLogger(__name__)
PROJECT_STATE_SCHEMA = "screph.codegen.project_state"
PROJECT_STATE_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class CodegenProjectStateSnapshot:
    project_json: Path
    output_dir: Path | None
    chat_messages: tuple[dict[str, Any], ...]
    materials: tuple[dict[str, Any], ...]
    agent_plan: dict[str, Any] | None = None
    agent_steps: tuple[dict[str, Any], ...] = ()
    edit_history: tuple[dict[str, Any], ...] = ()


class CodegenProjectStateStore:
    def resolve_state_file(self, project_json: Path | None) -> Path | None:
        if project_json is None:
            return None
        return project_json.parent / ".screph_codegen_state.json"

    def save(
        self,
        *,
        project_json: Path | None,
        output_dir: Path | None,
        chat_messages: Iterable[Mapping[str, Any]],
        conversation_id: str = "",
        materials: Iterable[Mapping[str, Any]] | None = None,
        agent_plan: Mapping[str, Any] | None = None,
        agent_steps: Iterable[Mapping[str, Any]] = (),
        edit_history: Iterable[Mapping[str, Any]] = (),
    ) -> Path | None:
        state_file = self.resolve_state_file(project_json)
        if state_file is None:
            return None

        try:
            material_rows = [dict(material) for material in (materials or ())]
            existing_scopes = self._load_scopes(state_file)
            scope_id = str(conversation_id or "").strip()
            if scope_id:
                existing_scopes[scope_id] = {
                    "chat_messages": [dict(message) for message in chat_messages or ()],
                    "agent_plan": dict(agent_plan or {}),
                    "agent_steps": [dict(step) for step in agent_steps or ()],
                }
            payload = {
                "schema": PROJECT_STATE_SCHEMA,
                "schema_version": PROJECT_STATE_SCHEMA_VERSION,
                "project_json": str(project_json) if project_json else "",
                "output_dir": str(output_dir) if output_dir else "",
                "materials": material_rows,
                "conversation_scopes": existing_scopes,
                "edit_history": [dict(entry) for entry in edit_history or ()],
            }
            atomic_write_editor_file(
                state_file, json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
            return state_file
        except Exception:
            logger.exception("Failed to save project-local Codegen state")
            return None

    def load(
        self,
        project_json: Path | None,
        *,
        conversation_id: str = "",
    ) -> CodegenProjectStateSnapshot | None:
        state_file = self.resolve_state_file(project_json)
        if state_file is None or not state_file.exists():
            return None

        try:
            payload = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read project-local Codegen state")
            return None

        if project_json is None:
            return None
        if not isinstance(payload, dict):
            logger.warning("Rejected non-object Codegen project state: %s", state_file)
            return None
        if (
            payload.get("schema") != PROJECT_STATE_SCHEMA
            or payload.get("schema_version") != PROJECT_STATE_SCHEMA_VERSION
        ):
            logger.warning("Rejected unsupported Codegen project state: %s", state_file)
            return None

        output_dir_raw = payload.get("output_dir")
        output_dir = Path(output_dir_raw) if output_dir_raw else None

        raw_scopes = payload.get("conversation_scopes")
        scopes = raw_scopes if isinstance(raw_scopes, dict) else {}
        raw_scope = scopes.get(str(conversation_id or "").strip())
        scope = raw_scope if isinstance(raw_scope, dict) else {}
        chat_messages = tuple(
            dict(item)
            for item in list(scope.get("chat_messages") or [])
            if isinstance(item, dict)
        )
        raw_materials = payload.get("materials") if isinstance(payload.get("materials"), list) else []
        materials = tuple(
            dict(item)
            for item in list(raw_materials or [])
            if isinstance(item, dict)
        )
        agent_plan = (
            dict(scope.get("agent_plan") or {})
            if isinstance(scope.get("agent_plan"), dict)
            else {}
        )
        agent_steps = tuple(
            dict(item)
            for item in list(scope.get("agent_steps") or [])
            if isinstance(item, dict)
        )
        edit_history = tuple(
            dict(item)
            for item in list(payload.get("edit_history") or [])
            if isinstance(item, dict)
        )
        return CodegenProjectStateSnapshot(
            project_json=project_json,
            output_dir=output_dir,
            chat_messages=chat_messages,
            materials=materials,
            agent_plan=agent_plan,
            agent_steps=agent_steps,
            edit_history=edit_history,
        )

    def _load_scopes(self, state_file: Path) -> dict[str, dict[str, Any]]:
        if not state_file.is_file():
            return {}
        try:
            payload = json.loads(state_file.read_text(encoding="utf-8"))
            scopes = payload.get("conversation_scopes") if isinstance(payload, dict) else None
            if (
                payload.get("schema") != PROJECT_STATE_SCHEMA
                or payload.get("schema_version") != PROJECT_STATE_SCHEMA_VERSION
                or not isinstance(scopes, dict)
            ):
                return {}
            return {
                str(key): dict(value)
                for key, value in scopes.items()
                if isinstance(key, str) and key and isinstance(value, dict)
            }
        except Exception:
            return {}


@dataclass(frozen=True)
class CodegenWidgetShellServices:
    history: EditHistory
    chat_transcript: ChatTranscript
    task_manager: TaskManager
    document_store: DocumentStore
    file_runner_manager: CodegenFileRunnerManager
    local_state: CodegenLocalStateService
    project_state_store: CodegenProjectStateStore


class CodegenWidgetShellController:
    def __init__(
        self,
        *,
        local_state: CodegenLocalStateService,
        project_state_store: CodegenProjectStateStore,
    ) -> None:
        self.local_state = local_state
        self.project_state_store = project_state_store

    def project_state_file(self, project_json: Path | None) -> Path | None:
        return self.project_state_store.resolve_state_file(project_json)

    @staticmethod
    def _conversation_identity(widget: object):
        history = getattr(widget, "chat_history_controller", None)
        if history is not None and history.identity is not None:
            return history.identity
        from ..agent_core import current_codegen_conversation_identity

        project_json = getattr(widget, "_project_json", None)
        workspace_root = getattr(widget, "_output_dir", None)
        if workspace_root is None and project_json is not None:
            workspace_root = Path(project_json).parent
        backend_combo = getattr(widget, "codegen_chat_backend_combo", None)
        try:
            backend = (
                str(backend_combo.currentData() or "")
                if backend_combo is not None
                else ""
            )
        except Exception:
            backend = ""
        return current_codegen_conversation_identity(
            settings_manager=getattr(widget, "settings_manager", None),
            backend=backend,
            workspace_root=workspace_root,
        )

    def save_project_state(self, widget: object) -> Path | None:
        activity = widget.agent_activity_controller
        identity = self._conversation_identity(widget)
        persisted_materials = widget.materials_controller.persisted_materials()
        return self.project_state_store.save(
            project_json=getattr(widget, "_project_json", None),
            output_dir=getattr(widget, "_output_dir", None),
            chat_messages=list(getattr(getattr(widget, "_chat", None), "messages", []) or []),
            conversation_id=identity.conversation_id,
            materials=persisted_materials,
            agent_plan=activity.plan_snapshot(),
            agent_steps=activity.steps_snapshot(),
            edit_history=list(
                getattr(getattr(widget, "_history", None), "entries", []) or []
            ),
        )

    def load_project_state(self, widget: object) -> bool:
        activity = widget.agent_activity_controller
        identity = self._conversation_identity(widget)
        snapshot = self.project_state_store.load(
            getattr(widget, "_project_json", None),
            conversation_id=identity.conversation_id,
        )
        if snapshot is None:
            activity.restore(agent_plan=None, agent_steps=())
            history = getattr(widget, "_history", None)
            if history is not None:
                history.replace_entries([])
            return False

        chat = getattr(widget, "_chat", None)
        durable_history = getattr(widget, "chat_history_controller", None) is not None
        if chat is not None and not durable_history:
            try:
                chat.clear()
            except Exception:
                logger.exception("Failed to clear Codegen chat transcript")
        view = getattr(widget, "chat_view", None)
        if view is not None and not durable_history:
            try:
                view.clear()
            except Exception:
                logger.exception("Failed to clear Codegen chat view")

        append_chat = getattr(widget, "_append_chat", None)
        for msg in snapshot.chat_messages:
            if durable_history:
                break
            try:
                role = str(msg.get("role") or "").strip()
                content = str(msg.get("content") or "")
                if not role:
                    continue
                if chat is not None:
                    chat.add(role=role, content=content)
                if callable(append_chat):
                    append_chat(role.capitalize(), content)
            except Exception:
                logger.exception("Failed to restore Codegen chat transcript")
                break

        try:
            history = getattr(widget, "_history", None)
            if history is not None:
                history.replace_entries(list(snapshot.edit_history))
            widget.materials_controller.restore(list(snapshot.materials))
            activity.restore(
                agent_plan=snapshot.agent_plan,
                agent_steps=snapshot.agent_steps,
            )
        except Exception:
            logger.exception("Failed to restore Codegen project state")
            return False

        return True

    def restore_ui_state(self, widget: object) -> bool:
        try:
            state = self.local_state.load_widget_ui_state()
            splitter = getattr(widget, "_main_splitter", None)
            if splitter is not None:
                restored = False
                if state.splitter_state is not None:
                    restored = splitter.restoreState(QByteArray(state.splitter_state))
                if state.splitter_sizes:
                    try:
                        splitter.setSizes([int(v) for v in state.splitter_sizes])
                        restored = True
                    except Exception:
                        pass
                if not restored:
                    from .ui_generation_tab import DEFAULT_WORKSPACE_PANEL_SIZES
                    splitter.setSizes(list(DEFAULT_WORKSPACE_PANEL_SIZES))

            return True
        except Exception:
            return False

    def connect_ui_persistence(self, widget: object) -> None:
        splitter = getattr(widget, "_main_splitter", None)
        if splitter is not None:
            try:
                splitter.splitterMoved.connect(lambda *_: self.save_splitter_state(widget))
            except Exception:
                pass
    def save_splitter_state(self, widget: object) -> None:
        splitter = getattr(widget, "_main_splitter", None)
        if splitter is None:
            return
        try:
            self.local_state.save_widget_splitter_state(
                splitter_state=bytes(splitter.saveState()),
                splitter_sizes=splitter.sizes(),
            )
        except Exception:
            return


def build_codegen_widget_shell_services(
    *,
    host: object,
    append_runtime_log: Optional[Callable[[str], None]] = None,
    set_runtime_status: Optional[Callable[[str, str], None]] = None,
    set_runtime_summary: Optional[Callable[[dict[str, object]], None]] = None,
    local_state_service: CodegenLocalStateService | None = None,
    project_state_store: CodegenProjectStateStore | None = None,
) -> CodegenWidgetShellServices:
    return CodegenWidgetShellServices(
        history=EditHistory(),
        chat_transcript=ChatTranscript(),
        task_manager=TaskManager(),
        document_store=DocumentStore(),
        file_runner_manager=CodegenFileRunnerManager(
            parent=host,
            append_runtime_log=append_runtime_log,
            set_status=set_runtime_status,
            set_summary=set_runtime_summary,
        ),
        local_state=local_state_service or CodegenLocalStateService(),
        project_state_store=project_state_store or CodegenProjectStateStore(),
    )


def build_codegen_widget_shell_controller(
    *,
    shell_services: CodegenWidgetShellServices,
) -> CodegenWidgetShellController:
    return CodegenWidgetShellController(
        local_state=shell_services.local_state,
        project_state_store=shell_services.project_state_store,
    )
