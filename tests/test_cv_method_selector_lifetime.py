"""CV catalog refresh must not leave items masquerading as Canvas menu actions."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QComboBox, QMenu
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE, populate_single_method_box


def test_replacing_cv_methods_invalidates_old_wrappers_and_preserves_selection(qapp, qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    entries = (("general", "Canny", "Edges"), ("segmentation", "SAM (Fast)", "SAM-Fast"))
    populate_single_method_box(None, combo, "Edges", method_entries=entries)
    for _ in range(20):
        old = tuple(combo.model().item(row) for row in range(combo.count()))
        populate_single_method_box(None, combo, "Edges", method_entries=entries)
        assert all(not isValid(item) for item in old)
        assert combo.currentData(MODE_KEY_ROLE) == "Edges"
        menu = QMenu()
        assert all(isinstance(menu.addAction("Canvas action"), QAction) for _ in range(60))
