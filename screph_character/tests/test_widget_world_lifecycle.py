"""Observed widget destruction detaches retained global inventories immediately."""
import gc
import os
from pathlib import Path
import subprocess
import sys
from weakref import ref

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QFrame, QPushButton, QScrollArea, QScrollBar, QWidget
from shiboken6 import isValid

from screph_character.robot_interactions.widgets import WidgetWorld
from screph_character.robot_interactions.geometry import Rect


class ObservedWorld(WidgetWorld):
    def __init__(self, *args):
        self.filter_calls = 0
        super().__init__(*args)

    def eventFilter(self, watched, event):
        self.filter_calls += 1
        return super().eventFilter(watched, event)


@pytest.fixture
def root_widget(qapp):
    # These regressions explicitly destroy their root, retaining its wrapper.
    # pytest-qt's widget list would close that already deleted wrapper again.
    root = QWidget()
    yield root
    if isValid(root):
        root.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("destroyed_owner", ["root", "ignored"])
def test_retained_world_detaches_when_either_observed_widget_dies(root_widget, destroyed_owner):
    # The inventory deliberately has a separate QObject owner: its Python and
    # native lifetime must not depend on root deleting all of its descendants.
    lifetime = QObject()
    root = root_widget
    ignored = QWidget(root)
    QPushButton("Control", root)
    bar = QScrollBar(root)
    root.show()
    world = ObservedWorld(root, ignored, lifetime)
    world.snapshot()
    # Queue the same lazy discovery that may be pending during host teardown.
    world._queue_discovery(root)
    assert world._discovery_timer.isActive()
    victim = root if destroyed_owner == "root" else ignored
    victim.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(victim)
    assert isValid(world)
    assert world._closed and world._app is None
    assert not world._discovery_timer.isActive()
    assert not world._nodes and not world._new_parents and not world._scrollbars
    calls = world.filter_calls
    QCoreApplication.sendEvent(lifetime, QEvent(QEvent.Type.User))
    assert world.filter_calls == calls  # Actually removed, not merely early-returning.
    if isValid(bar):
        bar.setValue(1)
    world.close()  # Explicit consumer cleanup remains safe after native destruction.
    assert not world._nodes


def test_parent_owned_world_is_closed_before_qt_deletes_its_children(root_widget):
    root = root_widget
    ignored = QWidget(root)
    world = ObservedWorld(root, ignored, ignored)
    closed_at_actor_destruction = []
    ignored.destroyed.connect(lambda: closed_at_actor_destruction.append(world._closed))
    root.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert closed_at_actor_destruction == [True]
    assert not isValid(world) and world._closed and world._app is None
    world.close()  # Retained Python wrapper must not call a deleted child timer.


def test_shown_nested_control_keeps_parent_wrappers_until_native_deletion(root_widget, qtbot):
    root = root_widget
    root.resize(800, 600)
    scroll = QScrollArea(root)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setGeometry(100, 80, 500, 400)
    content = QWidget()
    content.resize(470, 1000)
    button = QPushButton("Platform", content)
    button.setGeometry(100, 300, 200, 40)
    scroll.setWidget(content)
    ignored = QWidget(root)
    ignored.setGeometry(0, 0, 1, 1)
    world = WidgetWorld(root, ignored, root)
    root.show()
    qtbot.waitExposed(root)
    # Show reaches the button before a query lazily discovers its viewport.
    # The caller deliberately owns no Python reference to that Qt parent.
    viewport_ref = ref(content.parentWidget())
    gc.collect()
    assert viewport_ref() is not None
    scroll.verticalScrollBar().setValue(50)
    nearby = Rect(190, 320, 410, 380)
    snapshot = world.snapshot_near(nearby)
    assert any(world.widget_for(obstacle.key) is button for obstacle in snapshot.obstacles)
    assert any(obstacle.rect == Rect(200, 330, 400, 370) for obstacle in snapshot.obstacles)

    scroll.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    # Other Shiboken ownership links may retain an invalid Python wrapper;
    # this observer must release its own index and never keep Qt alive.
    assert viewport_ref() not in world._nodes.values()
    assert viewport_ref() is None or not isValid(viewport_ref())
    assert world.snapshot_near(nearby).obstacles == ()
    world.close()


def test_foreign_reparent_releases_indexed_wrappers_without_waiting_for_query(root_widget):
    root = root_widget
    ignored = QWidget(root)
    branch = QWidget(root)
    button = QPushButton("Control", branch)
    world = WidgetWorld(root, ignored, root)
    root.show()
    world.snapshot()
    foreign = QWidget()
    try:
        branch.setParent(foreign)
        assert branch not in world._nodes.values()
        assert button not in world._nodes.values()
        button_ref = ref(button)
        del button
        foreign.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        assert button_ref() is None
    finally:
        if isValid(foreign):
            foreign.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        world.close()


def test_actor_inventory_teardown_exits_cleanly_in_subprocess():
    # A native access violation or a hanging interpreter cannot be represented
    # by an assertion in the main Qt test process. Exercise its real exit too.
    source = """
import gc
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QScrollArea, QWidget
from screph_character.robot_actor import RobotActor
app = QApplication([])
for index in range(12):
    root = QWidget()
    root.resize(800, 600)
    scroll = QScrollArea(root)
    content = QWidget()
    content.resize(400, 900)
    scroll.setWidget(content)
    actor = RobotActor(root)
    actor.timer.stop()
    root.show()
    actor.show()
    QLineEdit(content)
    QPushButton(content)
    app.processEvents()
    actor.world.snapshot()
    if index % 2:
        actor.stop()
    root.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del actor, scroll, content, root
    gc.collect()
app.processEvents()
print('clean-exit')
"""
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    completed = subprocess.run([sys.executable, "-X", "faulthandler", "-c", source],
            cwd=Path(__file__).resolve().parents[2], env=environment,
            capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.strip() == "clean-exit"
    assert "Traceback" not in completed.stderr
    assert "Slot 'WidgetWorld::' not found" not in completed.stderr


def test_close_is_quiet_for_an_inventory_the_collector_already_emptied(root_widget):
    """The collector empties the Python object while Qt still calls its slot.

    An observed widget's ``destroyed`` then reached ``close`` on an inventory without
    attributes, and every such call wrote an AttributeError to the log.
    """
    lifetime = QObject()
    world = WidgetWorld(root_widget, root_widget, lifetime)
    world.close()
    vars(world).clear()

    world.close()
    assert world.eventFilter(root_widget, QEvent(QEvent.Type.Show)) is False
