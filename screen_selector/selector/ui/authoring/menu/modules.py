"""Subject menu responsibility: modules."""

from __future__ import annotations
from ui_common import notifications

from PySide6.QtCore import QCoreApplication
from .component import MenuComponent
from PySide6.QtWidgets import QInputDialog, QMenu
from screen_selector.selector.application.tree_module_service import TreeModuleService
from screen_selector.selector.ui.context_menu import add_owned_submenu
import logging

logger = logging.getLogger(__name__)


class ModulesMenuActions(MenuComponent):
    def __init__(self, context, labels):
        super().__init__(context)
        self.labels = labels

    def _add_tree_module_menu(self, menu: QMenu, anchor_id: str) -> None:
        service = self._tree_module_service()
        existing = service.module_for_root(anchor_id) if service else None
        refreshable_count = (
            len(service.modules_needing_refresh()) if service is not None else 0
        )
        module_menu = add_owned_submenu(
            menu, QCoreApplication.translate("ElementContextMenuController", "Модуль")
        )
        create_text = (
            QCoreApplication.translate(
                "ElementContextMenuController", "Обновить модуль"
            )
            if existing
            else QCoreApplication.translate(
                "ElementContextMenuController", "Создать модуль из поддерева..."
            )
        )
        create_action = module_menu.addAction(create_text)
        create_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._create_or_update_tree_module(
                eid
            )
        )
        open_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Открыть папку модуля"
            )
        )
        open_action.setEnabled(bool(existing))
        open_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._open_tree_module_folder(eid)
        )
        copy_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Скопировать путь к module.json"
            )
        )
        copy_action.setEnabled(bool(existing))
        copy_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._copy_tree_module_path(eid)
        )
        agent_context_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Скопировать контекст для агента"
            )
        )
        agent_context_action.setEnabled(bool(existing))
        agent_context_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._copy_tree_module_agent_context(
                eid
            )
        )
        task_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Создать agent_task.md"
            )
        )
        task_action.setEnabled(bool(existing))
        task_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._create_tree_module_agent_task(
                eid
            )
        )
        send_codex_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Отправить в Codex"
            )
        )
        send_codex_action.setEnabled(bool(existing))
        send_codex_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._send_tree_module_to_codex(eid)
        )
        open_workspace_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Открыть проект в IDE"
            )
        )
        open_workspace_action.setEnabled(bool(existing))
        open_workspace_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._open_project_workspace_for_module(
                eid
            )
        )
        delete_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Удалить модульную привязку"
            )
        )
        delete_action.setEnabled(bool(existing))
        delete_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._remove_tree_module_binding(eid)
        )
        module_menu.addSeparator()
        update_stale_action = module_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Обновить устаревшие модули ({count})"
            ).format(count=refreshable_count)
        )
        update_stale_action.setEnabled(refreshable_count > 0)
        update_stale_action.triggered.connect(
            lambda _checked=False: self._update_stale_tree_modules()
        )

    def _tree_module_service(self) -> TreeModuleService | None:
        owner = self.context
        main_window = getattr(owner, "main_window", None)
        canvas = getattr(main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None)
        if main_window is None or canvas is None or data_manager is None:
            logger.error(
                "ElementContextMenuController: tree module service dependencies missing."
            )
            return None
        return TreeModuleService(
            main_window=main_window, canvas_controller=canvas, data_manager=data_manager
        )

    def _create_or_update_tree_module(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модули недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис модулей дерева не подключен. Подробности в логе.",
                ),
            )
            return
        element_label = self.labels._element_menu_label(root_element_id)
        default_name = str(element_label or root_element_id or "tree_module")
        name, ok = QInputDialog.getText(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Модуль поддерева"
            ),
            QCoreApplication.translate("ElementContextMenuController", "Имя модуля:"),
            text=default_name,
        )
        if not ok:
            return
        class_name, ok = QInputDialog.getText(
            owner.view,
            QCoreApplication.translate("ElementContextMenuController", "Класс модуля"),
            QCoreApplication.translate("ElementContextMenuController", "Имя класса:"),
            text=TreeModuleService._class_name(name),
        )
        if not ok:
            return
        asset_modes = ["refs_only", "self_contained"]
        existing = service.module_for_root(root_element_id) or {}
        current_asset_mode = str(existing.get("asset_mode") or "refs_only")
        default_index = (
            asset_modes.index(current_asset_mode)
            if current_asset_mode in asset_modes
            else 0
        )
        asset_mode, ok = QInputDialog.getItem(
            owner.view,
            QCoreApplication.translate("ElementContextMenuController", "Ассеты модуля"),
            QCoreApplication.translate(
                "ElementContextMenuController", "Режим ассетов:"
            ),
            asset_modes,
            default_index,
            False,
        )
        if not ok:
            return
        result = service.create_or_update_module(
            root_element_id=root_element_id,
            name=str(name or default_name),
            class_name=str(class_name or name or default_name),
            asset_mode=str(asset_mode or "refs_only"),
        )
        if not result.ok:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модуль не создан"
                ),
                result.user_message
                or result.error
                or QCoreApplication.translate(
                    "ElementContextMenuController", "Неизвестная ошибка."
                ),
            )
            return
        notifications.information(
            owner.view,
            QCoreApplication.translate("ElementContextMenuController", "Модуль создан"),
            QCoreApplication.translate(
                "ElementContextMenuController", "JSON модуля записан:\n{path}"
            ).format(path=result.module_json_path),
        )
        owner.refresh_element_tree()

    def _open_tree_module_folder(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None or not service.open_module_folder(root_element_id):
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Папка недоступна"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось открыть папку модуля. Подробности в логе.",
                ),
            )

    def _copy_tree_module_path(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        path = service.copy_module_json_path(root_element_id) if service else ""
        if not path:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Путь недоступен"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось скопировать путь к module.json.",
                ),
            )

    def _copy_tree_module_agent_context(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        prompt = service.copy_agent_context_prompt(root_element_id) if service else ""
        if not prompt:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Контекст недоступен"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось скопировать контекст модуля для агента.",
                ),
            )

    def _create_tree_module_agent_task(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модули недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис модулей дерева не подключен. Подробности в логе.",
                ),
            )
            return
        result = service.create_agent_task(root_element_id)
        if not result.ok:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Agent task не создан"
                ),
                result.user_message
                or result.error
                or QCoreApplication.translate(
                    "ElementContextMenuController", "Неизвестная ошибка."
                ),
            )
            return
        notifications.information(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Agent task создан"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController", "Файл записан:\n{path}"
            ).format(path=result.agent_task_path),
        )
        owner.refresh_element_tree()

    def _send_tree_module_to_codex(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модули недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис модулей дерева не подключен. Подробности в логе.",
                ),
            )
            return
        result = service.send_to_codex_vscode(root_element_id)
        if result.error == "project_handoff_cancelled":
            return
        if not result.ok:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Codex request не отправлен"
                ),
                result.user_message
                or result.error
                or QCoreApplication.translate(
                    "ElementContextMenuController", "Неизвестная ошибка."
                ),
            )
            return
        notifications.information(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Задача поставлена в очередь Codex"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Request записан:\n{path}\n\nВ VS Code выполните «Screph: Prepare Next or Retry Task in Codex», проверьте composer и нажмите Send.",
            ).format(path=result.agent_request_path),
        )
        owner.refresh_element_tree()

    def _open_project_workspace_for_module(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None or not service.open_project_workspace(root_element_id):
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Проект недоступен"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось открыть корень проекта. Подробности в логе.",
                ),
            )

    def _remove_tree_module_binding(self, root_element_id: str) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None:
            return
        result = service.remove_binding(root_element_id)
        if not result.ok:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Привязка не найдена"
                ),
                result.user_message
                or result.error
                or QCoreApplication.translate(
                    "ElementContextMenuController", "Не удалось удалить привязку."
                ),
            )
            return
        owner.refresh_element_tree()

    def _update_stale_tree_modules(self) -> None:
        owner = self.context
        service = self._tree_module_service()
        if service is None:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модули недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис модулей дерева не подключен. Подробности в логе.",
                ),
            )
            return
        result = service.update_stale_modules()
        owner.refresh_element_tree()
        if result.ok:
            notifications.information(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Модули обновлены"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController", "Обновлено модулей: {count}"
                ).format(count=result.updated_count),
            )
            return
        first_error = result.errors[0] if result.errors else {}
        notifications.warning(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Часть модулей не обновлена"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Обновлено: {updated}\nОшибок: {failed}\nПервая ошибка: {error}",
            ).format(
                updated=result.updated_count,
                failed=result.failed_count,
                error=first_error.get("user_message")
                or first_error.get("error")
                or QCoreApplication.translate(
                    "ElementContextMenuController", "Неизвестная ошибка."
                ),
            ),
        )
