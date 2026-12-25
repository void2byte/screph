"""Cooperative, cancellable Qt input gestures for narrated demonstrations."""

from PySide6.QtCore import QKeyCombination, QPoint, Qt
from PySide6.QtGui import QKeySequence,QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QAbstractSpinBox,QLineEdit
from shiboken6 import isValid

from ui_common.presentation_input import present_key_press, present_mouse_press, release_presented_input

from .demo_timing import emit_timing
from .guided_tour.visibility import clipped_rect, input_point
from .live_session import scripted_key_dispatch


def _execution(presenter):
    return getattr(presenter, "ex", presenter)


def _cancelled(presenter):
    execution = _execution(presenter)
    return bool(getattr(execution, "cancel_requested", False) or
                getattr(execution, "cancelled", False) or
                getattr(execution, "done", False))


def _target_name(widget):
    return widget.objectName() or type(widget).__name__


def _require_modal_access(widget):
    modal = QApplication.activeModalWidget()
    window = widget.window()
    if modal is None or window is modal or modal.isAncestorOf(widget):
        return
    # Child windows interrupt QWidget.isAncestorOf. A modeless editor owned
    # by this modal remains accessible; a popup must also be the active one.
    if window.windowType() != Qt.WindowType.Popup or window is QApplication.activePopupWidget():
        owner = window.parentWidget()
        while owner is not None:
            if owner is modal:
                return
            owner = owner.parentWidget()
    if modal.windowModality() == Qt.WindowModality.ApplicationModal or window.isAncestorOf(modal):
        raise RuntimeError("Presentation input target is blocked by a modal window")


def _click_point(widget, host, position):
    if not isValid(widget):
        raise RuntimeError("Presentation click target is unavailable")
    _require_modal_access(widget)
    if position is None:
        return input_point(widget, host)
    point = position()
    if not isinstance(point, QPoint) or not isValid(widget) or not widget.isVisible() or not widget.isEnabled():
        raise RuntimeError("Presentation click target is unavailable")
    if not widget.rect().contains(point) or not clipped_rect(widget, host).contains(point):
        raise RuntimeError("Presentation click position is outside the visible target")
    hit = host.childAt(widget.mapTo(host, point))
    if hit is None and widget is host:
        hit = host
    if hit is None or not (hit is widget or widget.isAncestorOf(hit)):
        raise RuntimeError("Presentation click position is covered")
    return point


def _modifier_label(modifiers):
    names = ((Qt.KeyboardModifier.ControlModifier, "Ctrl"),
             (Qt.KeyboardModifier.ShiftModifier, "Shift"),
             (Qt.KeyboardModifier.AltModifier, "Alt"),
             (Qt.KeyboardModifier.MetaModifier, "Meta"))
    return "+".join(name for flag, name in names if modifiers & flag)


def click_widget(presenter, widget, *, move, position=None,
                 modifiers=Qt.KeyboardModifier.NoModifier, feedback=True, after_click=None,
                 before_press=None, before_release=None, host=None):
    """Publish the authored click before travel; keep the existing input budget."""
    with presenter.cursor.intent("click", lead_seconds=presenter.timing.before_click,
            action_seconds=presenter.timing.click_hold+(presenter.timing.feedback if feedback else 0.)):
        return (yield from _click_widget(presenter, widget, move=move, position=position,
            modifiers=modifiers, feedback=feedback, after_click=after_click,
            before_press=before_press, before_release=before_release, host=host))


def _click_widget(presenter, widget, *, move, position, modifiers, feedback,
                  after_click, before_press, before_release, host):
    """Move, pause, press, hold and release; a closed flow releases off target."""
    # Qt layouts and scroll ranges can change while travel/attention yields to
    # the event loop. Re-reveal through the same visible gesture, never deliver
    # input to stale geometry or loop forever on an unstable layout.
    for attempt in range(3):
        yield from move(widget)
        if _cancelled(presenter) or not isValid(widget):
            return
        press_host = presenter.host if host is None else host
        _require_modal_access(widget)
        if not isValid(press_host):
            raise RuntimeError("Presentation click host is unavailable")
        rectangle = clipped_rect(widget, press_host)
        if widget.isVisible() and widget.isEnabled() and rectangle.isEmpty() and attempt < 2:
            continue
        geometry = (widget.mapToGlobal(QPoint()), widget.size(), rectangle,
                    position() if position is not None else None)
        yield presenter._settle(presenter.timing.before_click)
        if _cancelled(presenter) or not isValid(widget):
            return
        _require_modal_access(widget)
        if not isValid(press_host):
            raise RuntimeError("Presentation click host is unavailable")
        if before_press is not None:
            before_press()
        current = (widget.mapToGlobal(QPoint()), widget.size(), clipped_rect(widget, press_host),
                   position() if position is not None else None)
        if widget.isVisible() and widget.isEnabled() and current != geometry:
            if attempt < 2:
                continue
            raise RuntimeError("Presentation click target layout kept moving before press")
        break
    point = _click_point(widget, press_host, position)
    press_position = widget.mapTo(press_host, point)
    target_name = _target_name(widget)
    modifier_label = _modifier_label(modifiers)
    if modifier_label:
        presenter.cursor.plan_action("modifier", widget, position=point,
            action_seconds=presenter.timing.click_hold+presenter.timing.feedback)
        presenter.cursor.key_pulse(modifier_label)
    presenter.cursor.click_pulse()
    emit_timing(_execution(presenter), "click", target=target_name)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, modifiers, pos=point)
    feedback_receipt = present_mouse_press(widget, position=point, modifiers=modifiers)
    completed = False
    try:
        yield presenter._settle(presenter.timing.click_hold)
        completed = not _cancelled(presenter)
    finally:
        try:
            if isValid(widget):
                release_point = QPoint(-10, -10)
                if completed:
                    try:
                        if not isValid(press_host):
                            raise RuntimeError("Presentation click host is unavailable")
                        if widget is not press_host and not press_host.isAncestorOf(widget):
                            raise RuntimeError("Presentation click target changed its host")
                        # A held pointer stays at the same host position. A control
                        # that moved away must not be clicked by direct delivery.
                        release_point = _click_point(
                            widget, press_host, lambda: widget.mapFrom(press_host, press_position))
                    except RuntimeError:
                        completed = False
                try:
                    if completed and before_release is not None:
                        before_release()
                except Exception:
                    completed = False
                    raise
                finally:
                    if isValid(widget):
                        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, modifiers,
                                           pos=release_point if completed else QPoint(-10, -10))
        finally:
            release_presented_input(feedback_receipt)
    if not completed:
        return
    if after_click is not None:
        after_click()
    if feedback:
        yield presenter._settle(presenter.timing.feedback)
    emit_timing(_execution(presenter), "click_end", target=target_name)


