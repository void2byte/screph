"""Native split-Save menu gesture, including the nested save dialog loop."""
from types import SimpleNamespace

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle, QStyleOptionToolButton
from shiboken6 import isValid

from application_test_lab.demo_timing import emit_timing
from application_test_lab.guided_tour.visibility import PositionedTarget, VisibleTarget


def _point_save_action(ex, menu, action):
    """Point inside the native popup without revealing its owning scroll area."""
    def position():
        if (not isValid(menu) or not isValid(action) or not menu.isVisible()
                or not action.isVisible() or not action.isEnabled()):
            raise RuntimeError("Save-only menu action is hidden or disabled")
        rectangle = menu.actionGeometry(action).intersected(menu.rect())
        if rectangle.isEmpty():
            raise RuntimeError("Save-only menu action is outside the popup")
        return rectangle.center()

    position()
    presentation = ex.presentation
    presentation.overlay.avoid(menu.actionGeometry(action))
    target = PositionedTarget(menu, position)
    travel = presentation.cursor.point(lambda: VisibleTarget(target, menu),
        round(presentation.timing.pointer_move * 1000),
        reduced_motion=ex.parameters.get("reduced_motion", False), adaptive=True) / 1000
    emit_timing(ex, "pointer_start", target="save-only-action", planned_s=round(travel, 3))
    yield ex.settle(travel)
    position()
    presentation.cursor.finish_point()
    QTest.mouseMove(menu, position())
    emit_timing(ex, "pointer_end", target="save-only-action")


def click_save_only(owner, *, actions=None):
    ex = owner.ex
    panel = ex.selector.tools_panel
    button, menu, action = panel.save_btn, panel.save_menu, panel.save_only_action
    def arrow():
        option = QStyleOptionToolButton()
        button.initStyleOption(option)
        return button.style().subControlRect(QStyle.ComplexControl.CC_ToolButton, option,
            QStyle.SubControl.SC_ToolButtonMenu, button).center()
    if actions is None:
        yield from ex.presentation.point(button, position=arrow)
    else:
        actions.reveal(button)
    def open_menu():
        if not ex.cancel_requested and not ex.done and isValid(button):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=arrow())
    QTimer.singleShot(0, open_menu)
    yield ex.wait(menu.isVisible, "Открыто меню сохранения", 10)
    state = SimpleNamespace(done=False)
    try:
        ex.set_host(menu)
        if actions is None:
            yield from _point_save_action(ex, menu, action)
            yield ex.settle(ex.presentation.timing.before_click)
        elif not action.isVisible() or not action.isEnabled() or menu.actionGeometry(action).isEmpty():
            raise RuntimeError("Save-only menu action is unavailable")
        ex.set_host(ex.selector)
        def activate():
            try:
                if not ex.cancel_requested and not ex.done and isValid(menu) and menu.isVisible():
                    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
            except Exception as error:
                owner.fail(error)
            finally:
                state.done = True
        QTimer.singleShot(0, activate)
        # The native action enters QInputDialog.exec(); the ordinary journey
        # continues there to enter the name and select the saved CV run.
        yield ex.wait(lambda: owner.dialog is not None or state.done or bool(owner.error),
                      "Запущено явное сохранение без Code", 15)
        return state
    finally:
        ex.set_host(ex.selector)
        if isValid(menu):
            menu.close()
