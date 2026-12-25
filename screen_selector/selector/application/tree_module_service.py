from __future__ import annotations

import logging
import keyword
import re
import uuid
from pathlib import Path
from typing import Any, Dict

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ide_interaction.code_interaction import CodeInteractionManager

from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
from screen_selector.selector.persistence.tree_module_models import (
    TreeModuleBulkUpdateResult,
    TreeModuleBuildError,
    TreeModuleDefinition,
    TreeModuleWriteResult,
)
from screen_selector.selector.persistence.tree_module_writer import (
    TreeModuleWriter,
    sanitize_module_slug,
)
from screen_selector.selector.application.undo.artifact_project_commands import (
    FileSetProjectCommand,
    record_applied_file_set,
)
from screen_selector.selector.application.undo.canvas_project_state import (
    capture_canvas_project_state,
    restore_canvas_project_state,
)

logger = logging.getLogger(__name__)

REFRESHABLE_FRESHNESS = {
    "stale",
    "missing_file",
    "invalid_json",
    "schema_invalid",
    "write_failed",
}


class TreeModuleService:
    """Application service for project-local tree module exports."""

    def __init__(self, *, main_window, canvas_controller, data_manager) -> None:
        self.main_window = main_window
        self.canvas_controller = canvas_controller
        self.data_manager = data_manager

    def module_for_root(self, root_element_id: str) -> Dict[str, Any] | None:
        root_id = str(root_element_id or "")
        for entry in self._registry():
            if str(entry.get("root_element_id") or "") == root_id:
                return dict(entry)
        return None

    def modules_needing_refresh(self) -> list[Dict[str, Any]]:
        result: list[Dict[str, Any]] = []
        elements = getattr(self.canvas_controller, "elements_map", {})
        for entry in self._registry():
            freshness = str(entry.get("freshness") or "").strip()
            root_id = str(entry.get("root_element_id") or "").strip()
            if freshness not in REFRESHABLE_FRESHNESS:
                continue
            if isinstance(elements, dict) and root_id not in elements:
                continue
            result.append(dict(entry))
        return result

    def update_stale_modules(self) -> TreeModuleBulkUpdateResult:
        entries = self.modules_needing_refresh()
        if not entries:
            return TreeModuleBulkUpdateResult(ok=True)
        results: list[TreeModuleWriteResult] = []
        errors: list[Dict[str, Any]] = []
        updated_count = 0
        failed_count = 0
        for entry in entries:
            root_id = str(entry.get("root_element_id") or "")
            result = self.create_or_update_module(
                root_element_id=root_id,
                name=str(entry.get("name") or entry.get("module_slug") or root_id),
                class_name=str(entry.get("class_name") or entry.get("name") or root_id),
                description=str(entry.get("description") or ""),
                asset_mode=str(entry.get("asset_mode") or "refs_only"),
            )
            results.append(result)
            if result.ok:
                updated_count += 1
            else:
                failed_count += 1
                errors.append(
                    {
                        "root_element_id": root_id,
                        "module_id": str(entry.get("module_id") or ""),
                        "error": result.error,
                        "user_message": result.user_message,
                        "details": dict(result.details or {}),
                    }
                )
        return TreeModuleBulkUpdateResult(
            ok=failed_count == 0,
            updated_count=updated_count,
            failed_count=failed_count,
            skipped_count=0,
            results=results,
            errors=errors,
        )

    def create_or_update_module(
        self,
        *,
        root_element_id: str,
        name: str,
        class_name: str,
        description: str = "",
        asset_mode: str = "refs_only",
    ) -> TreeModuleWriteResult:
        project_path = self._project_json_path()
        if not project_path or not Path(project_path).exists():
            logger.error(
                "TreeModuleService: project must be saved before module export: %s",
                project_path,
            )
            return TreeModuleWriteResult(
                ok=False,
                error="project_not_saved",
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Сначала сохраните основной проект. Модуль должен быть привязан к "
                        "canonical project JSON.",
                    )
                ),
            )
        artifact_root_ref, _artifact_root_path = self.data_manager._get_project_artifact_storage(
            project_path
        )
        history_boundary = self._capture_history_boundary(
            project_path,
            artifact_root_ref=artifact_root_ref,
        )
        root_id = str(root_element_id or "").strip()
        elements = getattr(self.canvas_controller, "elements_map", {})
        element = elements.get(root_id) if isinstance(elements, dict) else None
        if element is None:
            logger.error(
                "TreeModuleService: root element missing for module: %s", root_id
            )
            return TreeModuleWriteResult(
                ok=False,
                error="root_element_missing",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Корневой элемент модуля не найден.",
                ),
            )

        existing = self.module_for_root(root_id) or {}
        module_id = str(existing.get("module_id") or f"module_{uuid.uuid4().hex[:12]}")
        slug = str(existing.get("module_slug") or sanitize_module_slug(name or class_name))
        slug_conflict = self._slug_conflict(slug, root_id=root_id, module_id=module_id)
        if slug_conflict:
            logger.error(
                "TreeModuleService: module slug collision: slug=%s existing=%s",
                slug,
                slug_conflict,
            )
            return TreeModuleWriteResult(
                ok=False,
                module_id=module_id,
                module_slug=slug,
                error="module_slug_collision",
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Папка модуля с таким именем уже привязана к другой ветке. "
                        "Выберите другое имя модуля.",
                    )
                ),
                details={"module_slug": slug, "existing": slug_conflict},
            )
        safe_class_name = self._class_name(class_name or name or module_id)
        definition = TreeModuleDefinition(
            module_id=module_id,
            module_slug=slug,
            name=str(name or getattr(element, "name", "") or root_id),
            class_name=safe_class_name,
            root_element_id=root_id,
            description=str(description or ""),
            asset_mode=str(asset_mode or "refs_only"),
        )
        try:
            capture_context = self.data_manager.get_current_capture_context()
            source_images = capture_context.get("source_images")
            build_result = TreeModuleBuilder().build_from_canvas(
                canvas_controller=self.canvas_controller,
                definition=definition,
                project_json_path=project_path,
                artifact_root_ref=artifact_root_ref,
                coordinate_contract=self.data_manager.build_coordinate_contract(
                    capture_context
                ),
                source_images=source_images if isinstance(source_images, list) else [],
            )
        except TreeModuleBuildError as exc:
            logger.error("Tree module build failed: %s", exc, exc_info=True)
            return TreeModuleWriteResult(
                ok=False,
                module_id=module_id,
                module_slug=slug,
                error=str(exc),
                user_message=exc.user_message,
                details=exc.details,
            )

        write_result = TreeModuleWriter(
            project_json_path=project_path,
            artifact_root_ref=artifact_root_ref,
        ).write(module_slug=slug, payload=build_result.payload)
        if not write_result.ok:
            return write_result

        registry_entry = dict(write_result.registry_entry)
        registry_entry["element_count"] = len(build_result.subtree_element_ids)
        registry_entry["relation_count"] = build_result.internal_relation_count
        registry_entry["boundary_relation_count"] = build_result.boundary_relation_count
        self._upsert_registry_entry(registry_entry)
        self._mark_dirty()
        if not self._save_project(project_path):
            self._restore_history_boundary(history_boundary)
            logger.error(
                "TreeModuleService: module file was written but project registry "
                "could not be saved: %s",
                write_result.module_json_path,
            )
            return TreeModuleWriteResult(
                ok=False,
                module_id=write_result.module_id,
                module_slug=write_result.module_slug,
                module_json_path=write_result.module_json_path,
                module_json_ref=write_result.module_json_ref,
                module_dir_ref=write_result.module_dir_ref,
                class_file_path=write_result.class_file_path,
                class_file_ref=write_result.class_file_ref,
                registry_entry=registry_entry,
                error="registry_save_failed",
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "JSON модуля записан, но привязку в основном проекте не удалось "
                        "сохранить. Повторите обновление модуля.",
                    )
                ),
            )
        self._record_history_boundary(
            history_boundary,
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Экспортировать tree-модуль"),
        )
        return write_result

    def remove_binding(self, root_element_id: str) -> TreeModuleWriteResult:
        root_id = str(root_element_id or "")
        before = self._registry()
        after = [
            entry
            for entry in before
            if str(entry.get("root_element_id") or "") != root_id
        ]
        if len(after) == len(before):
            return TreeModuleWriteResult(
                ok=False,
                error="binding_not_found",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "У выбранного элемента нет модульной привязки.",
                ),
            )
        root_project_path = self._project_json_path()
        history_boundary = self._capture_history_boundary(root_project_path)
        self._set_registry(after)
        self._mark_dirty()
        project_path = root_project_path
        if project_path and self._save_project(project_path):
            self._record_history_boundary(
                history_boundary,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить привязку tree-модуля"),
            )
            return TreeModuleWriteResult(ok=True)
        self._restore_history_boundary(history_boundary)
        logger.error(
            "TreeModuleService: module binding was removed in memory but project "
            "could not be saved: root_element_id=%s",
            root_id,
        )
        return TreeModuleWriteResult(
            ok=False,
            error="registry_save_failed",
            user_message=(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Привязка удалена в текущем сеансе, но основной проект не удалось "
                    "сохранить. Сохраните проект вручную.",
                )
            ),
        )

    def open_module_folder(self, root_element_id: str) -> bool:
        entry = self.module_for_root(root_element_id)
        if not entry:
            return False
        module_dir = str(entry.get("module_dir") or "")
        if module_dir:
            path = self._project_dir() / module_dir
        else:
            path = (self._project_dir() / str(entry.get("module_json_ref") or "")).parent
        if not path.exists():
            logger.error("TreeModuleService: module folder missing: %s", path)
            return False
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))

    def open_project_workspace(self, root_element_id: str | None = None) -> bool:
        if root_element_id is not None and not self.module_for_root(root_element_id):
            logger.error(
                "TreeModuleService: cannot open project workspace; module binding "
                "missing for root=%s",
                root_element_id,
            )
            return False
        project_dir = self._project_dir()
        if not project_dir.exists():
            logger.error("TreeModuleService: project folder missing: %s", project_dir)
            return False
        backend = CodeInteractionManager(
            settings_manager=getattr(self.main_window, "settings_manager", None)
        ).get_backend()
        if backend is None:
            logger.error(
                "TreeModuleService: cannot open project workspace in IDE; "
                "code tool backend is not configured. workspace=%s",
                project_dir,
            )
            return False
        if hasattr(backend, "is_enabled") and not backend.is_enabled():
            logger.error(
                "TreeModuleService: code tool backend is disabled: mode=%s "
                "display_name=%s workspace=%s",
                getattr(backend, "mode", None),
                getattr(backend, "display_name", None),
                project_dir,
            )
            return False
        ok = bool(backend.open(project_dir))
        if not ok:
            logger.error(
                "TreeModuleService: code tool backend failed to open workspace: "
                "mode=%s display_name=%s workspace=%s",
                getattr(backend, "mode", None),
                getattr(backend, "display_name", None),
                project_dir,
            )
        return ok

    def copy_module_json_path(self, root_element_id: str) -> str:
        entry = self.module_for_root(root_element_id)
        if not entry:
            return ""
        path = self._project_dir() / str(entry.get("module_json_ref") or "")
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(str(path))
        return str(path)

    def copy_agent_context_prompt(self, root_element_id: str) -> str:
        entry = self.module_for_root(root_element_id)
        if not entry:
            return ""
        prompt = self.agent_context_prompt(entry)
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(prompt)
        return prompt

    def create_agent_task(self, root_element_id: str) -> TreeModuleWriteResult:
        entry = self.module_for_root(root_element_id)
        if not entry:
            return TreeModuleWriteResult(
                ok=False,
                error="binding_not_found",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "У выбранного элемента нет модульной привязки.",
                ),
            )
        task_path = self._agent_task_path(entry)
        if task_path is None:
            return TreeModuleWriteResult(
                ok=False,
                error="module_path_missing",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось определить папку модуля для agent_task.md.",
                ),
            )
        history_boundary = self._capture_history_boundary(self._project_json_path())
        try:
            task_path.parent.mkdir(parents=True, exist_ok=True)
            raw = self.agent_task_markdown(entry)
            tmp_path = task_path.with_name(f"{task_path.name}.tmp")
            tmp_path.write_text(raw, encoding="utf-8")
            tmp_path.replace(task_path)
        except Exception as exc:
            self._restore_history_boundary(history_boundary)
            logger.error("TreeModuleService: failed to write agent task: %s", exc)
            return TreeModuleWriteResult(
                ok=False,
                error=str(exc),
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось записать agent_task.md.",
                ),
            )
        task_ref = _rel_posix(task_path, self._project_dir())
        registry_entry = dict(entry)
        registry_entry["agent_task_ref"] = task_ref
        self._upsert_registry_entry(registry_entry)
        self._mark_dirty()
        project_path = self._project_json_path()
        if project_path and not self._save_project(project_path):
            self._restore_history_boundary(history_boundary)
            logger.error(
                "TreeModuleService: agent_task.md was written but registry "
                "could not be saved: %s",
                task_path,
            )
            return TreeModuleWriteResult(
                ok=False,
                agent_task_path=str(task_path),
                agent_task_ref=task_ref,
                registry_entry=registry_entry,
                error="registry_save_failed",
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "agent_task.md записан, но привязку в основном проекте не удалось "
                        "сохранить.",
                    )
                ),
            )
        self._record_history_boundary(
            history_boundary,
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Обновить задачу tree-модуля"),
        )
        return TreeModuleWriteResult(
            ok=True,
            agent_task_path=str(task_path),
            agent_task_ref=task_ref,
            registry_entry=registry_entry,
        )

    def send_to_codex_vscode(self, root_element_id: str) -> TreeModuleWriteResult:
        entry = self.module_for_root(root_element_id)
        if not entry:
            return TreeModuleWriteResult(
                ok=False,
                error="binding_not_found",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "У выбранного элемента нет модульной привязки.",
                ),
            )

        from ide_interaction.project_handoff_choice import choose_project_file_policy
        from PySide6.QtWidgets import QWidget
        from PySide6.QtCore import QCoreApplication
        project_file_policy = choose_project_file_policy(
            getattr(self.main_window, "settings_manager", None),
            self.main_window if isinstance(self.main_window, QWidget) else None)
        if project_file_policy is None:
            return TreeModuleWriteResult(ok=False, error="project_handoff_cancelled",
                user_message=QCoreApplication.translate("TreeModuleService", "Передача проекта отменена."))

        task_result = self.create_agent_task(root_element_id)
        if not task_result.ok:
            return task_result

        entry = dict(
            task_result.registry_entry
            or self.module_for_root(root_element_id)
            or {}
        )
        project_json_path = Path(self._project_json_path()).resolve()
        module_json_ref = str(entry.get("module_json_ref") or "").strip()
        module_json_path = (self._project_dir() / module_json_ref).resolve()
        class_file_ref = str(entry.get("class_file_ref") or "").strip()
        class_file_path = (
            (self._project_dir() / class_file_ref).resolve()
            if class_file_ref
            else None
        )
        agent_task_path = Path(task_result.agent_task_path).resolve()

        try:
            from ide_interaction.codex_vscode.tree_module_request import (
                send_tree_module_to_codex_vscode,
            )

            request_path = send_tree_module_to_codex_vscode(
                settings_manager=getattr(self.main_window, "settings_manager", None),
                project_root=self._project_dir(),
                project_json_path=project_json_path,
                module_json_path=module_json_path,
                agent_task_path=agent_task_path,
                class_file_path=class_file_path,
                entry=entry,
                context_prompt=self.agent_context_prompt(entry),
                project_file_policy=project_file_policy,
            )
        except Exception as exc:
            logger.error(
                "TreeModuleService: failed to send module to Codex VS Code: %s",
                exc,
                exc_info=True,
            )
            return TreeModuleWriteResult(
                ok=False,
                agent_task_path=str(agent_task_path),
                agent_task_ref=task_result.agent_task_ref,
                registry_entry=entry,
                error=str(exc),
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось отправить модуль в Codex VS Code.",
                ),
                details={
                    "bridge": "codex_vscode",
                    "workspace": str(self._project_dir()),
                    "module_json_path": str(module_json_path),
                },
            )

        if request_path is None:
            logger.error(
                "TreeModuleService: Codex VS Code did not return request path: "
                "root=%s workspace=%s module=%s",
                root_element_id,
                self._project_dir(),
                module_json_path,
            )
            return TreeModuleWriteResult(
                ok=False,
                agent_task_path=str(agent_task_path),
                agent_task_ref=task_result.agent_task_ref,
                registry_entry=entry,
                error="codex_request_failed",
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Codex VS Code не принял request. Проверьте лог bridge и настройки "
                        "Codex VS Code.",
                    )
                ),
                details={
                    "bridge": "codex_vscode",
                    "workspace": str(self._project_dir()),
                    "module_json_path": str(module_json_path),
                },
            )

        logger.info(
            "TreeModuleService: tree module sent to Codex VS Code: request=%s "
            "workspace=%s module=%s",
            request_path,
            self._project_dir(),
            module_json_path,
        )
        projector = getattr(
            self.main_window,
            "selection_ide_handoff_service",
            None,
        )
        watch_request = getattr(projector, "watch_codex_request", None)
        if callable(watch_request):
            watch_request(
                Path(request_path),
                task_label=QCoreApplication.translate("SelectorMessages", "модуль дерева"),
            )
        return TreeModuleWriteResult(
            ok=True,
            agent_task_path=str(agent_task_path),
            agent_task_ref=task_result.agent_task_ref,
            agent_request_path=str(request_path),
            agent_bridge="codex_vscode",
            registry_entry=entry,
            details={
                "bridge": "codex_vscode",
                "workspace": str(self._project_dir()),
                "module_json_path": str(module_json_path),
            },
        )

    def agent_context_prompt(self, entry: Dict[str, Any]) -> str:
        module_json_path = self._project_dir() / str(entry.get("module_json_ref") or "")
        class_file_ref = str(entry.get("class_file_ref") or "")
        class_file_path = self._project_dir() / class_file_ref if class_file_ref else None
        freshness = str(entry.get("freshness") or "unknown")
        lines = [
            "Работай на уровне всего проекта Screph, не только папки модуля.",
            f"project_root: {self._project_dir()}",
            "Используй компактный Screph tree module как основной контекст ветки.",
            f"module_json: {module_json_path}",
        ]
        if class_file_path is not None:
            lines.append(f"helper_class: {class_file_path}")
        class_name = str(entry.get("class_name") or "")
        if class_name:
            lines.append(f"class_name: {class_name}")
        root_id = str(entry.get("root_element_id") or "")
        if root_id:
            lines.append(f"root_element_id: {root_id}")
        asset_mode = str(entry.get("asset_mode") or "refs_only")
        lines.append(f"asset_mode: {asset_mode}")
        lines.append(f"freshness: {freshness}")
        if freshness != "fresh":
            lines.append(
                "Перед работой обнови модуль из canonical project: текущий export не fresh."
            )
        lines.append(
            "Не редактируй module.json как источник правды; изменения должны идти через canonical project."
        )
        return "\n".join(lines)

    def agent_task_markdown(self, entry: Dict[str, Any]) -> str:
        module_json_path = self._project_dir() / str(entry.get("module_json_ref") or "")
        class_file_ref = str(entry.get("class_file_ref") or "")
        class_file_path = self._project_dir() / class_file_ref if class_file_ref else None
        task_ref = str(entry.get("agent_task_ref") or "")
        lines = [
            "# Screph Agent Task",
            "",
            "## Workspace",
            "",
            f"- Project root: `{self._project_dir()}`",
            "- Open and work from the project root, not from the module folder.",
            "- The agent may inspect dependencies and edit other project modules when needed.",
            "",
            "## Tree Module Context",
            "",
            f"- Module JSON: `{module_json_path}`",
        ]
        if class_file_path is not None:
            lines.append(f"- Helper class: `{class_file_path}`")
        if task_ref:
            lines.append(f"- Task ref: `{task_ref}`")
        lines.extend(
            [
                f"- Root element id: `{entry.get('root_element_id') or ''}`",
                f"- Class name: `{entry.get('class_name') or ''}`",
                f"- Freshness: `{entry.get('freshness') or 'unknown'}`",
                f"- Asset mode: `{entry.get('asset_mode') or 'refs_only'}`",
                "",
                "## Guardrails",
                "",
                "- Treat `module.json` as a derived, read-only context artifact.",
                "- Apply source/project changes through the canonical project or normal source files.",
                "- If freshness is not `fresh`, regenerate the module from Screph before relying on it.",
                "",
                "## Prompt",
                "",
                "Use the tree module as compact context for this branch, but keep the whole project as the working scope.",
                "",
            ]
        )
        return "\n".join(lines)

    def _agent_task_path(self, entry: Dict[str, Any]) -> Path | None:
        module_dir = str(entry.get("module_dir") or "")
        if module_dir:
            return self._project_dir() / module_dir / "agent_task.md"
        module_json_ref = str(entry.get("module_json_ref") or "")
        if module_json_ref:
            return (self._project_dir() / module_json_ref).parent / "agent_task.md"
        return None

    def _project_json_path(self) -> str:
        return str(getattr(self.canvas_controller, "current_project_file_path", "") or "")

    def _project_dir(self) -> Path:
        project_path = self._project_json_path()
        return Path(project_path).resolve().parent if project_path else Path.cwd()

    def _registry(self) -> list[Dict[str, Any]]:
        getter = getattr(self.canvas_controller, "tree_modules_for_project", None)
        if callable(getter):
            return [
                dict(entry)
                for entry in list(getter() or [])
                if isinstance(entry, dict)
            ]
        return [
            dict(entry)
            for entry in list(
                getattr(self.canvas_controller, "tree_modules_registry", []) or []
            )
            if isinstance(entry, dict)
        ]

    def _set_registry(self, entries: list[Dict[str, Any]]) -> None:
        setter = getattr(self.canvas_controller, "set_tree_modules_for_project", None)
        if callable(setter):
            setter(entries)
        else:
            setattr(self.canvas_controller, "tree_modules_registry", list(entries))

    def _upsert_registry_entry(self, entry: Dict[str, Any]) -> None:
        registry = self._registry()
        module_id = str(entry.get("module_id") or "")
        root_id = str(entry.get("root_element_id") or "")
        next_registry = [
            item
            for item in registry
            if str(item.get("module_id") or "") != module_id
            and str(item.get("root_element_id") or "") != root_id
        ]
        next_registry.append(dict(entry))
        self._set_registry(next_registry)

    def _slug_conflict(
        self,
        slug: str,
        *,
        root_id: str,
        module_id: str,
    ) -> Dict[str, Any]:
        normalized_slug = str(slug or "").casefold()
        if not normalized_slug:
            return {}
        for entry in self._registry():
            entry_slug = str(entry.get("module_slug") or "").casefold()
            if entry_slug != normalized_slug:
                continue
            same_root = str(entry.get("root_element_id") or "") == str(root_id or "")
            same_module = str(entry.get("module_id") or "") == str(module_id or "")
            if not same_root and not same_module:
                return dict(entry)
        return {}

    def _mark_dirty(self) -> None:
        if getattr(self.main_window, "project_undo_service", None) is not None:
            return
        marker = getattr(self.main_window, "mark_dirty", None)
        if callable(marker):
            marker()

    def _capture_history_boundary(
        self,
        project_path: str,
        *,
        artifact_root_ref: str | None = None,
    ) -> dict[str, object] | None:
        service = getattr(self.main_window, "project_undo_service", None)
        if service is None or not project_path:
            return None
        if artifact_root_ref is None:
            try:
                artifact_root_ref, _ = self.data_manager._get_project_artifact_storage(
                    project_path
                )
            except Exception:
                artifact_root_ref = ""
        modules_root = (
            Path(project_path).resolve().parent
            / str(artifact_root_ref or "")
            / "modules"
        ).resolve()
        return {
            "service": service,
            "project_path": str(Path(project_path).resolve()),
            "modules_root": modules_root,
            "before_files": self._capture_history_files(
                Path(project_path).resolve(), modules_root
            ),
            "before_state": capture_canvas_project_state(self.canvas_controller),
        }

    @staticmethod
    def _capture_history_files(
        project_path: Path,
        modules_root: Path,
    ) -> dict[Path, bytes | None]:
        files: dict[Path, bytes | None] = {}
        if project_path.exists() and project_path.is_file():
            files[project_path] = project_path.read_bytes()
        else:
            files[project_path] = None
        if modules_root.exists():
            for path in modules_root.rglob("*"):
                if path.is_file():
                    files[path.resolve()] = path.read_bytes()
        return files

    def _restore_history_boundary(self, boundary: dict[str, object] | None) -> None:
        if not boundary:
            return
        current_files = self._capture_history_files(
            Path(str(boundary["project_path"])),
            Path(boundary["modules_root"]),
        )
        target_files = dict(boundary["before_files"])
        for path in current_files:
            target_files.setdefault(path, None)
        FileSetProjectCommand._restore_files(target_files)
        restore_canvas_project_state(
            self.canvas_controller,
            boundary["before_state"],
        )

    def _record_history_boundary(
        self,
        boundary: dict[str, object] | None,
        *,
        label: str,
    ) -> None:
        if not boundary:
            return
        try:
            project_path = Path(str(boundary["project_path"]))
            modules_root = Path(boundary["modules_root"])
            after_files = self._capture_history_files(project_path, modules_root)
            after_state = capture_canvas_project_state(self.canvas_controller)
            result = record_applied_file_set(
                boundary["service"],
                boundary["before_files"],
                after_files,
                label=label,
                restore_state=lambda state: restore_canvas_project_state(
                    self.canvas_controller,
                    state,
                ),
                before_state=boundary["before_state"],
                after_state=after_state,
            )
            if result is not None and not result.ok:
                raise RuntimeError(
                    result.message or "tree module history command failed"
                )
        except Exception:
            self._restore_history_boundary(boundary)
            raise

    def _save_project(self, project_path: str) -> bool:
        project_name = (
            getattr(self.canvas_controller, "current_project_name", None)
            or Path(project_path).stem
        )
        saver = getattr(self.data_manager, "save_annotations", None)
        return bool(callable(saver) and saver(project_path, str(project_name)))

    @staticmethod
    def _class_name(value: str) -> str:
        words = re.findall(r"[A-Za-z0-9]+", str(value or ""))
        candidate = "".join(word[:1].upper() + word[1:] for word in words)
        if not candidate:
            candidate = "TreeModule"
        if candidate[0].isdigit():
            candidate = f"TreeModule{candidate}"
        if keyword.iskeyword(candidate) or candidate in {"None", "True", "False"}:
            candidate = f"{candidate}Module"
        if not candidate.endswith("Module"):
            candidate = f"{candidate}Module"
        return candidate


def _rel_posix(path: Path, base: Path) -> str:
    return path.resolve().relative_to(base.resolve()).as_posix()
