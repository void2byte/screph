from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QToolButton, QWidget

from screen_selector.selector.ui.shell.capture_dock_title_bar import CaptureDockTitleBar


def _dock_window(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    dock = QDockWidget("Работа с изображениями", window)
    dock.setWidget(QWidget(dock))
    dock.setFeatures(
        QDockWidget.DockWidgetFeature.DockWidgetMovable
        | QDockWidget.DockWidgetFeature.DockWidgetFloatable
    )
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    title_bar = CaptureDockTitleBar(dock)
    dock.setTitleBarWidget(title_bar)
    window.show()
    return window, dock, title_bar


def test_timeline_button_requests_visibility_without_hiding_dock(qtbot):
    _window, dock, title_bar = _dock_window(qtbot)
    button = title_bar.findChild(QToolButton, "capture_timeline_visibility_button")
    assert button is not None
    assert button.isChecked()
    assert button.accessibleName() == "Свернуть таймлайн"
    assert button.arrowType() == Qt.ArrowType.UpArrow
    assert not button.text()

    requests = []
    title_bar.timeline_visibility_changed.connect(requests.append)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert requests == [False]
    assert not title_bar.timeline_visible()
    assert button.accessibleName() == "Развернуть таймлайн"
    assert button.arrowType() == Qt.ArrowType.DownArrow
    assert dock.isVisible()
    assert dock.widget().isVisible()

    title_bar.set_timeline_visible(True)
    assert title_bar.timeline_visible()
    assert button.arrowType() == Qt.ArrowType.UpArrow
    assert requests == [False]


def test_float_button_follows_dock_features_and_state(qtbot):
    _window, dock, title_bar = _dock_window(qtbot)
    button = title_bar.findChild(QToolButton, "capture_dock_float_button")
    assert button is not None
    assert button.isVisible()
    assert button.accessibleName() == "Открепить панель"

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert dock.isFloating()
    assert button.accessibleName() == "Закрепить панель"
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert not dock.isFloating()

    dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
    assert not button.isVisible()
    dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetFloatable)
    assert button.isVisible()


def test_title_and_accessibility_refresh(qtbot):
    _window, dock, title_bar = _dock_window(qtbot)
    label = title_bar.findChild(QLabel, "capture_dock_title")
    assert label is not None
    dock.setWindowTitle("Новая панель")
    assert label.text() == "Новая панель"

    title_bar.set_timeline_visible(False)
    title_bar.changeEvent(QEvent(QEvent.Type.LanguageChange))
    button = title_bar.findChild(QToolButton, "capture_timeline_visibility_button")
    assert button is not None
    assert not button.text()
    assert button.toolTip() == "Развернуть таймлайн"
    assert button.arrowType() == Qt.ArrowType.DownArrow
    assert button.accessibleName() == button.toolTip()
