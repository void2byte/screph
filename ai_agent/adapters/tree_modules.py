"""Tree-module agent adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

from optional_features.codegen import create_codegen_backend

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner, file_scope
from screph_process.messages import translate

TREE_MODULE_REFRESH_ACTION = "tree_module.refresh"
TREE_MODULE_SEND_TO_CODEGEN_ACTION = "tree_module.send_to_screph_code"
TREE_MODULE_EXPLAIN_FRESHNESS_ACTION = "tree_module.explain_freshness"
TREE_MODULE_SUMMARIZE_CONTEXT_ACTION = "tree_module.summarize_context"
TREE_MODULE_CREATE_AGENT_TASK_ACTION = "tree_module.create_agent_task"
TREE_MODULE_COPY_AGENT_CONTEXT_ACTION = "tree_module.copy_agent_context"
TREE_MODULE_CREATE_ACTION = "tree_module.create"
TREE_MODULE_BULK_REFRESH_ACTION = "tree_module.bulk_refresh_stale"
TREE_MODULE_REMOVE_BINDING_ACTION = "tree_module.remove_registry_binding"

logger = logging.getLogger(__name__)

_REFRESHABLE_FRESHNESS = {
    "stale",
    "missing_file",
    "invalid_json",
    "schema_invalid",
    "write_failed",
}


class TreeModulesAgentAdapter(PlatformActionPreviewOwner):
    key = "tree_modules"
    competence = "tree_modules"

    def __init__(
        self,
        *,
        canvas_controller: Any = None,
        settings_manager: Any = None,
    ) -> None:
        self._init_action_previews()
        self.canvas_controller = canvas_controller
        self.settings_manager = settings_manager

    def _preview_scope(self, request, spec):
        controller = self.canvas_controller
        entries = _tree_module_entries(controller)
        files = []
        for entry in entries:
            for key in ("module_json_ref", "class_file_ref"):
                if entry.get(key):
                    files.append(file_scope(_project_dir(controller) / entry[key]))
        canvas_revision = None
        if hasattr(controller, "elements_cache"):
            from screen_selector.selector.application.element_commands import ElementCommandService
            canvas_revision = ElementCommandService(controller).capture_turn_revision().digest
        return {"canvas": id(controller), "project": file_scope(_project_json_path(controller)),
                "registry": entries, "files": files,
                "revision": canvas_revision}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        controller, error = self._controller_or_error(spec)
        if error is not None:
            return error
        if spec.kind == TREE_MODULE_CREATE_ACTION:
            create_input, input_error = _tree_module_create_input(self.canvas_controller, request, spec)
            if input_error is not None:
                return input_error
            assert create_input is not None
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Подготовлено создание tree module {name} для элемента "
                        "{root_element_id}.",
                    ).format(
                        name=create_input['name'],
                        root_element_id=create_input['root_element_id'],
                    )
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "create_input": create_input,
                    "project_json_path": _project_json_path(controller),
                },
                requires_confirmation=True,
            )
        if spec.kind == TREE_MODULE_BULK_REFRESH_ACTION:
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            entries = [
                dict(entry)
                for entry in list(service.modules_needing_refresh() or [])
                if isinstance(entry, Mapping)
            ]
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=translate(
                    "AgentMessages",
                    "Найдено stale tree modules для обновления: {count}.",
                ).format(count=len(entries)),
                preview_payload={
                    "adapter_key": self.key,
                    "candidate_count": len(entries),
                    "candidates": [
                        _module_context_summary(controller, entry) for entry in entries
                    ],
                    "project_json_path": _project_json_path(controller),
                },
                requires_confirmation=bool(entries),
            )
        entry, error = _resolve_module_entry(controller, request, spec)
        if error is not None:
            return error
        assert controller is not None
        assert entry is not None
        if spec.kind == TREE_MODULE_EXPLAIN_FRESHNESS_ACTION:
            summary = _module_context_summary(controller, entry)
            freshness = str(entry.get("freshness") or "unknown")
            payload = {
                "adapter_key": self.key,
                "context_summary": summary,
                "freshness": _freshness_payload(entry),
                "input_context": dict(entry),
            }
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=_freshness_message(summary, freshness),
                preview_payload=payload,
            )
        if spec.kind == TREE_MODULE_SUMMARIZE_CONTEXT_ACTION:
            summary = _module_context_summary(controller, entry)
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            prompt = str(service.agent_context_prompt(entry) or "").strip()
            payload = {
                "adapter_key": self.key,
                "context_summary": summary,
                "freshness": _freshness_payload(entry),
                "context_prompt": prompt,
                "input_context": dict(entry),
            }
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    "Tree module context summary: "
                    f"{summary.get('module_json_path') or summary.get('module_id')}"
                ),
                preview_payload=payload,
            )
        if spec.kind == TREE_MODULE_REFRESH_ACTION:
            summary = _module_context_summary(controller, entry)
            freshness = str(entry.get("freshness") or "unknown")
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=_refresh_preview_message(summary, freshness),
                preview_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "refreshable": freshness in _REFRESHABLE_FRESHNESS,
                    "input_context": dict(entry),
                },
                requires_confirmation=True,
            )
        if spec.kind == TREE_MODULE_REMOVE_BINDING_ACTION:
            summary = _module_context_summary(controller, entry)
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Подготовлено удаление registry binding tree module {module_id}. "
                        "Файлы модуля останутся на диске.",
                    ).format(module_id=summary.get('module_id'))
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "files_preserved": True,
                    "affected_files": [
                        path
                        for path in (
                            summary.get("module_json_path"),
                            summary.get("class_file_path"),
                        )
                        if path
                    ],
                    "input_context": dict(entry),
                },
                requires_confirmation=True,
            )
        if spec.kind == TREE_MODULE_CREATE_AGENT_TASK_ACTION:
            summary = _module_context_summary(controller, entry)
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            prompt = str(service.agent_context_prompt(entry) or "").strip()
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Подготовлено создание agent_task.md для tree module: "
                        "{module_json_path}",
                    ).format(
                        module_json_path=summary.get('module_json_path') or summary.get('module_id'),
                    )
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "context_prompt": prompt,
                    "input_context": dict(entry),
                },
                requires_confirmation=True,
            )
        if spec.kind == TREE_MODULE_COPY_AGENT_CONTEXT_ACTION:
            summary = _module_context_summary(controller, entry)
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            prompt = str(service.agent_context_prompt(entry) or "").strip()
            if not prompt:
                logger.error(
                    "agent.tree_module.context_prompt_empty module_id=%s",
                    entry.get("module_id"),
                )
                return _failed(
                    spec,
                    "agent.tree_module.context_prompt_empty",
                    translate(
                        "AgentMessages",
                        "Tree module context prompt пуст; копирование отменено.",
                    ),
                    summary,
                )
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Подготовлено копирование agent context для tree module: "
                        "{module_json_path}",
                    ).format(
                        module_json_path=summary.get('module_json_path') or summary.get('module_id'),
                    )
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "context_prompt": prompt,
                    "character_count": len(prompt),
                    "input_context": dict(entry),
                },
                requires_confirmation=True,
            )
        if spec.kind == TREE_MODULE_SEND_TO_CODEGEN_ACTION:
            backend, backend_error = self._resolve_codegen_backend(spec)
            if backend_error is not None:
                return backend_error
            summary = _module_context_summary(controller, entry)
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            capability = _backend_capability_payload(backend)
            prompt = str(service.agent_context_prompt(entry) or "").strip()
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Подготовлен handoff tree module в Screph Code: {module_json_path}",
                    ).format(
                        module_json_path=summary.get('module_json_path') or summary.get('module_id'),
                    )
                ),
                preview_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "capability": capability,
                    "context_prompt": prompt,
                    "input_context": dict(entry),
                },
                requires_confirmation=True,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        controller, error = self._controller_or_error(spec)
        if error is not None:
            return error
        if spec.kind == TREE_MODULE_CREATE_ACTION:
            create_input, input_error = _tree_module_create_input(self.canvas_controller, request, spec)
            if input_error is not None:
                return input_error
            assert create_input is not None
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            result = service.create_or_update_module(**create_input)
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.tree_module.create_failed root_element_id=%s error=%s",
                    create_input["root_element_id"],
                    getattr(result, "error", ""),
                )
                return _failed(
                    spec,
                    "agent.tree_module.create_failed",
                    str(
                        getattr(result, "user_message", "")
                        or translate("AgentMessages", "Не удалось создать tree module.")
                    ),
                    _tree_module_write_details(result),
                )
            registry_entry = getattr(result, "registry_entry", None) or {}
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate("AgentMessages", "Tree module создан."),
                output_payload={
                    "adapter_key": self.key,
                    "context_summary": _module_context_summary(
                        controller, registry_entry
                    ),
                    "write_result": _tree_module_write_details(result),
                },
            )
        if spec.kind == TREE_MODULE_BULK_REFRESH_ACTION:
            service, service_error = self._service_or_error(spec)
            if service_error is not None:
                return service_error
            result = service.update_stale_modules()
            payload = _tree_module_bulk_details(result)
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.tree_module.bulk_refresh_failed updated=%s failed=%s",
                    payload["updated_count"],
                    payload["failed_count"],
                )
                return _failed(
                    spec,
                    "agent.tree_module.bulk_refresh_failed",
                    translate("AgentMessages", "Не все stale tree modules удалось обновить."),
                    payload,
                )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate(
                    "AgentMessages",
                    "Обновлено tree modules: {updated_count}.",
                ).format(updated_count=payload['updated_count']),
                output_payload={"adapter_key": self.key, **payload},
            )
        entry, error = _resolve_module_entry(controller, request, spec)
        if error is not None:
            return error
        assert controller is not None
        assert entry is not None
        service, service_error = self._service_or_error(spec)
        if service_error is not None:
            return service_error
        if spec.kind in {
            TREE_MODULE_EXPLAIN_FRESHNESS_ACTION,
            TREE_MODULE_SUMMARIZE_CONTEXT_ACTION,
        }:
            return self.preview(request, spec)
        if spec.kind == TREE_MODULE_REFRESH_ACTION:
            result = service.create_or_update_module(
                root_element_id=str(entry.get("root_element_id") or ""),
                name=str(
                    entry.get("name")
                    or entry.get("module_slug")
                    or entry.get("module_id")
                    or entry.get("root_element_id")
                    or "Tree module"
                ),
                class_name=str(
                    entry.get("class_name")
                    or entry.get("name")
                    or entry.get("module_id")
                    or "TreeModule"
                ),
                description=str(entry.get("description") or ""),
                asset_mode=str(entry.get("asset_mode") or "refs_only"),
            )
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.tree_module.refresh_failed module_id=%s error=%s",
                    entry.get("module_id"),
                    getattr(result, "error", ""),
                )
                return _failed(
                    spec,
                    "agent.tree_module.refresh_failed",
                    str(
                        getattr(result, "user_message", "")
                        or translate("AgentMessages", "Не удалось обновить tree module.")
                    ),
                    _tree_module_write_details(result),
                )
            summary = _module_context_summary(
                controller,
                getattr(result, "registry_entry", None) or entry,
            )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate("AgentMessages", "Tree module обновлен."),
                output_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "write_result": _tree_module_write_details(result),
                },
            )
        if spec.kind == TREE_MODULE_REMOVE_BINDING_ACTION:
            result = service.remove_binding(str(entry.get("root_element_id") or ""))
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.tree_module.remove_binding_failed module_id=%s error=%s",
                    entry.get("module_id"),
                    getattr(result, "error", ""),
                )
                return _failed(
                    spec,
                    "agent.tree_module.remove_binding_failed",
                    str(
                        getattr(result, "user_message", "")
                        or translate(
                            "AgentMessages",
                            "Не удалось удалить registry binding tree module.",
                        )
                    ),
                    _tree_module_write_details(result),
                )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate(
                    "AgentMessages",
                    "Registry binding tree module удалена; файлы сохранены.",
                ),
                output_payload={
                    "adapter_key": self.key,
                    "removed_binding": _module_context_summary(controller, entry),
                    "files_preserved": True,
                },
            )
        if spec.kind == TREE_MODULE_CREATE_AGENT_TASK_ACTION:
            task_result = service.create_agent_task(
                str(entry.get("root_element_id") or "")
            )
            if not bool(getattr(task_result, "ok", False)):
                logger.error(
                    "agent.tree_module.agent_task_failed module_id=%s error=%s",
                    entry.get("module_id"),
                    getattr(task_result, "error", ""),
                )
                return _failed(
                    spec,
                    "agent.tree_module.agent_task_failed",
                    str(
                        getattr(task_result, "user_message", "")
                        or translate("AgentMessages", "Не удалось подготовить agent_task.md.")
                    ),
                    _tree_module_write_details(task_result),
                )
            summary = _module_context_summary(
                controller,
                getattr(task_result, "registry_entry", None) or entry,
            )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate("AgentMessages", "agent_task.md создан для tree module."),
                output_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "write_result": _tree_module_write_details(task_result),
                },
            )
        if spec.kind == TREE_MODULE_COPY_AGENT_CONTEXT_ACTION:
            prompt = str(
                service.copy_agent_context_prompt(
                    str(entry.get("root_element_id") or "")
                )
                or ""
            ).strip()
            if not prompt:
                logger.error(
                    "agent.tree_module.context_copy_failed module_id=%s",
                    entry.get("module_id"),
                )
                return _failed(
                    spec,
                    "agent.tree_module.context_copy_failed",
                    translate(
                        "AgentMessages",
                        "Не удалось скопировать tree module context в clipboard.",
                    ),
                    _module_context_summary(controller, entry),
                )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate("AgentMessages", "Tree module context скопирован в clipboard."),
                output_payload={
                    "adapter_key": self.key,
                    "context_summary": _module_context_summary(controller, entry),
                    "character_count": len(prompt),
                },
            )
        if spec.kind == TREE_MODULE_SEND_TO_CODEGEN_ACTION:
            from ide_interaction.project_handoff_choice import choose_project_file_policy
            from PySide6.QtCore import QCoreApplication
            project_file_policy = choose_project_file_policy(self.settings_manager)
            if project_file_policy is None:
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.tree_module.handoff_cancelled",
                    message=QCoreApplication.translate("TreeModulesAgentAdapter", "Передача проекта отменена."))
            task_result = service.create_agent_task(str(entry.get("root_element_id") or ""))
            if not bool(getattr(task_result, "ok", False)):
                logger.error(
                    "agent.tree_module.agent_task_failed module_id=%s error=%s",
                    entry.get("module_id"),
                    getattr(task_result, "error", ""),
                )
                return _failed(
                    spec,
                    "agent.tree_module.agent_task_failed",
                    str(
                        getattr(task_result, "user_message", "")
                        or translate("AgentMessages", "Не удалось подготовить agent_task.md.")
                    ),
                    _tree_module_write_details(task_result),
                )
            backend, backend_error = self._resolve_codegen_backend(spec)
            if backend_error is not None:
                return backend_error
            summary = _module_context_summary(
                controller,
                getattr(task_result, "registry_entry", None) or entry,
            )
            workspace = Path(str(summary.get("workspace") or "")).resolve()
            project_json_path = Path(str(summary.get("project_json_path") or "")).resolve()
            guide_path = Path(
                str(getattr(task_result, "agent_task_path", "") or "")
            ).resolve()
            try:
                opened = bool(backend.open(workspace))
            except Exception as exc:
                logger.exception("agent.tree_module.codegen_open_failed")
                return _failed(
                    spec,
                    "agent.tree_module.codegen_open_failed",
                    translate(
                        "AgentMessages",
                        "Не удалось открыть Screph Code: {exc}",
                    ).format(exc=exc),
                    {"workspace": str(workspace)},
                )
            if not opened:
                logger.error(
                    "agent.tree_module.codegen_open_failed workspace=%s",
                    workspace,
                )
                return _failed(
                    spec,
                    "agent.tree_module.codegen_open_failed",
                    translate(
                        "AgentMessages",
                        "Не удалось открыть Screph Code для tree module handoff.",
                    ),
                    {"workspace": str(workspace)},
                )
            try:
                request_path = backend.send_context(
                    workspace,
                    project_json_path,
                    guide_path,
                    project_file_policy=project_file_policy,
                )
            except Exception as exc:
                logger.exception("agent.tree_module.send_context_failed")
                return _failed(
                    spec,
                    "agent.tree_module.send_context_failed",
                    translate(
                        "AgentMessages",
                        "Не удалось передать tree module контекст в Screph Code: {exc}",
                    ).format(exc=exc),
                    {
                        **summary,
                        "agent_task_path": str(guide_path),
                    },
                )
            if request_path is None:
                logger.error(
                    "agent.tree_module.send_context_failed workspace=%s project=%s",
                    workspace,
                    project_json_path,
                )
                return _failed(
                    spec,
                    "agent.tree_module.send_context_failed",
                    translate("AgentMessages", "Screph Code не принял tree module handoff."),
                    {
                        **summary,
                        "agent_task_path": str(guide_path),
                    },
                )
            capability = _backend_capability_payload(backend)
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                message=translate("AgentMessages", "Tree module контекст передан в Screph Code."),
                output_payload={
                    "adapter_key": self.key,
                    "context_summary": summary,
                    "capability": capability,
                    "agent_task_path": str(guide_path),
                    "request_path": str(request_path),
                },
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
        del context
        kind = str(revert_token.get("kind") or TREE_MODULE_SEND_TO_CODEGEN_ACTION)
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _controller_or_error(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, ActionResult | None]:
        controller = self.canvas_controller
        if controller is None:
            logger.error("agent.tree_module.controller_missing")
            return None, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.tree_module.controller_missing",
                message=translate(
                    "AgentMessages",
                    "Контроллер модулей дерева не подключён к агенту.",
                ),
                details={"adapter_key": self.key},
            )
        project_json_path = _project_json_path(controller)
        if not project_json_path:
            logger.error("agent.tree_module.project_not_saved")
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.tree_module.project_not_saved",
                message=(
                    translate(
                        "AgentMessages",
                        "Сначала сохраните основной проект. Tree module handoff работает "
                        "только от canonical project JSON.",
                    )
                ),
                details={"adapter_key": self.key},
            )
        return controller, None

    def _service_or_error(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, ActionResult | None]:
        controller = self.canvas_controller
        if controller is None:
            return self._controller_or_error(spec)
        data_manager = getattr(controller, "data_manager", None)
        main_window = (
            getattr(controller, "main_window_ref", None)
            or getattr(controller, "main_window_logic", None)
            or getattr(controller, "main_window", None)
        )
        if data_manager is None or main_window is None:
            logger.error(
                "agent.tree_module.service_unavailable data_manager=%s main_window=%s",
                type(data_manager).__name__ if data_manager is not None else "",
                type(main_window).__name__ if main_window is not None else "",
            )
            return None, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.tree_module.service_unavailable",
                message=(
                    translate(
                        "AgentMessages",
                        "Не удалось собрать TreeModuleService для agent action. Проверьте "
                        "public controller bindings.",
                    )
                ),
                details={"adapter_key": self.key},
            )
        from screen_selector.selector.application.tree_module_service import (
            TreeModuleService,
        )

        return (
            TreeModuleService(
                main_window=main_window,
                canvas_controller=controller,
                data_manager=data_manager,
            ),
            None,
        )

    def _resolve_codegen_backend(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, ActionResult | None]:
        try:
            backend = create_codegen_backend(settings_manager=self.settings_manager)
        except Exception as exc:
            logger.exception("agent.tree_module.codegen_capability_missing")
            return None, _failed(
                spec,
                "agent.tree_module.codegen_capability_missing",
                translate(
                    "AgentMessages",
                    "Screph Code capability недоступен: {exc}",
                ).format(exc=exc),
            )
        if backend is None:
            logger.error("agent.tree_module.codegen_capability_missing")
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.tree_module.codegen_capability_missing",
                message=translate(
                    "AgentMessages",
                    "Screph Code capability недоступен для tree module handoff.",
                ),
                details={"adapter_key": self.key},
            )
        is_enabled = getattr(backend, "is_enabled", None)
        if callable(is_enabled):
            try:
                enabled = bool(is_enabled())
            except Exception as exc:
                logger.exception("agent.tree_module.codegen_backend_status_failed")
                return None, _failed(
                    spec,
                    "agent.tree_module.codegen_backend_status_failed",
                    translate(
                        "AgentMessages",
                        "Не удалось проверить состояние Screph Code: {exc}",
                    ).format(exc=exc),
                )
            if not enabled:
                logger.error("agent.tree_module.codegen_backend_disabled")
                return None, ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.tree_module.codegen_backend_disabled",
                    message=translate(
                        "AgentMessages",
                        "Screph Code отключен или недоступен для tree module handoff.",
                    ),
                    details={"adapter_key": self.key},
                )
        return backend, None


def _resolve_module_entry(
    controller: Any,
    request: ActionRequest,
    spec: ActionSpec,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    module_id = str(request.input_payload.get("module_id") or "").strip()
    entries = _tree_module_entries(controller)
    for entry in entries:
        if str(entry.get("module_id") or "").strip() == module_id:
            return entry, None
    logger.error(
        "agent.tree_module.module_not_found module_id=%s available=%s",
        module_id,
        [str(entry.get("module_id") or "") for entry in entries],
    )
    return None, ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.tree_module.module_not_found",
        message=translate("AgentMessages", "Tree module не найден в registry текущего проекта."),
        details={"module_id": module_id},
    )


def _tree_module_create_input(
    controller: Any,
    request: ActionRequest,
    spec: ActionSpec,
) -> tuple[dict[str, str] | None, ActionResult | None]:
    payload = request.input_payload
    values = {
        "root_element_id": str(payload.get("root_element_id") or "").strip(),
        "name": str(payload.get("name") or "").strip(),
        "class_name": str(payload.get("class_name") or "").strip(),
        "description": str(payload.get("description") or "").strip(),
        "asset_mode": str(payload.get("asset_mode") or "refs_only").strip(),
    }
    missing = [key for key in ("root_element_id", "name", "class_name") if not values[key]]
    if missing:
        logger.error("agent.tree_module.create_input_missing keys=%s", missing)
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.tree_module.create_input_missing",
            message=translate(
                "AgentMessages",
                "Для создания tree module не хватает обязательных параметров.",
            ),
            details={"missing_keys": missing},
        )
    if values["asset_mode"] not in {"refs_only", "self_contained"}:
        logger.error(
            "agent.tree_module.asset_mode_invalid value=%s", values["asset_mode"]
        )
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.tree_module.asset_mode_invalid",
            message=translate(
                "AgentMessages",
                "asset_mode должен быть refs_only или self_contained.",
            ),
            details={"asset_mode": values["asset_mode"]},
        )
    from screen_selector.selector.application.canvas_object_inventory import ElementCommandError, resolve_object

    try:
        values["root_element_id"] = resolve_object(controller, "element", values["root_element_id"])
    except ElementCommandError as exc:
        from .selector_commands import element_command_refusal
        return None, element_command_refusal(spec, exc)
    return values, None


def _tree_module_entries(controller: Any) -> list[dict[str, Any]]:
    getter = getattr(controller, "tree_modules_for_project", None)
    if callable(getter):
        try:
            return [
                dict(entry)
                for entry in list(getter() or [])
                if isinstance(entry, Mapping)
            ]
        except Exception:
            logger.exception("agent.tree_module.registry_read_failed")
    raw = getattr(controller, "tree_modules_registry", None)
    if isinstance(raw, list):
        return [dict(entry) for entry in raw if isinstance(entry, Mapping)]
    return []


def _project_json_path(controller: Any) -> str:
    return str(getattr(controller, "current_project_file_path", "") or "").strip()


def _project_dir(controller: Any) -> Path:
    project_json_path = _project_json_path(controller)
    if not project_json_path:
        return Path.cwd()
    return Path(project_json_path).resolve().parent


def _module_context_summary(controller: Any, entry: Mapping[str, Any]) -> dict[str, Any]:
    project_dir = _project_dir(controller)
    module_json_ref = str(entry.get("module_json_ref") or "").strip()
    class_file_ref = str(entry.get("class_file_ref") or "").strip()
    module_json_path = (
        str((project_dir / module_json_ref).resolve()) if module_json_ref else ""
    )
    class_file_path = (
        str((project_dir / class_file_ref).resolve()) if class_file_ref else ""
    )
    return {
        "module_id": str(entry.get("module_id") or ""),
        "root_element_id": str(entry.get("root_element_id") or ""),
        "module_slug": str(entry.get("module_slug") or ""),
        "name": str(entry.get("name") or ""),
        "class_name": str(entry.get("class_name") or ""),
        "freshness": str(entry.get("freshness") or ""),
        "asset_mode": str(entry.get("asset_mode") or ""),
        "module_json_ref": module_json_ref,
        "module_json_path": module_json_path,
        "class_file_ref": class_file_ref,
        "class_file_path": class_file_path,
        "project_json_path": _project_json_path(controller),
        "workspace": str(project_dir),
    }


def _tree_module_write_details(result: Any) -> dict[str, Any]:
    return {
        "module_id": str(getattr(result, "module_id", "") or ""),
        "module_slug": str(getattr(result, "module_slug", "") or ""),
        "module_json_path": str(getattr(result, "module_json_path", "") or ""),
        "module_json_ref": str(getattr(result, "module_json_ref", "") or ""),
        "class_file_path": str(getattr(result, "class_file_path", "") or ""),
        "class_file_ref": str(getattr(result, "class_file_ref", "") or ""),
        "agent_task_path": str(getattr(result, "agent_task_path", "") or ""),
        "agent_task_ref": str(getattr(result, "agent_task_ref", "") or ""),
        "request_path": str(getattr(result, "agent_request_path", "") or ""),
        "bridge": str(getattr(result, "agent_bridge", "") or ""),
        "details": dict(getattr(result, "details", {}) or {}),
    }


def _tree_module_bulk_details(result: Any) -> dict[str, Any]:
    return {
        "updated_count": int(getattr(result, "updated_count", 0) or 0),
        "failed_count": int(getattr(result, "failed_count", 0) or 0),
        "skipped_count": int(getattr(result, "skipped_count", 0) or 0),
        "results": [
            _tree_module_write_details(item)
            for item in list(getattr(result, "results", []) or [])
        ],
        "errors": [
            dict(item)
            for item in list(getattr(result, "errors", []) or [])
            if isinstance(item, Mapping)
        ],
    }


def _freshness_payload(entry: Mapping[str, Any]) -> dict[str, Any]:
    freshness = str(entry.get("freshness") or "unknown").strip() or "unknown"
    return {
        "status": freshness,
        "refreshable": freshness in _REFRESHABLE_FRESHNESS,
        "is_fresh": freshness == "fresh",
        "is_orphaned": freshness == "orphaned",
        "diagnostics": list(entry.get("diagnostics") or []),
    }


def _freshness_message(summary: Mapping[str, Any], freshness: str) -> str:
    label = str(summary.get("module_json_path") or summary.get("module_id") or "")
    if freshness == "fresh":
        return f"Tree module fresh: {label}"
    if freshness in _REFRESHABLE_FRESHNESS:
        return translate(
            "AgentMessages",
            "Tree module требует refresh ({freshness}): {label}",
        ).format(freshness=freshness, label=label)
    if freshness == "orphaned":
        return f"Tree module orphaned: {label}"
    return f"Tree module freshness unknown ({freshness}): {label}"


def _refresh_preview_message(summary: Mapping[str, Any], freshness: str) -> str:
    module_json_path = str(summary.get("module_json_path") or summary.get("module_id") or "")
    if freshness in _REFRESHABLE_FRESHNESS:
        return translate(
            "AgentMessages",
            "Подготовлено обновление tree module: {module_json_path}",
        ).format(module_json_path=module_json_path)
    if freshness == "fresh":
        return translate(
            "AgentMessages",
            "Tree module уже fresh, но может быть перегенерирован: {module_json_path}",
        ).format(module_json_path=module_json_path)
    return translate(
        "AgentMessages",
        "Подготовлен refresh tree module: {module_json_path}",
    ).format(module_json_path=module_json_path)


def _backend_capability_payload(backend: Any) -> dict[str, Any]:
    if backend is None:
        return {
            "available": False,
            "backend_mode": "",
            "backend_display_name": "",
        }
    return {
        "available": True,
        "backend_mode": str(getattr(backend, "mode", "codegen") or "codegen"),
        "backend_display_name": str(
            getattr(backend, "display_name", "Screph Code") or "Screph Code"
        ),
    }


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
        details=dict(details or {}),
    )
