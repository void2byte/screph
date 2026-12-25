"""An undo stack owner reclaimed by the cyclic collector must not delete commands twice."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtGui import QUndoCommand, QUndoStack

from ui_common.undo_stack import destroy_undo_owner_before_collection

# The collector clears a wrapper of generation 0 before one of generation 1.
# A stack that survived one young collection is therefore cleared after the
# commands pushed later. Without the owner's finalizer the process dies with
# heap corruption, so each scenario runs in a process of its own.
_SCENARIOS = {
    # The project history service, dropped without a C++ owner.
    "service": r'''
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.application.undo.snapshot_project_commands import (
    SnapshotProjectMutationGateway,
)


def body():
    service = ProjectUndoService()
    gc.collect(0)
    gateway = SnapshotProjectMutationGateway(service, restore_callback=lambda snapshot: None)
    for value in range(3):
        gateway.record_applied(value, value + 1, label="edit")
    assert service.stack.count() == 3
''',
    # Any owner that sits under a parent which Python reclaims with it.
    "owner_under_a_collected_parent": r'''
from PySide6.QtGui import QUndoCommand, QUndoStack
from ui_common.undo_stack import destroy_undo_owner_before_collection


class Owner(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.stack = QUndoStack(self)

    def __del__(self):
        destroy_undo_owner_before_collection(self)


class Command(QUndoCommand):
    pass


def body():
    holder = QObject()
    holder.cycle = holder  # reclaimed by the collector, not by its reference count
    owner = Owner(holder)
    gc.collect(0)
    for _ in range(3):
        owner.stack.push(Command("edit"))
''',
}
_RUNNER = r'''
import gc
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

application = QApplication([])
{scenario}

gc.disable()
body()
print("collected", gc.collect() > 0, flush=True)
'''


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
def test_collector_reclaims_an_owner_whose_commands_are_younger_than_its_stack(scenario):
    completed = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", _RUNNER.format(scenario=_SCENARIOS[scenario])],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr[-3000:]
    assert completed.stdout.split() == ["collected", "True"]


class _Command(QUndoCommand):
    pass


@pytest.fixture
def owner(qapp):
    created = QObject()
    created.stack = QUndoStack(created)
    for _ in range(2):
        created.stack.push(_Command("edit"))
    yield created
    if shiboken6.isValid(created):
        shiboken6.delete(created)


def test_the_owner_and_its_commands_are_destroyed_on_the_cpp_side(owner):
    stack = owner.stack
    commands = [stack.command(index) for index in range(2)]

    destroy_undo_owner_before_collection(owner)

    assert not shiboken6.isValid(owner) and not shiboken6.isValid(stack)
    assert not any(shiboken6.isValid(command) for command in commands)
    assert not any(shiboken6.ownedByPython(command) for command in commands)


def test_an_owner_under_a_python_parent_leaves_that_parent(owner):
    parent = QObject()
    owner.setParent(parent)
    try:
        destroy_undo_owner_before_collection(owner)
        assert not shiboken6.isValid(owner) and parent.children() == []
    finally:
        shiboken6.delete(parent)


def test_an_owner_that_cpp_keeps_alive_keeps_its_history(owner):
    destroy_undo_owner_before_collection(owner, _owned_by_python=lambda top: False)
    assert shiboken6.isValid(owner) and owner.stack.count() == 2


def test_an_owner_deleted_by_cpp_is_left_alone(owner):
    shiboken6.delete(owner)
    destroy_undo_owner_before_collection(owner)
