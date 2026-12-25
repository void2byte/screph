"""Use the real Agent composer menu in journeys and narrated demonstrations."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from shiboken6 import isValid

from .demo_gestures import _cancelled, click_widget
from .guided_tour.visibility import PositionedTarget, VisibleTarget


def activate_composer_action(ex, window, action, *, present=False):
    views = window.views
    button, menu = views.composer_menu_button, views.composer_menu
    page = button
    while page is not None and views.tabs.indexOf(page) < 0:
        page = page.parentWidget()
    if page is not None:
        views.tabs.setCurrentWidget(page)
    window.show()
    window.raise_()
    yield ex.wait(lambda: button.isVisible() and button.isEnabled(), "Agent composer tools are visible", 10)
    if action not in menu.actions() or not action.isVisible() or not action.isEnabled():
        raise AssertionError("Agent composer action is unavailable: " + action.objectName())
    if present:
        yield from ex.presentation.point(button)
    if _cancelled(ex):
        return

    def open_menu():
        if not _cancelled(ex) and isValid(button) and button.isVisible():
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    # QToolButton enters its native popup loop. Dispatch outside the journey's
    # generator so its following wait and menu gesture can continue in that loop.
    QTimer.singleShot(0, open_menu)
    cursor = ex.presentation.cursor if present else None
    previous_host = cursor.parentWidget() if cursor is not None else None

    def restore_cursor():
        if cursor is not None and isValid(cursor) and isValid(previous_host):
            cursor.set_host(previous_host)

    try:
        yield ex.wait(menu.isVisible, "Agent composer menu opened", 10)
        if _cancelled(ex):
            return
        point = lambda: menu.actionGeometry(action).center()
        if present:
            presenter = ex.presentation
            cursor.set_host(menu)

            def move(_widget):
                target = PositionedTarget(menu, point)
                seconds = cursor.point(lambda: VisibleTarget(target, menu),
                    round(presenter.timing.pointer_move * 1000), reduced_motion=cursor.reduced_motion) / 1000
                yield ex.settle(seconds)
                cursor.finish_point()
                menu.setActiveAction(action)

            yield from click_widget(presenter, menu, host=menu, move=move, position=point,
                                    before_release=restore_cursor, feedback=False)
        else:
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=point())
    finally:
        restore_cursor()
        if isValid(menu):
            menu.close()
