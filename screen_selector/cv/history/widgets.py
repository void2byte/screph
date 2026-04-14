"""
Виджеты для отображения истории обработки.

Содержит тулбар с кнопками Undo/Redo и выпадающими меню.
"""

from typing import TYPE_CHECKING
from PySide6.QtWidgets import QWidget, QToolButton, QMenu, QHBoxLayout, QSizePolicy
from PySide6.QtCore import Signal, QSize
from PySide6.QtGui import QIcon, QKeySequence, QShortcut

if TYPE_CHECKING:
    from .history import HistoryManager, HistoryState


class HistoryToolbar(QWidget):
    """
    Тулбар с кнопками Undo/Redo.

    Signals:
        undo_requested: Запрос на отмену
        redo_requested: Запрос на повтор
        state_selected: Выбрано состояние по ID (str)
    """

    undo_requested = Signal()
    redo_requested = Signal()
    state_selected = Signal(str)  # state_id

    def __init__(self, history_manager: "HistoryManager", parent=None):
        super().__init__(parent)
        self._manager = history_manager
        self._setup_ui()
        self._connect_signals()
        self._update_buttons()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        # Кнопка Undo
        self.undo_btn = QToolButton()
        self.undo_btn.setText("↩")
        self.undo_btn.setToolTip(self.tr("Отменить (Ctrl+Z)"))
        self.undo_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.undo_btn.setMinimumSize(28, 28)
        self.undo_menu = QMenu(self)
        self.undo_btn.setMenu(self.undo_menu)

        # Кнопка Redo
        self.redo_btn = QToolButton()
        self.redo_btn.setText("↪")
        self.redo_btn.setToolTip(self.tr("Повторить (Ctrl+Y)"))
        self.redo_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.redo_btn.setMinimumSize(28, 28)
        self.redo_menu = QMenu(self)
        self.redo_btn.setMenu(self.redo_menu)

        # Метка количества
        from PySide6.QtWidgets import QLabel

        self.count_label = QLabel()
        self.count_label.setMinimumWidth(40)

        layout.addWidget(self.undo_btn)
        layout.addWidget(self.redo_btn)
        layout.addWidget(self.count_label)
        layout.addStretch()

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _connect_signals(self):
        self.undo_btn.clicked.connect(self.undo_requested)
        self.redo_btn.clicked.connect(self.redo_requested)
        self._manager.history_changed.connect(self._update_buttons)

    def _update_buttons(self):
        """Обновить состояние кнопок."""
        self.undo_btn.setEnabled(self._manager.can_undo())
        self.redo_btn.setEnabled(self._manager.can_redo())

        # Обновить счётчик
        current = self._manager.current_index + 1
        total = self._manager.size
        self.count_label.setText(f"{current}/{total}" if total > 0 else "")

        # Обновить меню Undo
        self.undo_menu.clear()
        for state in self._manager.get_undo_stack()[:10]:
            action = self.undo_menu.addAction(state.display_name)
            action.setData(state.id)
            action.triggered.connect(
                lambda checked, sid=state.id: self.state_selected.emit(sid)
            )

        # Обновить меню Redo
        self.redo_menu.clear()
        for state in self._manager.get_redo_stack()[:10]:
            action = self.redo_menu.addAction(state.display_name)
            action.setData(state.id)
            action.triggered.connect(
                lambda checked, sid=state.id: self.state_selected.emit(sid)
            )

    def setup_shortcuts(self, parent: QWidget):
        """Настроить горячие клавиши."""
        undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, parent)
        undo_shortcut.activated.connect(self.undo_requested)

        redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, parent)
        redo_shortcut.activated.connect(self.redo_requested)
