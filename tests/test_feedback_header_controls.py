"""Quick feedback controls reuse existing Qt window and dock headers."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDockWidget, QHBoxLayout, QLabel, QMainWindow, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from gui.feedback.header_controls import install_feedback_header


def test_header_binding_does_not_change_types_during_other_window_construction():
    # A global ChildAdded ancestry walk can make Shiboken retain base-class
    # wrappers for widgets whose native constructors have not finished yet.
    # Keep this regression in a child process so malformed wrappers cannot
    # contaminate the rest of the Qt tests or their teardown.
    import os
    from pathlib import Path
    import subprocess
    import sys

    code = '''
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import (
    QApplication, QGroupBox, QHeaderView, QMainWindow, QTreeWidget,
    QVBoxLayout, QWidget,
)
from gui.feedback.header_controls import install_feedback_header
from ui_common.icons import install_icon_style

app = QApplication([])
install_icon_style(app)
settings = QMainWindow()
settings.setCentralWidget(QWidget())
settings.menuBar()
install_feedback_header(settings, lambda target: None)
for index in range(4):
    other = QMainWindow()
    content = QWidget(other)
    other.setCentralWidget(content)
    layout = QVBoxLayout(content)
    tree = QTreeWidget(content)
    assert isinstance(tree.header(), QHeaderView), type(tree.header()).__name__
    tree.header().setStretchLastSection(False)
    layout.addWidget(tree)
    group = QGroupBox(content)
    QVBoxLayout(group).addWidget(QWidget(group))
    layout.addWidget(group)
    assert tree.header().stretchLastSection() is False
    assert group.sizeHint().isValid()
    other.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
settings.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print("window construction and teardown passed")
'''
    result = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr
    assert "window construction and teardown passed" in result.stdout


def _button(host: QWidget) -> QToolButton:
    buttons = host.findChildren(QToolButton, "feedbackQuickButton")
    assert len(buttons) == 1
    return buttons[0]


def test_wrapped_menu_toolbar_stays_inside_corner_after_resize(qtbot):
    from PySide6.QtWidgets import QComboBox, QToolBar
    window=QMainWindow()
    qtbot.addWidget(window)
    window.resize(1500,800)
    window.setCentralWidget(QWidget())
    menu=window.menuBar()
    menu.addMenu('View')
    toolbar=QToolBar(menu)
    for i in range(15):toolbar.addWidget(QToolButton(text=str(i)))
    mode=QComboBox(toolbar);mode.addItem('Planar CNC');mode.setMinimumWidth(240)
    toolbar.addWidget(mode)
    menu.setCornerWidget(toolbar,Qt.Corner.TopRightCorner)
    window.show()
    qtbot.wait(20)
    install_feedback_header(window,lambda target:None)
    window.showNormal();window.showMaximized()
    qtbot.wait(50)
    corner=menu.cornerWidget(Qt.Corner.TopRightCorner)
    assert corner.rect().contains(toolbar.geometry())
    assert window.rect().contains(mode.geometry().translated(mode.parentWidget().mapTo(window,mode.rect().topLeft())))


def test_window_button_preserves_existing_menu_corner_and_callback(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget())
    previous = QLabel("Existing controls")
    window.menuBar().setCornerWidget(previous, Qt.Corner.TopRightCorner)
    clicked = []

    binding = install_feedback_header(window, clicked.append)
    assert install_feedback_header(window, clicked.append) is binding
    corner = window.menuBar().cornerWidget(Qt.Corner.TopRightCorner)
    assert corner is not None and corner.objectName() == "feedbackHeaderCorner"
    assert previous.parentWidget() is corner
    button = _button(corner)
    assert button.accessibleName() and button.toolTip() == button.accessibleName()
    assert button.icon().isNull() is False
    button.click()
    assert clicked == [window]

    button.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert button.accessibleName() == button.toolTip()
    assert len(window.menuBar().findChildren(QToolButton, "feedbackQuickButton")) == 1


def test_no_menu_window_reuses_tab_or_header_row(qtbot):
    tabs_window = QMainWindow()
    qtbot.addWidget(tabs_window)
    tabs = QTabWidget()
    tabs.addTab(QWidget(), "Page")
    tabs_window.setCentralWidget(tabs)
    old_corner = QLabel("Help", tabs)
    tabs.setCornerWidget(old_corner, Qt.Corner.TopRightCorner)
    clicked = []
    install_feedback_header(tabs_window, clicked.append)
    assert tabs_window.menuWidget() is None
    corner = tabs.cornerWidget(Qt.Corner.TopRightCorner)
    assert old_corner.parentWidget() is corner
    _button(corner).click()
    assert clicked == [tabs_window]

    row_window = QMainWindow()
    qtbot.addWidget(row_window)
    central = QWidget()
    root = QVBoxLayout(central)
    header = QHBoxLayout()
    title = QLabel("Existing title", central)
    header.addWidget(title)
    root.addLayout(header)
    root.addWidget(QWidget(central))
    row_window.setCentralWidget(central)
    install_feedback_header(row_window, clicked.append)
    assert row_window.menuWidget() is None
    assert root.count() == 2
    assert header.count() == 2
    _button(central).click()
    assert clicked[-1] is row_window


def test_native_and_late_nested_docks_use_existing_title_rows(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget())
    clicked = []
    binding = install_feedback_header(window, clicked.append)
    dock = QDockWidget("Results", window)
    dock.setObjectName("resultsDock")
    dock.setWidget(QWidget(dock))
    dock.setFeatures(
        QDockWidget.DockWidgetFeature.DockWidgetClosable
        | QDockWidget.DockWidgetFeature.DockWidgetFloatable
    )
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    window.show()
    qtbot.waitUntil(lambda: dock.titleBarWidget() is not None)
    bar = dock.titleBarWidget()
    assert bar.objectName() == "feedbackDockTitleBar"
    assert bar.findChild(QLabel, "feedbackDockTitle").text() == "Results"
    dock.setWindowTitle("Other results")
    assert bar.findChild(QLabel, "feedbackDockTitle").text() == "Other results"
    _button(bar).click()
    assert clicked == [dock]

    float_button = bar.findChild(QToolButton, "feedbackDockFloatButton")
    close_button = bar.findChild(QToolButton, "feedbackDockCloseButton")
    assert float_button.isVisible() and close_button.isVisible()
    dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
    assert not float_button.isVisible() and not close_button.isVisible()
    dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetFloatable)
    assert float_button.isVisible() and not close_button.isVisible()
    float_button.click()
    assert dock.isFloating()
    float_button.click()
    assert not dock.isFloating()
    binding.refresh()
    assert len(bar.findChildren(QToolButton, "feedbackQuickButton")) == 1

    nested_host = QMainWindow(window, Qt.WindowType.Widget)
    nested_host.setCentralWidget(QWidget())
    nested_dock = QDockWidget("Nested", nested_host)
    nested_dock.setWidget(QWidget(nested_dock))
    nested_host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, nested_dock)
    window.setCentralWidget(nested_host)
    qtbot.waitUntil(lambda: nested_dock.titleBarWidget() is not None)
    _button(nested_dock.titleBarWidget()).click()
    assert clicked[-1] is nested_dock


def test_existing_custom_dock_header_retains_controls(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    dock = QDockWidget("Capture", window)
    dock.setWidget(QWidget(dock))
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    custom = QWidget(dock)
    row = QHBoxLayout(custom)
    title = QLabel("Capture", custom)
    original = QToolButton(custom)
    original.setObjectName("originalDockControl")
    row.addWidget(title)
    row.addStretch()
    row.addWidget(original)
    dock.setTitleBarWidget(custom)
    clicked = []

    binding = install_feedback_header(window, clicked.append)
    assert dock.titleBarWidget() is custom
    assert row.count() == 4
    assert original.parentWidget() is custom
    _button(custom).click()
    assert clicked == [dock]
    binding.refresh()
    assert row.count() == 4


def test_later_corner_replacement_is_rewrapped(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget())
    install_feedback_header(window, lambda _target: None)
    window.show()
    replacement = QLabel("Later", window.menuBar())
    window.menuBar().setCornerWidget(replacement, Qt.Corner.TopRightCorner)
    qtbot.waitUntil(lambda: replacement.parentWidget() is window.menuBar().cornerWidget(
        Qt.Corner.TopRightCorner) and replacement.parentWidget() is not window.menuBar())
    assert len(window.menuBar().cornerWidget(Qt.Corner.TopRightCorner).findChildren(
        QToolButton, "feedbackQuickButton")) == 1
