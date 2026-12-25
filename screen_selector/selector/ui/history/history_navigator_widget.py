"""Compact top-bar controls for routed Undo/Redo and arbitrary state jumps."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QToolButton,
    QWidget,
)

from screen_selector.selector.application.undo.undo_context_registry import (
    UndoContextRegistry,
)
from screen_selector.selector.application.undo.undo_router import UndoRouter
from ui_common.assets import load_icon

from .history_navigator_model import HistoryNavigatorModel


class HistoryNavigatorWidget(QWidget):
    def __init__(
        self,
        registry: UndoContextRegistry,
        router: UndoRouter,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("selectorHistoryNavigator")
        self._registry = registry
        self._router = router
        self.model = HistoryNavigatorModel(registry, router, parent=self)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(1)
        self.context_label = QLabel(self)
        self.context_label.setObjectName("selectorHistoryContextLabel")
        self.context_label.setMaximumWidth(135)
        self.context_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.NoTextInteraction
        )
        layout.addWidget(self.context_label)

        router.undo_action.setIcon(load_icon("action_undo.svg"))
        router.redo_action.setIcon(load_icon("action_redo.svg"))
        self.undo_button = self._action_button(router.undo_action)
        self.redo_button = self._action_button(router.redo_action)
        layout.addWidget(self.undo_button)
        layout.addWidget(self.redo_button)

        self.history_button = QToolButton(self)
        self.history_button.setObjectName("selectorHistoryStateButton")
        self.history_button.setAutoRaise(True)
        self.history_button.setIcon(load_icon("action_state.svg"))
        self.history_button.setIconSize(QSize(16, 16))
        self.history_button.setFixedSize(22, 22)
        self.history_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self.history_menu = QMenu(self.history_button)
        self.history_menu.aboutToShow.connect(self._rebuild_menu)
        self.history_button.setMenu(self.history_menu)
        layout.addWidget(self.history_button)

        registry.active_context_changed.connect(self._refresh_context)
        registry.active_history_changed.connect(self._refresh_context)
        self._refresh_context()

    def retranslate_ui(self) -> None:
        """Refresh persistent labels and any already-built state menu."""

        menu_was_built = bool(self.history_menu.actions())
        self._refresh_context()
        if menu_was_built:
            self._rebuild_menu()

    def _action_button(self, action) -> QToolButton:
        button = QToolButton(self)
        button.setAutoRaise(True)
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(22, 22)
        return button

    def _refresh_context(self, *_args) -> None:
        adapter = self._registry.active_adapter
        label = (
            QCoreApplication.translate("HistoryNavigatorWidget", "Нет истории")
            if adapter is None
            else adapter.context_label
        )
        self.context_label.setText(label)
        self.context_label.setToolTip(
            QCoreApplication.translate(
                "HistoryNavigatorWidget",
                "Активная история: {label}",
            ).format(label=label)
        )
        self.history_button.setToolTip(
            QCoreApplication.translate(
                "HistoryNavigatorWidget",
                "Перейти к состоянию · {label}",
            ).format(label=label)
        )
        self.history_button.setEnabled(
            adapter is not None and bool(adapter.entries())
        )

    def _rebuild_menu(self) -> None:
        self.model.refresh()
        self.history_menu.clear()
        adapter = self._registry.active_adapter
        if adapter is None:
            empty = self.history_menu.addAction(
                QCoreApplication.translate(
                    "HistoryNavigatorWidget",
                    "Нет активной истории",
                )
            )
            empty.setEnabled(False)
            return
        title = self.history_menu.addAction(adapter.context_label)
        title.setEnabled(False)
        self.history_menu.addSeparator()
        group = QActionGroup(self.history_menu)
        group.setExclusive(True)
        current_id = adapter.current_entry_id()
        # Newest state first; index remains visible to make long histories
        # unambiguous while labels are repeated.
        for row in reversed(range(self.model.rowCount())):
            index = self.model.index(row, 0)
            entry_id = self.model.data(index, self.model.EntryIdRole)
            entry_index = self.model.data(index, self.model.EntryIndexRole)
            label = self.model.data(index, Qt.ItemDataRole.DisplayRole)
            stale_reason = self.model.data(index, self.model.StaleReasonRole)
            action = self.history_menu.addAction(
                f"{entry_index:>3}  {label}"
            )
            action.setCheckable(True)
            action.setChecked(entry_id == current_id)
            action.setEnabled(not stale_reason and entry_id != current_id)
            action.setToolTip(
                stale_reason
                or self.model.data(index, Qt.ItemDataRole.ToolTipRole)
            )
            action.triggered.connect(
                lambda _checked=False, row=row: self.model.move_to_row(row)
            )
            group.addAction(action)
        # QActionGroup must outlive the method while the popup is open.
        self._menu_group = group

