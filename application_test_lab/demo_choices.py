"""Visible combo choices use the actual popup and the shared scripted cursor."""
from time import monotonic

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QAbstractItemView, QListView
from shiboken6 import isValid

from .demo_gestures import _cancelled, click_widget, key_stroke
from .demo_timing import emit_timing
from .guided_tour.visibility import VisibleTarget
from ui_common.highlight_style import FRAME_OUTSET, FRAME_STROKE


class ItemTarget:
    def __init__(self, view, index, *, add=False, operation=False):
        self.view, self.index = view, index
        self.widget = view.viewport()
        self.add, self.operation = add, operation

    def item_rect(self):
        rect = self.view.visualRect(self.index)
        delegate = self.view.itemDelegate()
        if self.operation and delegate.has_add(self.index):
            plus = delegate.add_rect(rect)
            if self.add:
                return plus
            rect.setRight(plus.left() - 1)
        return rect

    def rect(self):
        return QRect(QPoint(), self.item_rect().size())

    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, self.item_rect().topLeft() + point)


def choose_program_context(presenter, combo, value, *, move, role, index=None):
    """Record real submenu gestures using the same cursor and timing owner."""
    index = combo.findData(value, role) if index is None else index
    if index < 0:
        raise ValueError("Unknown program mode/submode")
    cursor = presenter.cursor
    previous = cursor.parentWidget()

    class ActionTarget:
        def __init__(self, menu, action):
            self.widget, self.action = menu, action
        def rect(self):
            return QRect(QPoint(), self.widget.actionGeometry(self.action).size())
        def mapTo(self, parent, point):
            return self.widget.mapTo(parent, self.widget.actionGeometry(self.action).topLeft() + point)

    def select_action(menu, action, *, closes=False):
        cursor.set_host(menu)
        target = ActionTarget(menu, action)
        def point(_widget):
            duration = cursor.point(lambda: VisibleTarget(target, menu), round(presenter.timing.pointer_move * 1000),
                                    reduced_motion=cursor.reduced_motion) / 1000
            yield presenter._settle(duration)
            cursor.finish_point()
        yield from click_widget(presenter, menu, move=point, host=menu,
                                position=lambda:menu.actionGeometry(action).center(), feedback=False,
                                before_release=(lambda:cursor.set_host(previous)) if closes else None)

    def wait_menu(menu, label):
        # Native Windows submenu opening is queued; release is not readiness.
        deadline = monotonic() + 2
        while isValid(menu) and not menu.isVisible() and monotonic() < deadline:
            if _cancelled(presenter):
                return
            yield presenter._settle(.03)
        if not isValid(menu) or not menu.isVisible():
            raise RuntimeError(label + " did not open")

    try:
        yield from move(combo)
        yield from key_stroke(presenter, combo, Qt.Key.Key_F4)
        menu = combo.mode_menu
        yield from wait_menu(menu, "Program mode menu")
        parent = next(a for a in menu.actions() if any(c.data() == index for c in a.menu().actions()))
        yield from select_action(menu, parent)
        submenu = parent.menu()
        yield from wait_menu(submenu, "Program submode menu")
        action = next(a for a in submenu.actions() if a.data() == index)
        yield from select_action(submenu, action, closes=True)
    finally:
        if isValid(previous):cursor.set_host(previous)
        if isValid(combo):combo.hidePopup()
    if combo.currentIndex() != index:raise AssertionError("Program context was not accepted")
    yield from move(combo)
    yield presenter._settle(presenter.timing.feedback)


class _PopupClosedBeforePress(RuntimeError):
    """Only an opened popup lost before its first item press is retryable."""


class _PopupOpeningProbe(QObject):
    """Observe transient Show while the real keyboard opener is held."""
    def __init__(self, view):
        super().__init__()
        self.owners = (view, view.window())
        self.shown = view.isVisible()
        for owner in self.owners:
            owner.installEventFilter(self)

    def eventFilter(self, _owner, event):
        if event.type() == QEvent.Type.Show:
            self.shown = True
        return False

    def close(self):
        for owner in self.owners:
            if isValid(owner):
                owner.removeEventFilter(self)


