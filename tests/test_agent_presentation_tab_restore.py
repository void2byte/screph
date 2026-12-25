"""Showing an Agent result never takes the agent's image off Canvas afterwards.

The presentation opens the Selector tab that holds a result and used to switch
back when the presentation ended. Some tabs own what Canvas shows (Learning
returns its saved image or opens a dataset sample, Sequences closes its frame
pair), so switching back replaced the image the agent had just worked with.
"""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QTabWidget, QWidget

from ai_agent.ui.selector_action_navigation import SelectorActionNavigation


class Canvas:
    def __init__(self):
        self.image_source = SimpleNamespace(frame_ref="asset@rev:1", source_ref="asset@rev")

    def show(self, ref):
        self.image_source = SimpleNamespace(frame_ref=ref, source_ref="asset@rev")


class Workspace:
    def __init__(self):
        self.ids = ["primary"]

    def panes(self):
        return [SimpleNamespace(pane_id=pane_id) for pane_id in self.ids]


@pytest.fixture
def scene(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    tabs = QTabWidget(panel)
    pages = {name: QWidget() for name in ("cv", "learning", "capture")}
    for name, page in pages.items():
        tabs.addTab(page, name)
    targets = {name: QLabel(name, page) for name, page in pages.items()}
    canvas, workspace = Canvas(), Workspace()
    panel.mw = SimpleNamespace(capture_tabs=tabs, canvas_controller=canvas, canvas_workspace=workspace)
    restores = []
    navigation = SelectorActionNavigation(panel)

    def reveal(name):
        assert navigation.reveal(targets[name], current=lambda: True, remember=restores.append)

    def finish():
        for restore in reversed(restores):
            restore()
        restores.clear()

    return SimpleNamespace(tabs=tabs, pages=pages, canvas=canvas, workspace=workspace,
                           reveal=reveal, finish=finish)


def test_a_tab_that_left_canvas_alone_is_switched_back(scene):
    scene.reveal("capture")
    assert scene.tabs.currentWidget() is scene.pages["capture"]
    scene.finish()
    assert scene.tabs.currentWidget() is scene.pages["cv"]


def test_the_tab_stays_when_the_agent_changed_the_image(scene):
    scene.reveal("learning")
    scene.canvas.show("dataset-sample")  # Learning opened a sample, the agent works on it
    scene.finish()
    assert scene.tabs.currentWidget() is scene.pages["learning"]
    assert scene.canvas.image_source.frame_ref == "dataset-sample"


def test_the_tab_stays_when_a_view_was_added_on_canvas(scene):
    scene.reveal("capture")
    scene.workspace.ids.append("view_b")  # a frame pair was opened
    scene.finish()
    assert scene.tabs.currentWidget() is scene.pages["capture"]


def test_a_view_closed_by_the_visit_comes_back_with_the_tab(scene):
    scene.workspace.ids.append("view_b")
    scene.reveal("capture")
    scene.workspace.ids.remove("view_b")  # leaving the pair tab closed its view
    scene.finish()
    assert scene.tabs.currentWidget() is scene.pages["cv"]
