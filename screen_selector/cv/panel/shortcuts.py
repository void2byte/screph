from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication


class _ApplyShortcut(QShortcut):
    """A applies the method. It gives way to a widget with its own A, the graph: Qt runs neither of two equal keys."""

    def __init__(self, panel):
        # Outside the panel A dictates a task to the agent.
        super().__init__(QKeySequence("A"), panel, activated=panel.apply,
                         context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QApplication.instance().focusChanged.connect(self._focus_changed)

    def _focus_changed(self, _old, focused):
        own = focused.findChildren(QShortcut, options=Qt.FindChildOption.FindDirectChildrenOnly) if focused else ()
        self.setEnabled(not any(key is not self and key.key() == self.key() for key in own))


def _install_mode_shortcuts(panel):
    keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]
    mode_indices = []
    for i in range(panel.mode_box.count()):
        data = panel.mode_box.itemData(i, Qt.ItemDataRole.UserRole)
        if not data:
            mode_indices.append(i)
    for k, idx in zip(keys, mode_indices):
        QShortcut(
            QKeySequence(k),
            panel,
            activated=lambda index=idx: panel.mode_box.setCurrentIndex(index),
        )


def install_shortcuts(panel):
    _ApplyShortcut(panel)
    QShortcut(QKeySequence("S"), panel, activated=panel.save)
    QShortcut(QKeySequence("E"), panel, activated=panel.add_elements)
    QShortcut(
        QKeySequence("O"), panel, activated=lambda: panel.show_overlay_chk.toggle()
    )
    QShortcut(QKeySequence("C"), panel, activated=panel.clear_overlay)
    QShortcut(QKeySequence("P"), panel, activated=panel.activate_pipette)
    QShortcut(QKeySequence("Return"), panel, activated=panel._accept_hover_segment)
    _install_mode_shortcuts(panel)
