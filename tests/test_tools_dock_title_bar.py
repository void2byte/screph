"""Contextual Canvas help shares the tools dock title row."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QToolButton, QWidget

from application_test_lab.context_help import DemoHelpButton
from gui.feedback.header_controls import install_feedback_header
from screen_selector.selector.ui.shell.tools_dock_title_bar import ToolsDockTitleBar


def test_canvas_help_shares_tools_dock_header_with_feedback_and_float(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    dock = QDockWidget("Инструменты", window)
    content = QWidget(dock)
    dock.setWidget(content)
    dock.setFeatures(
        QDockWidget.DockWidgetFeature.DockWidgetMovable
        | QDockWidget.DockWidgetFeature.DockWidgetFloatable
    )
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    title_bar = ToolsDockTitleBar(dock, settings_manager=object())
    dock.setTitleBarWidget(title_bar)
    install_feedback_header(window, lambda _target: None)
    window.show()

    demo_button = title_bar.findChild(DemoHelpButton, "demoHelp_canvas")
    feedback_button = title_bar.findChild(QToolButton, "feedbackQuickButton")
    float_button = title_bar.findChild(QToolButton, "tools_dock_float_button")
    assert demo_button is title_bar.demo_help_button
    assert feedback_button is not None
    assert demo_button.parentWidget() is title_bar
    assert demo_button.isVisible() and feedback_button.isVisible()
    assert demo_button.geometry().intersects(feedback_button.geometry()) is False
    assert demo_button.geometry().intersects(float_button.geometry()) is False
    demo_bottom = demo_button.mapTo(window, demo_button.rect().bottomLeft()).y()
    content_top = content.mapTo(window, content.rect().topLeft()).y()
    assert demo_bottom < content_top
    assert not dock.features() & QDockWidget.DockWidgetFeature.DockWidgetClosable

    dock.setWindowTitle("Новые инструменты")
    assert title_bar.findChild(QLabel, "tools_dock_title").text() == "Новые инструменты"
    qtbot.mouseClick(float_button, Qt.MouseButton.LeftButton)
    assert dock.isFloating()
    assert float_button.accessibleName() == "Закрепить панель"
    title_bar.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert float_button.toolTip() == float_button.accessibleName()