def key_stroke(presenter, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier,
               move=None):
    """Show the shortcut, hold the real Qt key, and always release it."""
    if _cancelled(presenter) or not isValid(widget):
        return
    planned = presenter.cursor.plan_action("key", widget,
        lead_seconds=presenter.timing.pointer_move if move is not None else 0.,
        action_seconds=presenter.timing.key_hold+presenter.timing.key_feedback)
    preview = presenter.cursor.action_forecast
    if move is not None:
        yield from move(widget)
    if _cancelled(presenter) or not isValid(widget):
        return
    if not widget.isVisible() or not widget.isEnabled():
        raise RuntimeError("Presentation keyboard target is hidden or disabled")
    _require_modal_access(widget)
    if move is not None:
        identity = (planned if preview is not None and preview["id"] == planned
                    and presenter.cursor._now() <= preview["issued_at"]+preview["duration_s"] else None)
        presenter.cursor.plan_action("key", widget, identity=identity,
            action_seconds=presenter.timing.key_hold+presenter.timing.key_feedback)
    widget.window().activateWindow()
    target_name = _target_name(widget)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    focused = widget.window().focusWidget()
    proxy = widget.focusProxy()
    # A focus proxy or a focused descendant receives the window's keyboard
    # input. Direct QTest delivery must not bypass an unavailable UI pathway.
    if focused is None or not (focused is widget or widget.isAncestorOf(focused)
                               or (proxy is not None and (focused is proxy or proxy.isAncestorOf(focused)))):
        raise RuntimeError("Presentation keyboard target did not receive focus")
    label = QKeySequence(QKeyCombination(modifiers, key)).toString(
        QKeySequence.SequenceFormat.NativeText)
    presenter.cursor.key_pulse(label)
    emit_timing(_execution(presenter), "key", target=target_name, key=label)
    with scripted_key_dispatch(widget, key, modifiers):
        QTest.keyPress(widget, key, modifiers)
    feedback_receipt = present_key_press(widget, key, modifiers=modifiers)
    try:
        yield presenter._settle(presenter.timing.key_hold)
    finally:
        if isValid(widget):
            with scripted_key_dispatch(widget, key, modifiers):
                QTest.keyRelease(widget, key, modifiers)
        release_presented_input(feedback_receipt)
    if not _cancelled(presenter):
        yield presenter._settle(presenter.timing.key_feedback)
        emit_timing(_execution(presenter), "key_end", target=target_name, key=label)


def fill_value(presenter,widget,text,*,explain=False):
    """One visible click, whole-value input and a real focus-loss commit.

    This changes presentation delays only; readiness and validation remain owned
    by the real editor. Narration points at the field separately when needed.
    """
    if not isinstance(widget,(QAbstractSpinBox,QLineEdit)):
        raise TypeError('Value entry requires a numeric or single-line editor')
    original=presenter.timing
    if not explain:presenter.timing=original.for_field_entry()
    try:
        yield from presenter.click(widget,feedback=False)
        if _cancelled(presenter) or not isValid(widget):return
        yield from key_stroke(presenter,widget,Qt.Key_A,modifiers=Qt.ControlModifier)
        if _cancelled(presenter) or not isValid(widget):return
        _require_modal_access(widget)
        target=widget.lineEdit() if isinstance(widget,QAbstractSpinBox) else widget
        if widget.window().focusWidget() not in (widget,target):
            raise RuntimeError('Value entry lost keyboard focus')
        event=QInputMethodEvent();event.setCommitString(str(text))
        QApplication.sendEvent(target,event)
        emit_timing(_execution(presenter),'value_entry',target=_target_name(widget),characters=len(str(text)))
        yield from key_stroke(presenter,widget,Qt.Key_Tab)
    finally:
        presenter.timing=original
