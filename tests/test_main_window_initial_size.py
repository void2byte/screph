"""Settings shell uses its working minimum and the current screen on first show."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

import gui.main_window as window_module
from settings_modules.settings_manager import SettingsManager


class _AccountWidget(QWidget):
    def __init__(self, parent=None, **_kwargs):
        super().__init__(parent)
        QVBoxLayout(self).addWidget(QLabel("Account settings", self))


@pytest.mark.parametrize("available", [
    QRect(0, 0, 800, 600),
    QRect(-860, 0, 860, 600),
    QRect(100, 50, 1600, 900),
])
def test_initial_settings_window_fits_screen_and_preserves_manual_resize(
    qtbot, monkeypatch, tmp_path, available
):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(window_module.SettingsManager, "instance", lambda: manager)
    monkeypatch.setattr(window_module, "get_optional_feature_registry", lambda: SimpleNamespace(
        account_widget=SimpleNamespace(available=False, cls=_AccountWidget, reason="test")
    ))
    monkeypatch.setattr(window_module.MainWindow, "screen", lambda self: SimpleNamespace(
        availableGeometry=lambda: QRect(available)
    ))
    window = window_module.MainWindow()
    qtbot.addWidget(window)
    try:
        window.show()
        qtbot.waitExposed(window)
        frame = window.frameGeometry()
        working_minimum = window.minimumSizeHint()
        frame_extra = frame.size() - window.size()
        # If content itself needs more space, retain its working minimum and
        # keep the title bar reachable instead of clipping child controls.
        assert frame.width() <= max(available.width(), working_minimum.width() + frame_extra.width())
        assert frame.height() <= max(available.height(), working_minimum.height() + frame_extra.height())
        assert available.contains(frame.topLeft())
        assert window.width() >= working_minimum.width()
        assert window.height() >= working_minimum.height()
        if available.width() >= 860:
            assert available.contains(frame)
        assert window.nav_list.isVisible()
        assert window.search_widget.isVisible()
        assert window.account_page.isVisible()
        # The demonstration help belongs to the whole window, not to the
        # search field: it sits in the menu bar corner with the feedback button.
        help_button = window.connections_help_button
        assert window.menuBar().isAncestorOf(help_button) and help_button.isVisible()
        assert not window.findChild(QWidget, "settings_navigation_panel").isAncestorOf(help_button)
        if available.width() > 900:
            assert window.width() == 900
            assert window.height() == 650

        window.resize(window.size() - window.size() / 10)
        resized = window.size()
        window.hide()
        window.show()
        assert window.size() == resized
    finally:
        window.cleanup()


def test_navigation_column_fits_the_page_names_until_the_user_resizes_it(qtbot):
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtWidgets import QListWidget, QListWidgetItem, QSplitter

    window_class = window_module.MainWindow
    low, high = window_class.NAV_WIDTH_RANGE
    splitter = QSplitter(Qt.Orientation.Horizontal)
    qtbot.addWidget(splitter)
    navigation, content = QListWidget(), QWidget()
    navigation.setIconSize(QSize(24, 24))
    splitter.addWidget(navigation)
    splitter.addWidget(content)
    splitter.resize(900, 400)
    splitter.setSizes([210, 690])
    splitter.show()
    items = []
    for text, page in (("HEADER OF A CATEGORY THAT IS NOT A PAGE AT ALL", None), ("Computer vision", 1), ("Code", 2)):
        item = QListWidgetItem(text)
        navigation.addItem(item)
        items.append((item, page))
    window = SimpleNamespace(
        nav_list=navigation, splitter=splitter, _nav_items=items, _nav_width_chosen=False,
        NAV_WIDTH_RANGE=window_class.NAV_WIDTH_RANGE, NAV_ITEM_CHROME=window_class.NAV_ITEM_CHROME,
    )

    def fitted(name):
        items[1][0].setText(name)
        window_class._fit_navigation_width(window)
        return splitter.sizes()[0]

    def text_width(name):
        return navigation.fontMetrics().horizontalAdvance(name)

    assert fitted("Code") == low  # short names keep the usual width; the header does not count
    medium = "N" * 20
    assert text_width(medium) + 24 + window_class.NAV_ITEM_CHROME < high  # the case below is not capped
    width = fitted(medium)
    assert low < width <= high
    assert width >= text_width(medium) + 24 + window_class.NAV_ITEM_CHROME  # icon, padding and the text
    assert fitted("N" * 200) == high  # never wider than the limit
    assert sum(splitter.sizes()) == 900 - splitter.handleWidth()

    window._nav_width_chosen = True  # the user dragged the handle
    splitter.setSizes([250, 650])
    chosen = splitter.sizes()[0]
    assert fitted("Code") == chosen and fitted(medium) == chosen
