from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog


def test_long_element_name_keeps_geometry_decision_inside_compact_dialog(qtbot):
    dialog = GeometryChangeDialog(element_name="Очень длинное имя элемента " * 30)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.minimumSizeHint().width() < 800
    assert dialog.width() < 800
    assert dialog.commit_button.geometry().width() > 0
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert not dialog.isVisible()