class _ItemPressProbe(QObject):
    """Distinguish geometry queries from an actual item press attempt."""
    def __init__(self, viewport):
        super().__init__()
        self.viewport = viewport
        self.pressed = False
        viewport.installEventFilter(self)

    def eventFilter(self, _owner, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            self.pressed = True
        return False

    def close(self):
        if isValid(self.viewport):
            self.viewport.removeEventFilter(self)


def _choice_index(combo, value, role, index=None):
    index = combo.findData(value, role) if index is None else index
    if not 0 <= index < combo.count() or combo.itemData(index, role) != value:
        raise RuntimeError(f"Required GUI choice is absent: {value}")
    model_index = combo.model().index(index, combo.modelColumn(), combo.rootModelIndex())
    if not model_index.flags() & Qt.ItemFlag.ItemIsEnabled:
        raise RuntimeError(f"Required GUI choice is disabled: {value}")
    return index, model_index


def _choice_diagnostics(combo, view, popup, model_index, role):
    focus = QApplication.focusWidget()
    active = QApplication.activePopupWidget()
    return dict(popup_visible=popup.isVisible(), view_visible=view.isVisible(),
                viewport_enabled=view.viewport().isEnabled(),
                focus=(focus.objectName() or type(focus).__name__) if focus is not None else None,
                active_popup=type(active).__name__ if active is not None else None,
                model_row=model_index.row(), model_valid=model_index.isValid(),
                model_value=str(model_index.data(role)), model_count=combo.count())


def choose_combo(presenter, combo, value, *, move, role=Qt.ItemDataRole.UserRole, index=None,
                 add=False, keep_open=False, accepted=None):
    from mode_plugins.qt_picker import ContextPicker
    if isinstance(combo, ContextPicker):
        yield from choose_program_context(presenter, combo, value, move=move, role=role, index=index)
        return
    declared_index = index
    index, model_index = _choice_index(combo, value, role, index)
    cursor = presenter.cursor
    previous_parent = cursor.parentWidget()
    view = combo.view()
    spaced_view = view
    spacing = view.spacing() if isinstance(view, QListView) else None

    def restore_cursor():
        if isValid(cursor) and cursor.parentWidget() is not previous_parent:
            if isValid(previous_parent):
                cursor.set_host(previous_parent)

    try:
        # Reserve space in the real popup for the outer frame and pointer.
        # Set it before opening so Qt includes it in the popup's size hint.
        if spacing is not None:
            view.setSpacing(max(spacing, round(FRAME_OUTSET + FRAME_STROKE / 2 + 1)))
        for attempt in range(2):
            # Qt's standard keyboard opener avoids a held mouse gesture spanning
            # native popup activation. Keep the real control and shortcut visible.
            opening = _PopupOpeningProbe(combo.view())
            try:
                if not view.isVisible():
                    yield from move(combo)
                    yield from key_stroke(presenter, combo, Qt.Key.Key_F4)
            finally:
                opening.close()
            if _cancelled(presenter) or not isValid(combo):
                return
            # A reopened catalog may have different rows. Resolve the required
            # semantic value again, never reuse a stale index or click position.
            view = combo.view()
            popup = view.window()
            if not view.isVisible() or not popup.isVisible():
                details = _choice_diagnostics(combo, view, popup, model_index, role)
                emit_timing(getattr(presenter, 'ex', presenter),
                    'choice_popup_closed' if opening.shown else 'choice_popup_unavailable',
                    target=combo.objectName() or type(combo).__name__, value=str(value),
                    attempt=attempt + 1, stage='keyboard_open', opened=opening.shown, **details)
                if opening.shown:
                    if attempt == 0:
                        restore_cursor()
                        combo.hidePopup()
                        continue
                    raise _PopupClosedBeforePress(f"Presentation choice popup closed before item press: {details}")
                raise RuntimeError(f"Presentation choice popup did not open: {details}")
            index, model_index = _choice_index(combo, value, role, declared_index if attempt == 0 else None)
            view.doItemsLayout()
            view.scrollTo(model_index, QAbstractItemView.ScrollHint.PositionAtCenter)
            cursor.set_host(popup)
            target = ItemTarget(view, model_index, add=add, operation=hasattr(combo, "addRequested"))
            press_probe = _ItemPressProbe(view.viewport())

            def visible_item_point():
                if (not press_probe.pressed and isValid(view) and isValid(popup)
                        and (not view.isVisible() or not popup.isVisible())):
                    details = _choice_diagnostics(combo, view, popup, model_index, role)
                    emit_timing(getattr(presenter, 'ex', presenter), 'choice_popup_closed',
                                value=str(value), attempt=attempt + 1, **details)
                    raise _PopupClosedBeforePress(f"Presentation choice popup closed before item press: {details}")
                # A translated label may extend beyond the popup viewport.
                visible = target.item_rect().intersected(view.viewport().rect())
                if visible.isEmpty():
                    raise RuntimeError('Required GUI choice is outside the popup viewport')
                return visible.center()

            emit_timing(getattr(presenter, 'ex', presenter), 'choice_opened',
                        target=combo.objectName() or type(combo).__name__, value=str(value),
                        attempt=attempt + 1, model_row=index)

            def point(_widget):
                travel = cursor.point(lambda: VisibleTarget(target, popup),
                                      round(presenter.timing.pointer_move * 1000),
                                      reduced_motion=cursor.reduced_motion) / 1000
                yield presenter._settle(travel)
                local = visible_item_point()
                QApplication.sendEvent(view.viewport(), QMouseEvent(
                    QEvent.Type.MouseMove, QPointF(local), view.viewport().mapToGlobal(local),
                    Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
                cursor.finish_point()
                emit_timing(getattr(presenter, 'ex', presenter), 'pointer_end', target='choice-item', value=str(value))

            try:
                # Reparenting the cursor can close a native popup. Keep it here
                # until Qt has committed the item on mouse release.
                yield from click_widget(presenter, view.viewport(), move=point, host=popup,
                                        position=visible_item_point, feedback=False)
            except _PopupClosedBeforePress:
                if attempt == 1:
                    raise
                restore_cursor()
                combo.hidePopup()
                continue
            finally:
                press_probe.close()
            break
    finally:
        restore_cursor()
        if isValid(combo) and not keep_open:
            combo.hidePopup()
        if spacing is not None and isValid(spaced_view):
            spaced_view.setSpacing(spacing)
    if _cancelled(presenter) or not isValid(combo):
        return
    if accepted is not None:
        if not accepted():
            raise AssertionError(f'Processing did not accept the displayed choice: {value}')
    elif not add and (combo.currentIndex() != index or combo.currentData(role) != value):
        raise AssertionError(f'Control did not accept the displayed choice: {value}')
    # Finish on the real closed control, with the result visible for the usual
    # feedback hold. Source choices may have reconstructed it on activation.
    if not keep_open:
        # Activation can rebuild responsive processing blocks on the next Qt
        # turn. Let that layout settle before resolving the closed control.
        yield presenter._settle(presenter.timing.feedback)
        yield from move(combo)
    emit_timing(getattr(presenter, 'ex', presenter), 'select',
                target=combo.objectName() or type(combo).__name__, value=str(value))
    yield presenter._settle(presenter.timing.feedback)
