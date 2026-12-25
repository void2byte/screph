"""Explicit feedback from scripted gestures; never observe or send user input."""
from weakref import WeakSet, ref
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtWidgets import QGraphicsScene, QLineEdit, QWidget
from shiboken6 import isValid


_active_feedback = WeakSet()


class PresentationInputFeedback:
    def __init__(self, cursor):
        self._cursor = ref(cursor)
        self.generation = 0

    def start(self):
        _active_feedback.add(self)

    def stop(self):
        _active_feedback.discard(self)
        self.reset()

    def reset(self):
        self.generation += 1

    @property
    def active(self):
        return self in _active_feedback


@dataclass(frozen=True)
class PresentedInput:
    kind: str
    value: object
    recipients: tuple


def _receipt(kind, value, cursors):
    return PresentedInput(kind, value, tuple(
        (ref(cursor._input_feedback), cursor._input_feedback.generation) for cursor in cursors))


def release_presented_input(receipt):
    """Release the original receivers even when the target no longer exists."""
    if receipt is None:
        return
    for weak_feedback, generation in receipt.recipients:
        feedback = weak_feedback()
        if feedback is None or not feedback.active or feedback.generation != generation:
            continue
        cursor = feedback._cursor()
        if cursor is not None and isValid(cursor):
            if receipt.kind == "mouse":
                cursor.mouse_release(receipt.value)
            else:
                cursor.key_release(receipt.value)


def _recipients(target):
    if not isValid(target):
        return
    for feedback in tuple(_active_feedback):
        cursor = feedback._cursor()
        if cursor is None or not isValid(cursor) or not cursor.isVisible():
            continue
        host = cursor.parentWidget()
        if host is None or not isValid(host):
            continue
        if isinstance(target, QWidget) and (target is host or host.isAncestorOf(target)):
            yield cursor, target
        elif isinstance(target, QGraphicsScene):
            view = next((view for view in target.views() if view is host or host.isAncestorOf(view)), None)
            if view is not None:
                yield cursor, view


def present_mouse_press(target, *, position, button=Qt.MouseButton.LeftButton,
                        modifiers=Qt.KeyboardModifier.NoModifier):
    cursors = []
    for cursor, view in _recipients(target):
        host = cursor.parentWidget()
        if isinstance(target, QGraphicsScene):
            point = QPointF(view.viewport().mapTo(host, view.mapFromScene(QPointF(position))))
        else:
            point = QPointF(view.mapTo(host, QPoint())) + QPointF(position)
        cursor.mouse_press(button, position=point, modifiers=modifiers)
        cursors.append(cursor)
    return _receipt("mouse", button, cursors)


def present_mouse_event(target, event, *, receipt=None):
    """The scripted sender calls this explicitly; it is not an event filter."""
    if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick}:
        return present_mouse_press(target, position=event.position(), button=event.button(), modifiers=event.modifiers())
    elif event.type() == QEvent.Type.MouseButtonRelease:
        release_presented_input(receipt)
        return None
    return receipt


def present_key_press(target, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
    masked = isValid(target) and isinstance(target, QLineEdit) and target.echoMode() != QLineEdit.EchoMode.Normal
    cursors = []
    for cursor, _view in _recipients(target):
        cursor.key_press(key, modifiers=modifiers, masked=masked)
        cursors.append(cursor)
    return _receipt("key", key, cursors)
