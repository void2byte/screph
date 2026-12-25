"""A contribution beyond the visible footer uses its real overflow control."""
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import (QDockWidget, QLabel, QMainWindow, QPushButton,
                              QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from application_test_lab.plugin_scenario import _reveal, _show_contribution, _visibility
from ide_interaction.codegen.gui.workspace_output import WorkspaceOutputDock


class Journey(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.done = self.cancel_requested = False
        self.cleanups, self.labels = [], []
        self.final_evidence = {}

    def wait(self, predicate, label, seconds=25):
        self.labels.append(label)
        return predicate, monotonic() + seconds

    def defer(self, callback):
        self.cleanups.append(callback)

    def settle(self, seconds=.01):
        deadline = monotonic() + seconds
        return self.wait(lambda: monotonic() >= deadline, "Layout settled")


def drive(qtbot, run, flow):
    result = {"done": False, "error": None, "waiting": None}
    timer = QTimer(run)
    timer.setInterval(15)
    def advance():
        try:
            waiting = result["waiting"]
            if waiting is not None and not waiting[0]():
                assert monotonic() < waiting[1], "Navigation deadline expired"
                return
            result["waiting"] = next(flow)
        except StopIteration:
            result["done"] = run.done = True
            timer.stop()
        except Exception as error:
            result["error"] = error
            result["done"] = run.done = True
            timer.stop()
    timer.timeout.connect(advance)
    timer.start()
    try:
        qtbot.waitUntil(lambda: result["done"], timeout=10000)
        assert result["error"] is None, result["error"]
    finally:
        timer.stop()
        run.cancel_requested = True
        for callback in reversed(run.cleanups):
            callback()


def test_overflow_contribution_opens_through_actual_extension_control(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    editor = QLabel("Editor", window)
    window.setCentralWidget(editor)
    tabs = QTabWidget(window)
    for index in range(10):
        tabs.addTab(QWidget(), "Output page with long title " + str(index))
    dock = WorkspaceOutputDock(window, tabs, editor)
    dock.refresh_pages()
    window.resize(420, 320)
    window.show()
    extension = dock.footer.findChild(QToolButton, "qt_toolbar_ext_button")
    qtbot.waitUntil(lambda: extension is not None and extension.isVisible())
    target = tabs.widget(9)
    assert not dock.footer.widgetForAction(dock.output_actions[9]).isVisible()
    run = Journey(window)
    drive(qtbot, run, _show_contribution(run, target))
    assert tabs.currentIndex() == 9 and target.isVisible()
    assert dock.output_actions[9].isChecked()
    assert not extension.isChecked()
    assert any("overflow exposes" in label for label in run.labels)


def test_reveal_selects_hidden_outer_cv_tab_before_inner_contribution(qtbot):
    selector = QMainWindow()
    qtbot.addWidget(selector)
    selector.setCentralWidget(QLabel("Canvas"))
    dock = QDockWidget(selector)
    selector.capture_dock = dock
    selector.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    tabs, cv = QTabWidget(), QTabWidget()
    tabs.addTab(QWidget(), "Capture")
    tabs.addTab(cv, "CV")
    cv.addTab(QWidget(), "Methods")
    contribution = QWidget()
    contribution.setObjectName("genericPluginWorkspace")
    button = QPushButton("Action", contribution)
    button.setObjectName("genericPluginAction")
    QVBoxLayout(contribution).addWidget(button)
    cv.addTab(contribution, "Plugin")
    dock.setWidget(tabs)
    selector.resize(800, 600)
    selector.show()
    run = Journey(selector)
    run.selector = selector
    assert not button.isVisible() and button.isVisibleTo(contribution)
    drive(qtbot, run, _reveal(run, button, control=True))
    assert tabs.currentIndex() == 1 and cv.currentIndex() == 1
    assert _visibility(button)["center_reachable"]
    assert run.final_evidence["visible_contributions"][0]["visible_region_empty"] is False


def test_visibility_rejects_widget_with_center_beyond_parent_clip(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(200, 100)
    button = QPushButton("Clipped", window)
    button.setGeometry(150, 10, 160, 40)
    window.show()
    assert button.isVisible()
    assert not _visibility(button)["center_reachable"]


def test_reveal_follows_deferred_layout_through_nested_scroll_areas(qtbot, monkeypatch):
    from application_test_lab.ros_film.workflow_actions import NativeQtActions

    selector = QMainWindow()
    qtbot.addWidget(selector)
    selector.capture_dock = QDockWidget(selector)
    selector.capture_dock.setWidget(QLabel("Capture"))
    selector.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, selector.capture_dock)
    outer, content = QScrollArea(), QWidget()
    content.resize(900, 1800)
    outer.setWidget(content)
    selector.setCentralWidget(outer)
    inner = QScrollArea(content)
    inner.setGeometry(20, 700, 500, 300)
    detail = QWidget()
    detail.resize(800, 2200)
    inner.setWidget(detail)
    button = QPushButton("Plugin action", detail)
    button.setObjectName("deferredNestedPluginAction")
    button.setGeometry(20, 100, 250, 30)
    selector.resize(640, 400)
    selector.show()
    original, calls = NativeQtActions.reveal, []

    def reveal(self, target):
        original(self, target)
        calls.append(True)
        if len(calls) == 1:
            # The real mode/layout owner can post its geometry change after the
            # navigation action; this move is deliberately outside both views.
            QTimer.singleShot(0, button, lambda: button.move(20, 1750))

    monkeypatch.setattr(NativeQtActions, "reveal", reveal)
    run = Journey(selector)
    run.selector = selector
    drive(qtbot, run, _reveal(run, button, control=True))
    assert len(calls) >= 2
    assert inner.verticalScrollBar().value() > 0
    assert outer.verticalScrollBar().value() > 0
    assert _visibility(button)["center_reachable"]
