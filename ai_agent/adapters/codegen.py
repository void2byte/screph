"""Screph Code handoff adapter for the built-in agent."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping
from PySide6.QtCore import QCoreApplication

from optional_features.codegen import create_codegen_backend, list_codegen_instances
from .platform_action_previews import PlatformActionPreviewOwner, file_scope

from ai_agent.contracts import (
    ActionRequest,
    ActionResult,
    ActionSpec,
    ActionStatus,
)


CODEGEN_EXPLAIN_HANDOFF_ACTION = "codegen.explain_handoff"
CODEGEN_PREPARE_CONTEXT_ACTION = "codegen.prepare_context"
CODEGEN_LIST_SESSIONS_ACTION = "codegen.list_sessions"
CODEGEN_OPEN_WORKSPACE_ACTION = "codegen.open_workspace"
CODEGEN_SEND_CONTEXT_ACTION = "codegen.send_context"
CODEGEN_REVIEW_RESULT_ACTION = "codegen.review_result"

logger = logging.getLogger(__name__)


def _workspace_identity_scope(value):
    """Bind the directory, not a snapshot of its mutable child entries."""
    path = Path(value).expanduser().resolve()
    if not path.exists():
        return {"path": str(path), "exists": False}
    info = path.stat()
    return {"path": str(path), "exists": True, "directory": path.is_dir(),
            "device": info.st_dev, "inode": info.st_ino}


def _codegen_file_scope(value):
    # A project context may designate its folder. Explicit project/guide files
    # still retain the shared full metadata/content-hash guard.
    if Path(value).expanduser().is_dir():
        return _workspace_identity_scope(value)
    return file_scope(value)


class CodegenAgentAdapter(PlatformActionPreviewOwner):
    key = "codegen"
    competence = "codegen"

    def __init__(self, *, settings_manager: Any = None) -> None:
        self._init_action_previews()
        self.settings_manager = settings_manager

    def _preview_scope(self, request, spec):
        payload = request.input_payload
        context = payload.get("context") or {}
        paths = [context.get(key) for key in ("project_json_path", "project_json", "guide_path", "preferred_guide_path")]
        paths.append(payload.get("project_path"))
        paths.append(getattr(request.context, "project_path", ""))
        workspaces = [payload.get(key) for key in ("workspace", "workspace_root")]
        workspaces += [context.get(key) for key in ("workspace", "workspace_root", "output_dir")]
        if spec.kind == CODEGEN_OPEN_WORKSPACE_ACTION:
            workspace, error = _resolve_workspace_for_open(request)
            if error is None:
                workspaces.append(workspace)
        elif spec.kind == CODEGEN_SEND_CONTEXT_ACTION:
            resolved, error = _resolve_codegen_handoff(request)
            if error is None:
                workspaces.append(resolved["workspace"])
                paths.extend((resolved["project_json_path"], resolved["guide_path"]))
        settings = {}
        getter = getattr(self.settings_manager, "get_setting", None)
        if callable(getter):
            for key in ("codex_agent.source", "codex_agent.use_desktop_ui", "codex_agent.permission_mode", "codex_agent.account_profile"):
                settings[key] = getter(key)
        return {"settings_owner": id(self.settings_manager), "settings": settings,
                "files": [_codegen_file_scope(path) for path in paths if path],
                "workspaces": [_workspace_identity_scope(path) for path in workspaces if path]}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == CODEGEN_EXPLAIN_HANDOFF_ACTION:
            return self._explain_handoff(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CODEGEN_PREPARE_CONTEXT_ACTION:
            return self._prepare_context(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CODEGEN_LIST_SESSIONS_ACTION:
            return self._list_sessions(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CODEGEN_OPEN_WORKSPACE_ACTION:
            return self._open_workspace(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CODEGEN_SEND_CONTEXT_ACTION:
            resolved, error = _resolve_codegen_handoff(request)
            if error is not None:
                return error
            backend, error = self._resolve_backend(spec)
            if error is not None:
                return error
            assert resolved is not None
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Подготовлен handoff в Screph Code: {project_json_path}",
                    ).format(project_json_path=resolved['project_json_path'])
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "backend_mode": str(getattr(backend, "mode", "codegen") or "codegen"),
                    "backend_display_name": str(
                        getattr(backend, "display_name", "Screph Code") or "Screph Code"
                    ),
                    "context_summary": _preview_summary(resolved),
                    "input_context": dict(resolved["raw_context"]),
                },
                requires_confirmation=True,
            )
        if spec.kind == CODEGEN_REVIEW_RESULT_ACTION:
            return self._review_codegen_result(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == CODEGEN_EXPLAIN_HANDOFF_ACTION:
            return self._explain_handoff(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CODEGEN_PREPARE_CONTEXT_ACTION:
            return self._prepare_context(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CODEGEN_LIST_SESSIONS_ACTION:
            return self._list_sessions(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CODEGEN_OPEN_WORKSPACE_ACTION:
            return self._open_workspace(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CODEGEN_SEND_CONTEXT_ACTION:
            resolved, error = _resolve_codegen_handoff(request)
            if error is not None:
                return error
            backend, error = self._resolve_backend(spec)
            if error is not None:
                return error
            assert resolved is not None
            workspace = resolved["workspace"]
            project_json_path = resolved["project_json_path"]
            guide_path = resolved["guide_path"]
            from ide_interaction.project_handoff_choice import choose_project_file_policy
            project_file_policy = choose_project_file_policy(self.settings_manager)
            if project_file_policy is None:
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.codegen.handoff_cancelled",
                    message=QCoreApplication.translate("CodegenAgentAdapter", "Передача проекта отменена."))
            try:
                opened = bool(backend.open(workspace))
            except Exception as exc:
                logger.exception("agent.codegen.open_failed")
                return _failed(
                    spec,
                    "agent.codegen.open_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть Screph Code: {exc}",
                    ).format(exc=exc),
                    {"workspace": str(workspace) if workspace is not None else ""},
                )
            if not opened:
                logger.error(
                    "agent.codegen.open_failed workspace=%s",
                    workspace,
                )
                return _failed(
                    spec,
                    "agent.codegen.open_failed",
                    QCoreApplication.translate("AgentMessages", "Не удалось открыть Screph Code."),
                    {"workspace": str(workspace) if workspace is not None else ""},
                )
            try:
                request_path = backend.send_context(
                    workspace,
                    project_json_path,
                    guide_path,
                    project_file_policy=project_file_policy,
                )
            except Exception as exc:
                logger.exception("agent.codegen.send_context_failed")
                return _failed(
                    spec,
                    "agent.codegen.send_context_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось передать контекст в Screph Code: {exc}",
                    ).format(exc=exc),
                    _preview_summary(resolved),
                )
            if request_path is None:
                logger.error(
                    "agent.codegen.send_context_failed workspace=%s project=%s",
                    workspace,
                    project_json_path,
                )
                return _failed(
                    spec,
                    "agent.codegen.send_context_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Screph Code не принял подготовленный контекст.",
                    ),
                    _preview_summary(resolved),
                )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate("CodegenAgentAdapter",
                    "Контекст передан в Screph Code. Выполнение внешней задачи этим handoff не подтверждено."),
                output_payload={
                    "adapter_key": self.key,
                    "backend_mode": str(
                        getattr(backend, "mode", "codegen") or "codegen"
                    ),
                    "backend_display_name": str(
                        getattr(backend, "display_name", "Screph Code")
                        or "Screph Code"
                    ),
                    "request_path": str(request_path),
                    "handoff_status": "submitted",
                    "execution_verified": False,
                    "context_summary": _preview_summary(resolved),
                },
            )
        if spec.kind == CODEGEN_REVIEW_RESULT_ACTION:
            return self._review_codegen_result(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or CODEGEN_SEND_CONTEXT_ACTION)
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _resolve_backend(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, ActionResult | None]:
        try:
            backend = create_codegen_backend(settings_manager=self.settings_manager)
        except Exception as exc:
            logger.exception("agent.codegen.backend_create_failed")
            return None, _failed(
                spec,
                "agent.codegen.capability_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Screph Code capability недоступен: {exc}",
                ).format(exc=exc),
            )
        if backend is None:
            logger.error("agent.codegen.capability_missing")
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.codegen.capability_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Screph Code capability недоступен.",
                ),
                details={"adapter_key": self.key},
            )
        is_enabled = getattr(backend, "is_enabled", None)
        if callable(is_enabled):
            try:
                enabled = bool(is_enabled())
            except Exception as exc:
                logger.exception("agent.codegen.backend_status_failed")
                return None, _failed(
                    spec,
                    "agent.codegen.backend_status_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось проверить состояние Screph Code: {exc}",
                    ).format(exc=exc),
                )
            if not enabled:
                logger.error("agent.codegen.backend_disabled")
                return None, ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.codegen.backend_disabled",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Screph Code отключен или недоступен.",
                    ),
                    details={"adapter_key": self.key},
                )
        return backend, None

    def _explain_handoff(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error = _resolve_codegen_handoff(request)
        if error is not None:
            return error
        backend, backend_error = self._resolve_backend(spec)
        capability = _backend_capability_payload(backend, backend_error)
        payload = {
            "adapter_key": self.key,
            "context_summary": _preview_summary(resolved or {}),
            "handoff_explanation": _handoff_explanation(resolved or {}, capability),
            "capability": capability,
            "input_context": dict((resolved or {}).get("raw_context") or {}),
        }
        message = str(payload["handoff_explanation"]["summary"] or "").strip()
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _prepare_context(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error = _resolve_codegen_handoff(request)
        if error is not None:
            return error
        backend, backend_error = self._resolve_backend(spec)
        capability = _backend_capability_payload(backend, backend_error)
        prepared = _prepared_context_payload(resolved or {}, capability)
        message = str(prepared.get("summary") or "").strip()
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=prepared if status is ActionStatus.PREVIEW else {},
            output_payload=prepared if status is ActionStatus.APPLIED else {},
        )

    def _list_sessions(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del request
        try:
            instances = list_codegen_instances(clean_stale=True)
        except Exception as exc:
            logger.exception("agent.codegen.list_sessions_failed")
            return _failed(
                spec,
                "agent.codegen.list_sessions_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось получить список Screph Code sessions: {exc}",
                ).format(exc=exc),
            )
        rows = [_codegen_instance_payload(instance) for instance in instances]
        payload = {
            "adapter_key": self.key,
            "session_count": len(rows),
            "sessions": rows,
        }
        message = QCoreApplication.translate(
            "AgentMessages",
            "Активных Screph Code sessions: {count}.",
        ).format(count=len(rows))
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_workspace(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        workspace, error = _resolve_workspace_for_open(request)
        if error is not None:
            return error
        backend, backend_error = self._resolve_backend(spec)
        if backend_error is not None:
            return backend_error
        assert backend is not None
        payload = {
            "adapter_key": self.key,
            "backend_mode": str(getattr(backend, "mode", "codegen") or "codegen"),
            "backend_display_name": str(
                getattr(backend, "display_name", "Screph Code") or "Screph Code"
            ),
            "workspace": str(workspace),
        }
        if status is ActionStatus.APPLIED:
            try:
                opened = bool(backend.open(workspace))
            except Exception as exc:
                logger.exception("agent.codegen.open_failed workspace=%s", workspace)
                return _failed(
                    spec,
                    "agent.codegen.open_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть Screph Code: {exc}",
                    ).format(exc=exc),
                    payload,
                )
            if not opened:
                logger.error("agent.codegen.open_failed workspace=%s", workspace)
                return _failed(
                    spec,
                    "agent.codegen.open_failed",
                    QCoreApplication.translate("AgentMessages", "Не удалось открыть Screph Code."),
                    payload,
                )
            payload["opened"] = True
        message = QCoreApplication.translate(
            "AgentMessages",
            "Открыть Screph Code workspace: {workspace}",
        ).format(workspace=workspace)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _review_codegen_result(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        review_input = _resolve_codegen_review_payload(request)
        if review_input is None:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.codegen.review_context_missing",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Для review Screph Code результата нужен payload с "
                        "text/details/status или structured result.",
                    )
                ),
                details={
                    "adapter_key": self.key,
                    "requested_payload_keys": sorted(
                        str(key) for key in dict(request.input_payload or {})
                    ),
                },
            )
        review_payload = _build_codegen_review_payload(review_input)
        review_payload["evidence_source"] = "supplied_result_payload"
        review_payload["execution_verified"] = False
        message = QCoreApplication.translate("CodegenAgentAdapter", "Анализ переданного результата: %s") % str(review_payload.get("summary") or "").strip()
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=review_payload if status is ActionStatus.PREVIEW else {},
            output_payload=review_payload if status is ActionStatus.APPLIED else {},
        )


def _resolve_codegen_handoff(
    request: ActionRequest,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    raw_context = payload.get("context")
    if not isinstance(raw_context, Mapping):
        return None, ActionResult.failed(
            kind=request.kind,
            competence="codegen",
            code="agent.codegen.invalid_context",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Для handoff в Screph Code нужен structured context payload.",
            ),
        )
    context_payload = dict(raw_context)
    project_json_text = _first_text(
        context_payload.get("project_json_path"),
        context_payload.get("project_json"),
        getattr(request.context, "project_path", ""),
    )
    if not project_json_text:
        return None, ActionResult.failed(
            kind=request.kind,
            competence="codegen",
            code="agent.codegen.project_path_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Не указан project path для Screph Code handoff.",
            ),
        )
    try:
        project_json_path = Path(project_json_text)
    except Exception:
        return None, ActionResult.failed(
            kind=request.kind,
            competence="codegen",
            code="agent.codegen.project_path_invalid",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Некорректный project path: {project_json_text}",
            ).format(project_json_text=project_json_text),
        )
    workspace = _infer_workspace(
        context_payload,
        project_json_path=project_json_path,
    )
    guide_path_text = _first_text(
        context_payload.get("guide_path"),
        context_payload.get("preferred_guide_path"),
    )
    guide_path = Path(guide_path_text) if guide_path_text else None
    artifact_ref_count = _artifact_ref_count(context_payload)
    return {
        "raw_context": context_payload,
        "project_json_path": project_json_path,
        "workspace": workspace,
        "guide_path": guide_path,
        "message": _first_text(
            context_payload.get("message"),
            payload.get("message"),
        )
        or "",
        "surface": _first_text(
            context_payload.get("surface"),
            getattr(request.context, "source", ""),
        )
        or "",
        "subject_id": _first_text(
            context_payload.get("subject_id"),
            getattr(request.context, "subject_id", ""),
        )
        or "",
        "artifact_ref_count": artifact_ref_count,
    }, None


def _infer_workspace(
    payload: Mapping[str, Any],
    *,
    project_json_path: Path,
) -> Path:
    explicit = _first_text(
        payload.get("workspace"),
        payload.get("workspace_root"),
        payload.get("output_dir"),
    )
    if explicit:
        return Path(explicit)
    if project_json_path.suffix:
        return project_json_path.parent
    return project_json_path


def _artifact_ref_count(payload: Mapping[str, Any]) -> int:
    refs = payload.get("artifact_refs")
    if isinstance(refs, list):
        return len(refs)
    attachments = payload.get("attachment_contexts")
    if isinstance(attachments, list):
        return len(attachments)
    return 0


def _preview_summary(resolved: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "project_json_path": str(resolved.get("project_json_path") or ""),
        "workspace": str(resolved.get("workspace") or ""),
        "guide_path": str(resolved.get("guide_path") or ""),
        "message": str(resolved.get("message") or ""),
        "surface": str(resolved.get("surface") or ""),
        "subject_id": str(resolved.get("subject_id") or ""),
        "artifact_ref_count": int(resolved.get("artifact_ref_count") or 0),
    }


def _backend_capability_payload(
    backend: Any | None,
    error: ActionResult | None,
) -> dict[str, Any]:
    if backend is not None:
        return {
            "available": True,
            "backend_mode": str(getattr(backend, "mode", "codegen") or "codegen"),
            "backend_display_name": str(
                getattr(backend, "display_name", "Screph Code") or "Screph Code"
            ),
            "status_code": "available",
            "status_message": QCoreApplication.translate(
                "AgentMessages",
                "Screph Code capability доступен.",
            ),
        }
    message = str(error.message or QCoreApplication.translate(
        "AgentMessages",
        "Screph Code capability недоступен.",
    )).strip() if error else QCoreApplication.translate(
        "AgentMessages",
        "Screph Code capability недоступен.",
    )
    return {
        "available": False,
        "backend_mode": "codegen",
        "backend_display_name": "Screph Code",
        "status_code": str(error.error_code or "agent.codegen.capability_missing") if error else "agent.codegen.capability_missing",
        "status_message": message,
    }


def _handoff_explanation(
    resolved: Mapping[str, Any],
    capability: Mapping[str, Any],
) -> dict[str, Any]:
    summary = (
        QCoreApplication.translate("AgentMessages", "Подготовлен объяснимый handoff в Screph Code.")
        if bool(capability.get("available"))
        else QCoreApplication.translate(
            "AgentMessages",
            "Контекст подготовлен, но Screph Code сейчас недоступен.",
        )
    )
    steps = [
        QCoreApplication.translate(
            "AgentMessages",
            "Агент использует project_json_path как основную привязку проекта.",
        ),
        QCoreApplication.translate(
            "AgentMessages",
            "Workspace path будет передан как output/workspace root для Screph Code.",
        ),
        QCoreApplication.translate(
            "AgentMessages",
            "Guide path попадет в handoff только если он явно задан.",
        ),
    ]
    artifact_count = int(resolved.get("artifact_ref_count") or 0)
    if artifact_count > 0:
        steps.append(
            QCoreApplication.translate(
                "AgentMessages",
                "В handoff будет учтено metadata-only artifact refs: {artifact_count}.",
            ).format(artifact_count=artifact_count)
        )
    message = str(resolved.get("message") or "").strip()
    if message:
        steps.append(QCoreApplication.translate(
            "AgentMessages",
            "User task text будет передан как message для codegen capability.",
        ))
    steps.append(str(capability.get("status_message") or "").strip())
    return {
        "summary": summary,
        "steps": steps,
    }


def _prepared_context_payload(
    resolved: Mapping[str, Any],
    capability: Mapping[str, Any],
) -> dict[str, Any]:
    raw_context = dict(resolved.get("raw_context") or {})
    normalized_context = {
        "project_json_path": str(resolved.get("project_json_path") or ""),
        "workspace": str(resolved.get("workspace") or ""),
        "guide_path": str(resolved.get("guide_path") or ""),
        "message": str(resolved.get("message") or ""),
        "surface": str(resolved.get("surface") or ""),
        "subject_id": str(resolved.get("subject_id") or ""),
        "artifact_ref_count": int(resolved.get("artifact_ref_count") or 0),
    }
    return {
        "adapter_key": "codegen",
        "summary": (
            QCoreApplication.translate("AgentMessages", "Подготовлен compact Screph Code context.")
            if bool(capability.get("available"))
            else QCoreApplication.translate(
                "AgentMessages",
                "Подготовлен compact context, но Screph Code недоступен.",
            )
        ),
        "context_summary": _preview_summary(resolved),
        "capability": dict(capability),
        "prepared_context": normalized_context,
        "input_context": raw_context,
    }


def _resolve_workspace_for_open(
    request: ActionRequest,
) -> tuple[Path | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    context_payload = payload.get("context") if isinstance(payload.get("context"), Mapping) else {}
    workspace_text = _first_text(
        payload.get("workspace"),
        payload.get("workspace_root"),
        payload.get("project_path"),
        context_payload.get("workspace") if isinstance(context_payload, Mapping) else "",
        context_payload.get("workspace_root") if isinstance(context_payload, Mapping) else "",
        context_payload.get("project_json_path") if isinstance(context_payload, Mapping) else "",
        getattr(request.context, "project_path", ""),
    )
    if not workspace_text:
        return None, ActionResult.failed(
            kind=request.kind,
            competence="codegen",
            code="agent.codegen.workspace_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Для открытия Screph Code нужен явный workspace или project context.",
            ),
        )
    try:
        workspace = Path(workspace_text)
    except Exception:
        return None, ActionResult.failed(
            kind=request.kind,
            competence="codegen",
            code="agent.codegen.workspace_invalid",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Некорректный workspace path: {workspace_text}",
            ).format(workspace_text=workspace_text),
        )
    if workspace.suffix:
        workspace = workspace.parent
    return workspace, None


def _codegen_instance_payload(instance: Any) -> dict[str, Any]:
    return {
        "pid": int(getattr(instance, "pid", 0) or 0),
        "started_at": str(getattr(instance, "started_at", "") or ""),
        "executable": str(getattr(instance, "executable", "") or ""),
        "cwd": str(getattr(instance, "cwd", "") or ""),
        "session_id": str(getattr(instance, "session_id", "") or ""),
    }


def _resolve_codegen_review_payload(
    request: ActionRequest,
) -> dict[str, Any] | None:
    payload = dict(request.input_payload or {})
    result_payload = payload.get("result")
    if isinstance(result_payload, Mapping):
        source = dict(result_payload)
    else:
        source = payload
    if not source:
        return None
    has_text = bool(str(source.get("text") or source.get("answer") or "").strip())
    has_details = bool(
        str(source.get("details") or source.get("details_full") or "").strip()
    )
    has_status = bool(str(source.get("status") or "").strip())
    has_request_path = bool(str(source.get("request_path") or "").strip())
    has_result_id = bool(str(source.get("result_id") or "").strip())
    has_timeline = isinstance(source.get("timeline"), list) and bool(
        source.get("timeline")
    )
    if not any(
        (
            has_text,
            has_details,
            has_status,
            has_request_path,
            has_result_id,
            has_timeline,
        )
    ):
        return None
    return source


def _build_codegen_review_payload(source: Mapping[str, Any]) -> dict[str, Any]:
    status = str(source.get("status") or "").strip().lower()
    text = str(source.get("text") or source.get("answer") or "")
    details = str(source.get("details") or source.get("details_full") or "")
    runtime_backend = str(source.get("runtime_backend") or "").strip()
    request_path = str(source.get("request_path") or "").strip()
    result_id = str(source.get("result_id") or "").strip()
    context_summary = (
        dict(source.get("context_summary"))
        if isinstance(source.get("context_summary"), Mapping)
        else {}
    )
    timeline = (
        [dict(item) for item in list(source.get("timeline") or ()) if isinstance(item, Mapping)]
        if isinstance(source.get("timeline"), list)
        else []
    )
    steps = (
        [dict(item) for item in list(source.get("steps") or ()) if isinstance(item, Mapping)]
        if isinstance(source.get("steps"), list)
        else []
    )
    llm_metrics = (
        dict(source.get("llm_metrics"))
        if isinstance(source.get("llm_metrics"), Mapping)
        else {}
    )
    outcome = _review_outcome(status=status, text=text, details=details)
    code_blocks = text.count("```")
    code_blocks = code_blocks // 2 if code_blocks >= 2 else 0
    signals: list[str] = []
    if runtime_backend:
        signals.append(f"backend={runtime_backend}")
    if request_path:
        signals.append("request_path_recorded")
    if result_id:
        signals.append(f"result_id={result_id}")
    if text.strip():
        signals.append(f"text_chars={len(text)}")
    if details.strip():
        signals.append(f"details_chars={len(details)}")
    if code_blocks:
        signals.append(f"code_blocks={code_blocks}")
    if timeline:
        signals.append(f"timeline_events={len(timeline)}")
    if steps:
        signals.append(f"steps={len(steps)}")
    usage = (
        llm_metrics.get("usage")
        if isinstance(llm_metrics.get("usage"), Mapping)
        else {}
    )
    total_tokens = int(usage.get("total_tokens") or 0) if usage else 0
    if total_tokens > 0:
        signals.append(f"total_tokens={total_tokens}")
    follow_up_hints = _follow_up_hints(
        outcome=outcome,
        text=text,
        details=details,
        context_summary=context_summary,
        request_path=request_path,
    )
    return {
        "adapter_key": "codegen",
        "review": {
            "outcome": outcome,
            "status": status or "",
            "runtime_backend": runtime_backend,
            "has_text": bool(text.strip()),
            "has_details": bool(details.strip()),
            "code_block_count": code_blocks,
            "timeline_event_count": len(timeline),
            "step_count": len(steps),
        },
        "summary": _review_summary(
            outcome=outcome,
            text=text,
            details=details,
        ),
        "signals": signals,
        "follow_up_hints": follow_up_hints,
        "context_summary": context_summary,
        "request_path": request_path,
        "result_id": result_id,
    }


def _review_outcome(*, status: str, text: str, details: str) -> str:
    lowered_text = text.lower()
    lowered_details = details.lower()
    if status in {"failed", "blocked", "cancelled"}:
        return "failure"
    if any(
        marker in lowered_details
        for marker in ("traceback", "error", "failed", "exception")
    ):
        return "failure"
    if any(
        marker in lowered_text
        for marker in ("traceback", "ошибка", "exception", "failed to")
    ):
        return "failure"
    if text.strip():
        return "success"
    return "incomplete"


def _review_summary(
    *,
    outcome: str,
    text: str,
    details: str,
) -> str:
    if outcome == "failure":
        reason = str(details or text).strip()
        reason = reason[:220].strip()
        if reason:
            return QCoreApplication.translate(
                "AgentMessages",
                "Screph Code завершился с признаками ошибки: {reason}",
            ).format(reason=reason)
        return QCoreApplication.translate(
            "AgentMessages",
            "Screph Code завершился с признаками ошибки.",
        )
    if outcome == "success":
        if "```" in text:
            return QCoreApplication.translate(
                "AgentMessages",
                "Screph Code вернул ответ с кодом; стоит проверить предложенные изменения.",
            )
        return QCoreApplication.translate(
            "AgentMessages",
            "Screph Code вернул ответ без явных признаков ошибки.",
        )
    return QCoreApplication.translate(
        "AgentMessages",
        "Screph Code вернул неполный результат; нужен ручной просмотр.",
    )


def _follow_up_hints(
    *,
    outcome: str,
    text: str,
    details: str,
    context_summary: Mapping[str, Any],
    request_path: str,
) -> list[str]:
    hints: list[str] = []
    if outcome == "failure":
        hints.append(QCoreApplication.translate(
            "AgentMessages",
            "Открыть Screph Code и проверить детали последнего запроса.",
        ))
        if request_path:
            hints.append(QCoreApplication.translate(
                "AgentMessages",
                "Сравнить сохраненный request_path с текущим project context.",
            ))
        if str(context_summary.get("artifact_ref_count") or "").strip() not in {"", "0"}:
            hints.append(QCoreApplication.translate(
                "AgentMessages",
                "Проверить, достаточно ли артефактов было передано в handoff.",
            ))
        if details.strip():
            hints.append(QCoreApplication.translate(
                "AgentMessages",
                "Исправить причину ошибки и повторить send_context.",
            ))
        return hints
    if outcome == "success":
        if "```" in text:
            hints.append(QCoreApplication.translate(
                "AgentMessages",
                "Проверить код и применить только нужные изменения в Screph Code.",
            ))
        hints.append(QCoreApplication.translate(
            "AgentMessages",
            "При необходимости передать уточненный контекст повторным handoff.",
        ))
        return hints
    hints.append(QCoreApplication.translate(
        "AgentMessages",
        "Открыть Screph Code и вручную проверить неполный результат.",
    ))
    return hints


def _failed(
    spec: ActionSpec,
    code: str,
    message: str,
    details: Mapping[str, Any] | None = None,
) -> ActionResult:
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code=code,
        message=message,
        details=details,
    )


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""
