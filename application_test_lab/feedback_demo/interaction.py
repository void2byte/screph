"""Real pointer gestures for the bounded feedback demonstration."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from feedback.text_references import observation_url


def select_widget(ex, widget, *, key=None):
    """Pick one exact candidate without activating the underlying control."""
    picker = ex.feedback_workspace.picker
    if picker.state != "selecting":
        raise AssertionError("Feedback picker is not selecting")
    yield from ex.presentation.point(widget)
    position = widget.rect().center()
    # The picker polls QCursor between the narrated gestures. A synthetic
    # MouseMove alone leaves that cursor at the previous control and lets the
    # next poll replace the candidate list while Tab is held.
    QTest.mouseMove(widget, position)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), widget.mapToGlobal(position),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)
    index = next((index for index, candidate in enumerate(picker._candidates)
                  if (candidate.key == key if key is not None
                      else candidate.live_widget is not None and candidate.live_widget() is widget)), None)
    if index is None:
        raise AssertionError("The live picker did not offer the requested element")
    requested = picker._candidates[index]
    # The picker advertises Tab for cycling overlapping targets. Send that
    # ordinary shortcut to the work surface, where its event filter owns it.
    turns = (index - picker._candidate_index) % len(picker._candidates)
    for _ in range(turns):
        yield from ex.presentation.key(widget, Qt.Key.Key_Tab)
    current = picker._current_candidate()
    if (picker.state != "selecting" or current is None
            or current.identity != requested.identity):
        raise AssertionError(
            "Tab did not select requested feedback target: "
            f"state={picker.state}, requested={requested.key}, "
            f"current={getattr(current, 'key', None)}, turns={turns}"
        )
    before = len(picker.observations)
    from application_test_lab.demo_gestures import click_widget
    yield from click_widget(ex.presentation, widget, move=lambda _widget: iter(()),
                            position=lambda: position)
    if len(picker.observations) != before + 1:
        raise AssertionError("The pointer did not capture exactly one new element")
    return picker.observations[-1]


def open_reference_menu(ex, editor, identity):
    """Right-click the visible rich-text anchor for an exact observation ID."""
    url = observation_url(identity)
    block = editor.document().begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.charFormat().anchorHref() == url:
                cursor = QTextCursor(editor.document())
                cursor.setPosition(fragment.position() + min(1, fragment.length() - 1))
                editor.setTextCursor(cursor)
                editor.ensureCursorVisible()
                ex.feedback_dialog.ensure_control_visible(editor)
                point = editor.cursorRect(cursor).center()
                QApplication.sendEvent(
                    editor.viewport(),
                    QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                      editor.viewport().mapToGlobal(point)),
                )
                menu = ex.feedback_dialog.chat.context_review._menu
                if menu is None or not menu.isVisible():
                    raise AssertionError("The reference context menu did not open")
                return menu
            iterator += 1
        block = block.next()
    raise AssertionError("The expected observation link is absent from the composer")


def menu_action(ex, menu, name, *, settle=1.4):
    """Let recording show the popup, then activate its real QAction."""
    action = next((item for item in menu.actions() if item.objectName() == name), None)
    if action is None or not action.isEnabled():
        raise AssertionError("Feedback menu action unavailable: " + name)
    previous = ex.host
    ex.host = menu
    try:
        menu.setActiveAction(action)
        yield ex.settle(settle)
        if ex.parameters["screenshots"]:
            captures = ex.final_evidence.setdefault("popup_screenshots", [])
            captures.append(ex.screenshot(f"feedback-menu-{len(captures) + 1}"))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                         pos=menu.actionGeometry(action).center())
    finally:
        ex.host = previous
    yield ex.settle(.1)
    return action
