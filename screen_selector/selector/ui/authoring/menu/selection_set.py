"""Subject menu responsibility: selection_set."""

from __future__ import annotations
from ui_common import notifications
from ui_common.interaction_policy import is_simplified_mode

from PySide6.QtCore import QCoreApplication
from .component import MenuComponent
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox
from screen_selector.selector.ui.context_menu import add_owned_submenu
import logging

logger = logging.getLogger(__name__)


class SelectionSetMenuActions(MenuComponent):
    def __init__(self, context):
        super().__init__(context)

    def _add_selection_set_actions(self, menu: QMenu) -> None:
        canvas = self.context.canvas
        state_getter = getattr(canvas, "selection_set_action_state", None)
        if not callable(state_getter):
            return
        state = state_getter()
        count = int(state.get("count", 0) or 0)
        if count < 1:
            return
        has_conflicts = bool(int(state.get("conflict_count", 0) or 0))
        selection_menu = add_owned_submenu(
            menu,
            QCoreApplication.translate(
                "ElementContextMenuController", "Весь набор ({count})"
            ).format(count=count),
        )
        hide_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Скрыть весь набор"
            )
        )
        hide_action.setEnabled(
            not has_conflicts and int(state.get("hidden_count", 0) or 0) < count
        )
        hide_action.triggered.connect(
            lambda _checked=False: self._set_selection_set_visibility(False)
        )
        show_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Показать весь набор"
            )
        )
        show_action.setEnabled(not has_conflicts and bool(state.get("hidden_count", 0)))
        show_action.triggered.connect(
            lambda _checked=False: self._set_selection_set_visibility(True)
        )
        lock_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Заблокировать весь набор"
            )
        )
        lock_action.setEnabled(
            not has_conflicts and int(state.get("locked_count", 0) or 0) < count
        )
        lock_action.triggered.connect(
            lambda _checked=False: self._set_selection_set_locked(True)
        )
        unlock_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Разблокировать весь набор"
            )
        )
        unlock_action.setEnabled(
            not has_conflicts and bool(state.get("locked_count", 0))
        )
        unlock_action.triggered.connect(
            lambda _checked=False: self._set_selection_set_locked(False)
        )
        selection_menu.addSeparator()
        parent_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Назначить родителя…"
            )
        )
        parent_action.setEnabled(
            not has_conflicts
            and int(state.get("feature_count", 0) or 0) == 0
            and (int(state.get("parent_candidate_count", 0) or 0) > 0)
        )
        parent_action.triggered.connect(
            lambda _checked=False: self._set_selection_set_parent()
        )
        area_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Создать структурную область вокруг набора",
            )
        )
        area_action.setEnabled(
            not has_conflicts and int(state.get("locked_count", 0) or 0) == 0
        )
        area_action.triggered.connect(
            lambda _checked=False: self._create_structural_area_from_selection_set()
        )
        selection_menu.addSeparator()
        delete_action = selection_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Удалить весь набор"
            )
        )
        delete_action.setEnabled(int(state.get("delete_conflict_count", 0) or 0) == 0)
        delete_action.triggered.connect(
            lambda _checked=False: self._delete_selection_set()
        )
        selection_menu.addSeparator()
        clear_action = selection_menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Очистить набор")
        )
        clear_action.triggered.connect(
            lambda _checked=False: self._clear_selection_set()
        )

    def _set_selection_set_visibility(self, visible: bool) -> None:
        canvas = self.context.canvas
        setter = getattr(canvas, "set_selection_set_visibility", None)
        if not callable(setter) or not setter(bool(visible)):
            logger.warning(
                "ElementContextMenuController: SelectionSet visibility unchanged visible=%s",
                visible,
            )
        self.context.refresh_element_tree()

    def _set_selection_set_locked(self, locked: bool) -> None:
        canvas = self.context.canvas
        setter = getattr(canvas, "set_selection_set_locked", None)
        if not callable(setter) or not setter(bool(locked)):
            logger.warning(
                "ElementContextMenuController: SelectionSet lock unchanged locked=%s",
                locked,
            )
        self.context.refresh_element_tree()

    def _delete_selection_set(self) -> None:
        owner = self.context
        canvas = owner.canvas
        state_getter = getattr(canvas, "selection_set_action_state", None)
        deleter = getattr(canvas, "delete_selection_set", None)
        if not callable(state_getter) or not callable(deleter):
            logger.error(
                "ElementContextMenuController: SelectionSet delete API unavailable."
            )
            return
        state = state_getter()
        count = int(state.get("count", 0) or 0)
        if count < 1 or int(state.get("delete_conflict_count", 0) or 0):
            return
        reply = QMessageBox.StandardButton.Yes
        if not is_simplified_mode(getattr(owner.main_window, "settings_manager", None)):
            reply = QMessageBox.question(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удаление набора"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Удалить весь набор ({count}): элементов — {elements}, признаков — {features}?",
                ).format(
                    count=count,
                    elements=int(state.get("element_count", 0) or 0),
                    features=int(state.get("feature_count", 0) or 0),
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            changed = bool(deleter())
        except Exception:
            logger.exception(
                "ElementContextMenuController: atomic SelectionSet delete failed."
            )
            changed = False
        if not changed:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Не удалось удалить набор"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Набор не был изменён. Проверьте блокировки и журнал ошибок.",
                ),
            )
            return
        owner.refresh_element_tree()

    def _set_selection_set_parent(self) -> None:
        owner = self.context
        canvas = owner.canvas
        candidates_getter = getattr(canvas, "selection_set_parent_candidates", None)
        setter = getattr(canvas, "set_selection_set_parent", None)
        if not callable(candidates_getter) or not callable(setter):
            logger.error(
                "ElementContextMenuController: SelectionSet parent API unavailable."
            )
            return
        candidates = tuple(candidates_getter())
        labels = [str(label) for _parent_id, label in candidates]
        if not labels:
            return
        selected_label, accepted = QInputDialog.getItem(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Назначить родителя"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController", "Родитель для всех элементов набора:"
            ),
            labels,
            0,
            False,
        )
        if not accepted or not selected_label:
            return
        parent_by_label = {
            str(label): str(parent_id) for parent_id, label in candidates
        }
        parent_id = parent_by_label.get(str(selected_label), "")
        if not parent_id or not setter(parent_id):
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Не удалось назначить родителя"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Иерархия не изменена. Проверьте циклы и блокировки объектов.",
                ),
            )
            return
        owner.refresh_element_tree()

    def _create_structural_area_from_selection_set(self) -> None:
        owner = self.context
        canvas = owner.canvas
        creator = getattr(canvas, "create_structural_area_from_selection_set", None)
        if not callable(creator):
            logger.error(
                "ElementContextMenuController: SelectionSet area API unavailable."
            )
            return
        try:
            area = creator(padding=8)
        except Exception:
            logger.exception(
                "ElementContextMenuController: atomic SelectionSet area creation failed."
            )
            area = None
        if area is None:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось создать структурную область",
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Проект не изменён. Проверьте блокировки и журнал ошибок.",
                ),
            )
            return
        owner.refresh_element_tree()

    def _clear_selection_set(self) -> None:
        canvas = self.context.canvas
        clearer = getattr(canvas, "clear_selection_set", None)
        if callable(clearer):
            clearer(reason="element_tree_context_menu")
        self.context.refresh_element_tree()
