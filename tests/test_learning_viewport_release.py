"""The lower panel returns the Canvas its room when the Learning tab is left."""

import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QTabWidget, QWidget

from learning_workspace.workflows import presentation


class _Workspace(QObject):
    """The part of the Learning coordinator the viewport functions read."""

    def __init__(self, window, page):
        super().__init__(window)
        self._main_window = window
        self.learning_page = page
        self._learning_viewport_initialized = False
        self._learning_viewport_grant = None


@pytest.fixture
def shell(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QLabel("Canvas"))
    tabs = QTabWidget()
    tabs.addTab(QWidget(), "Захват")
    page = QWidget()
    tabs.addTab(page, "Датасеты и обучение")
    dock = QDockWidget("Работа с изображениями", window)
    dock.setWidget(tabs)
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    window.capture_dock, window.capture_tabs = dock, tabs
    window.resize(1000, 800)
    window.show()
    qtbot.waitExposed(window)
    window.resizeDocks([dock], [200], Qt.Orientation.Vertical)
    qtbot.waitUntil(lambda: abs(dock.height() - 200) <= 2)
    return window, dock, tabs, _Workspace(window, page)


def _enter_learning(qtbot, dock, tabs, workspace):
    tabs.setCurrentIndex(1)
    qtbot.waitUntil(workspace.learning_page.isVisible)
    presentation.ensure_learning_viewport(workspace)
    qtbot.waitUntil(lambda: dock.height() > 400)
    # The height actually given is read on the next turn of the event loop.
    qtbot.waitUntil(lambda: workspace._learning_viewport_grant[1] == dock.height())


def test_leaving_learning_returns_the_height_it_took(qtbot, shell):
    window, dock, tabs, workspace = shell
    central = window.centralWidget()
    canvas_before = central.height()

    _enter_learning(qtbot, dock, tabs, workspace)
    assert central.height() < canvas_before

    tabs.setCurrentIndex(0)
    presentation.release_learning_viewport(workspace)
    qtbot.waitUntil(lambda: abs(dock.height() - 200) <= 2)

    assert abs(central.height() - canvas_before) <= 2
    # The next visit asks for its working height again.
    assert workspace._learning_viewport_initialized is False
    assert workspace._learning_viewport_grant is None
    _enter_learning(qtbot, dock, tabs, workspace)


def test_a_height_the_user_chose_in_learning_is_kept(qtbot, shell):
    window, dock, tabs, workspace = shell
    _enter_learning(qtbot, dock, tabs, workspace)

    # The user drags the separator: neither the old nor the automatic height.
    window.resizeDocks([dock], [330], Qt.Orientation.Vertical)
    qtbot.waitUntil(lambda: abs(dock.height() - 330) <= 2)
    tabs.setCurrentIndex(0)
    presentation.release_learning_viewport(workspace)
    qtbot.wait(50)

    assert abs(dock.height() - 330) <= 2
    # Learning does not enlarge the panel over the user's choice next time.
    assert workspace._learning_viewport_initialized is True
    presentation.release_learning_viewport(workspace)  # nothing left to undo
    assert abs(dock.height() - 330) <= 2
