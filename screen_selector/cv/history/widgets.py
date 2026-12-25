"""
Widgets for displaying processing history.

Contains a toolbar with Undo/Redo buttons and drop-down menus.
"""

from ui_common.icons import set_icon_text

from typing import TYPE_CHECKING
from PySide6.QtWidgets import QWidget, QToolButton, QMenu, QHBoxLayout, QSizePolicy
from PySide6.QtCore import Signal, QSize
from PySide6.QtGui import QIcon, QKeySequence, QShortcut

if TYPE_CHECKING:
    from .manager import HistoryManager, HistoryState


class HistoryToolbar(QWidget):
    """
    Toolbar with Undo/Redo buttons.

    Signals:
        undo_requested: Undo request
        redo_requested: Redo request
        state_selected: A state was selected by ID (str)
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

        # Undo button
        self.undo_btn = QToolButton()
        set_icon_text(self.undo_btn, "↩", glyph='undo')
        self.undo_btn.setToolTip(self.tr("Отменить (Ctrl+Z)"))
        self.undo_btn.setAccessibleName(self.undo_btn.toolTip())
        self.undo_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.undo_btn.setMinimumSize(28, 28)
        self.undo_menu = QMenu(self)
        self.undo_btn.setMenu(self.undo_menu)

        # Redo button
        self.redo_btn = QToolButton()
        set_icon_text(self.redo_btn, "↪", glyph='redo')
        self.redo_btn.setToolTip(self.tr("Повторить (Ctrl+Y)"))
        self.redo_btn.setAccessibleName(self.redo_btn.toolTip())
        self.redo_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.redo_btn.setMinimumSize(28, 28)
        self.redo_menu = QMenu(self)
        self.redo_btn.setMenu(self.redo_menu)

        # Count label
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
        """Update the button state."""
        self.undo_btn.setEnabled(self._manager.can_undo())
        self.redo_btn.setEnabled(self._manager.can_redo())

        # Update the counter
        current = self._manager.current_index + 1
        total = self._manager.size
        self.count_label.setText(f"{current}/{total}" if total > 0 else "")
        # An empty counter must not leave a fixed gap in the action row.
        self.count_label.setVisible(total > 0)
        self.count_label.setToolTip(
            self.tr("Состояние {current} из {total} в истории обработки").format(
                current=current, total=total
            )
            if total > 0
            else ""
        )

        # Update the Undo menu
        self.undo_menu.clear()
        for state in self._manager.get_undo_stack()[:10]:
            action = self.undo_menu.addAction(state.display_name)
            action.setData(state.id)
            action.triggered.connect(
                lambda checked, sid=state.id: self.state_selected.emit(sid)
            )

        # Update the Redo menu
        self.redo_menu.clear()
        for state in self._manager.get_redo_stack()[:10]:
            action = self.redo_menu.addAction(state.display_name)
            action.setData(state.id)
            action.triggered.connect(
                lambda checked, sid=state.id: self.state_selected.emit(sid)
            )

    def setup_shortcuts(self, parent: QWidget):
        """Set up hotkeys."""
        undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, parent)
        undo_shortcut.activated.connect(self.undo_requested)

        redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, parent)
        redo_shortcut.activated.connect(self.redo_requested)
