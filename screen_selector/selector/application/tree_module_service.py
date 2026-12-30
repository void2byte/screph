from __future__ import annotations

import logging
import keyword
import re
import uuid
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ide_interaction.code_interaction import CodeInteractionManager

from screen_selector.selector.persistence.project_cv_store import get_artifact_storage
from screen_selector.selector.persistence.project_package_writer import CanonicalSaveReceipt
from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
from screen_selector.selector.persistence.tree_module_files import TreeModuleFiles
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
from screen_selector.selector.application.undo.artifact_project_commands import record_applied_file_set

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
        results = self._export_modules(entries)
        errors = [
            {
                "root_element_id": entry["root_element_id"],
                "module_id": entry.get("module_id", ""),
                "error": result.error,
                "user_message": result.user_message,
                "details": result.details,
            }
            for entry, result in zip(entries, results, strict=True)
            if not result.ok
        ]
        return TreeModuleBulkUpdateResult(
            ok=not errors,
            updated_count=len(results) - len(errors),
            failed_count=len(errors),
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
        return self._export_modules([{
            "root_element_id": root_element_id,
            "name": name,
            "class_name": class_name,
            "description": description,
            "asset_mode": asset_mode,
        }])[0]

    def _export_modules(self, entries: list[dict]) -> list[TreeModuleWriteResult]:
        if not entries:
            return []
        project_path = self._project_json_path()
        if not project_path or not Path(project_path).is_file():
            return [
                TreeModuleWriteResult(
                    ok=False, error="project_not_saved",
                    user_message=QCoreApplication.translate(
                        "SelectorMessages",
                        "Сначала сохраните основной проект. Модуль должен быть привязан к "
                        "canonical project JSON.",
                    ),
                )
                for _ in entries
            ]
        try:
            receipt = CanonicalSaveReceipt.for_existing_project(Path(project_path))
            artifact_root_ref, _ = get_artifact_storage(project_path)
        except (OSError, ValueError) as exc:
            logger.exception("Cannot open project for module export")
            return [
                TreeModuleWriteResult(
                    ok=False, error=str(exc),
                    user_message=QCoreApplication.translate(
                        "SelectorMessages", "Не удалось сохранить проект.",
                    ),
                ) for _ in entries
            ]
        registry = self._registry()
        project_dir = Path(project_path).resolve().parent
        writes: list[TreeModuleFiles] = []
        results = []
        for entry in entries:
            root_id = str(entry.get("root_element_id") or "")
            files = TreeModuleFiles(project_dir, artifact_root_ref)
            try:
                result = self._write_module(
                    project_path=project_path,
                    files=files,
                    registry=registry,
                    root_element_id=root_id,
                    name=str(entry.get("name") or entry.get("module_slug") or root_id),
                    class_name=str(entry.get("class_name") or entry.get("name") or root_id),
                    description=str(entry.get("description") or ""),
                    asset_mode=str(entry.get("asset_mode") or "refs_only"),
                )
            except Exception as exc:
                logger.exception("Failed to export tree module for %s", root_id)
                result = TreeModuleWriteResult(
                    ok=False, error=str(exc), details={"rollback_conflicts": files.rollback()},
                    user_message=QCoreApplication.translate(
                        "SelectorMessages", "Не удалось записать модуль дерева.",
                    ),
                )
            results.append(result)
            if result.ok:
                writes.append(files)
                registry = self._with_entry(registry, result.registry_entry)
        if writes:
            failure = self._save_registry(
                project_path, registry, writes, receipt=receipt,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Экспортировать tree-модуль"),
            )
            if failure:
                return [self._failed_result(r, failure) if r.ok else r for r in results]
        return results

    def _write_module(
        self,
        *,
        project_path: str,
        files: TreeModuleFiles,
        registry: list[dict],
        root_element_id: str,
        name: str,
        class_name: str,
        description: str,
        asset_mode: str,
    ) -> TreeModuleWriteResult:
        artifact_root_ref = files.artifact_root_ref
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

        bindings = [entry for entry in registry if entry.get("root_element_id") == root_id]
        existing = bindings[0] if bindings else {}
        module_id = str(existing.get("module_id") or f"module_{uuid.uuid4().hex[:12]}")
        if len(bindings) > 1 or any(
            entry.get("module_id") == module_id and entry.get("root_element_id") != root_id
            for entry in registry
        ):
            return TreeModuleWriteResult(
                ok=False, error="module_binding_conflict", module_id=module_id,
                user_message=QCoreApplication.translate(
                    "SelectorMessages", "В реестре модулей повторяется идентификатор модуля или корневого элемента.",
                ),
            )
        slug = sanitize_module_slug(existing.get("module_slug") or name or class_name)
        slug_conflict = self._slug_conflict(registry, slug, root_id)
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
        ).write(module_slug=slug, payload=build_result.payload, files=files)
        if not write_result.ok:
            return write_result

        registry_entry = dict(write_result.registry_entry)
        registry_entry["element_count"] = len(build_result.subtree_element_ids)
        registry_entry["relation_count"] = build_result.internal_relation_count
        registry_entry["boundary_relation_count"] = build_result.boundary_relation_count
        return replace(write_result, registry_entry=registry_entry)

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
        failure = self._save_registry(
            self._project_json_path(), after, [], receipt=CanonicalSaveReceipt(),
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить привязку tree-модуля"),
        )
        return failure or TreeModuleWriteResult(ok=True)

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
        project_path = self._project_json_path()
        module_ref = str(entry.get("module_json_ref") or "")
        if not project_path or not module_ref:
            return TreeModuleWriteResult(
                ok=False,
                error="module_path_missing",
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось определить папку модуля для agent_task.md.",
                ),
            )
        try:
            receipt = CanonicalSaveReceipt.for_existing_project(Path(project_path))
            root_ref, _ = get_artifact_storage(project_path)
            files = TreeModuleFiles(self._project_dir(), root_ref)
            if not module_ref.startswith(f"{root_ref}/modules/") or not module_ref.endswith("/module.json"):
                raise ValueError("Invalid project module reference")
            task_path = (self._project_dir() / module_ref).with_name("agent_task.md")
            task_ref = task_path.relative_to(self._project_dir()).as_posix()
            files.write(task_path, self.agent_task_markdown(entry).encode("utf-8"))
        except Exception as exc:
            logger.exception("TreeModuleService: failed to write agent task")
            return TreeModuleWriteResult(
                ok=False,
                error=str(exc),
                user_message=QCoreApplication.translate(
                    "SelectorMessages", "Не удалось записать agent_task.md.",
                ),
            )
        registry_entry = dict(entry, agent_task_ref=task_ref)
        result = TreeModuleWriteResult(
            ok=True,
            agent_task_path=str(task_path),
            agent_task_ref=task_ref,
            registry_entry=registry_entry,
        )
        failure = self._save_registry(
            project_path, self._with_entry(self._registry(), registry_entry), [files], receipt=receipt,
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Обновить задачу tree-модуля"),
        )
        return self._failed_result(result, failure) if failure else result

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

    def _project_json_path(self) -> str:
        return str(getattr(self.canvas_controller, "current_project_file_path", "") or "")

    def _project_dir(self) -> Path:
        project_path = self._project_json_path()
        return Path(project_path).resolve().parent if project_path else Path.cwd()

    def _registry(self) -> list[Dict[str, Any]]:
        return self.canvas_controller.tree_modules_for_project()

    @staticmethod
    def _with_entry(registry: list[dict], entry: dict) -> list[dict]:
        root_id = entry["root_element_id"]
        return [item for item in registry if item.get("root_element_id") != root_id] + [entry]

    @staticmethod
    def _slug_conflict(registry: list[dict], slug: str, root_id: str) -> dict | None:
        for entry in registry:
            if entry.get("root_element_id") == root_id:
                continue
            folder = Path(entry.get("module_json_ref") or "").parent.name
            if slug in {folder.casefold(), str(entry.get("module_slug") or "").casefold()}:
                return entry
        return None

    @staticmethod
    def _failed_result(
        result: TreeModuleWriteResult, failure: TreeModuleWriteResult,
    ) -> TreeModuleWriteResult:
        return replace(
            result, ok=False, error=failure.error,
            user_message=failure.user_message, details=failure.details,
        )

    def _save_registry(
        self,
        project_path: str,
        after: list[dict],
        writes: list[TreeModuleFiles],
        *,
        receipt: CanonicalSaveReceipt,
        label: str,
    ) -> TreeModuleWriteResult | None:
        before = deepcopy(self._registry())
        history = getattr(self.main_window, "project_undo_service", None)
        generation = history.project_generation if history is not None else None
        saved = False
        try:
            self.canvas_controller.set_tree_modules_for_project(deepcopy(after))
            if project_path:
                project_name = getattr(self.canvas_controller, "current_project_name", None) or Path(project_path).stem
                saved = self.data_manager.save_annotations(
                    project_path, str(project_name), canonical_save=receipt,
                )
        except Exception:
            logger.exception("Failed to save tree module registry")

        same_project = (
            self._project_json_path() == project_path
            and getattr(self.main_window, "project_undo_service", None) is history
            and (history is None or history.project_generation == generation)
        )
        if receipt.published is None:
            conflicts = [str(project_path)] if receipt.conflict else []
            for files in reversed(writes):
                conflicts.extend(files.rollback())
            if same_project and self._registry() == after:
                self.canvas_controller.set_tree_modules_for_project(before)
            else:
                conflicts.append("tree_modules")
            logger.error("Tree module save failed for %s, conflicts: %s", project_path, conflicts)
            return TreeModuleWriteResult(
                ok=False, error="registry_save_failed",
                details={"canonical_written": False, "rollback_conflicts": conflicts},
                user_message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Не удалось сохранить проект. При откате обнаружены изменения. Проверьте файлы модуля и проект.",
                    ) if conflicts else QCoreApplication.translate(
                        "SelectorMessages", "Не удалось сохранить проект.",
                    )
                ),
            )

        # The canonical document can already refer to our files even if a later
        # sidecar or history operation fails. Never compensate a published save.
        if not receipt.package_committed:
            # Changing the canonical hash through Undo would steer recovery
            # toward the previous artifact tree, which may be partly retired.
            return TreeModuleWriteResult(
                ok=False, error="registry_save_failed",
                details={"canonical_written": True, "package_committed": False},
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Файл проекта записан, но сохранение материалов не завершено. Проверьте журнал.",
                ),
            )
        try:
            if not same_project:
                raise RuntimeError("Active project changed during tree module save")
            if history is None:
                self.main_window.mark_dirty()
            else:
                project = Path(project_path).resolve()
                originals = {project: receipt.before}
                outputs = {project: receipt.published}
                for files in writes:
                    originals.update(files.before)
                    outputs.update(files.published)
                recorded = record_applied_file_set(
                    history, originals, outputs, label=label,
                    restore_state=self.canvas_controller.set_tree_modules_for_project,
                    before_state=before, after_state=self._registry(),
                )
                if recorded is not None and not recorded.ok:
                    raise RuntimeError(recorded.message)
        except Exception:
            logger.exception("Failed to record committed tree module save")
            return TreeModuleWriteResult(
                ok=False, error="registry_history_failed",
                details={"canonical_written": True, "save_completed": bool(saved)},
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Файл проекта сохранён, но записать изменение в историю отмены не удалось.",
                ),
            )
        if not saved:
            return TreeModuleWriteResult(
                ok=False, error="registry_save_failed",
                details={"canonical_written": True},
                user_message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Файл проекта записан, но сохранение завершилось с ошибкой. Проверьте журнал.",
                ),
            )
        return None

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
