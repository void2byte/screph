"""The native Save popup must not reveal its scroll-area ancestors."""
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMenu, QScrollArea, QToolButton, QVBoxLayout, QWidget

from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from application_test_lab.ros_film.save_menu import click_save_only


@pytest.mark.parametrize("legacy_reveal", [False, True])
def test_save_only_clicks_native_action_inside_scrolled_parent(qtbot, monkeypatch, legacy_reveal):
    if legacy_reveal:
        def old_point(ex, menu, action):
            yield from ex.presentation.point(menu, position=lambda: menu.actionGeometry(action).center())
        monkeypatch.setattr("application_test_lab.ros_film.save_menu._point_save_action", old_point)
    selector = QWidget()
    selector.resize(500, 300)
    area = QScrollArea(selector)
    QVBoxLayout(selector).addWidget(area)
    panel = QWidget()
    panel.setMinimumSize(300, 700)
    area.setWidget(panel)
    button = QToolButton(panel)
    button.setText("Save")
    button.setGeometry(20, 20, 100, 35)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    menu = QMenu(button)
    action = menu.addAction("Save only")
    menu.addAction("Save and open Code")
    button.setMenu(menu)
    selector.tools_panel = SimpleNamespace(save_btn=button, save_menu=menu, save_only_action=action)
    qtbot.addWidget(selector)
    selector.show()
    qtbot.waitExposed(selector)
    deferred, triggered, errors = [], [], []
    ex = SimpleNamespace(selector=selector, parameters={"reduced_motion": True},
                         cancel_requested=False, done=False, defer=deferred.append)
    ex.cancel = lambda: setattr(ex, "cancel_requested", True)
    ex.presentation = DemoPresentation(ex, selector)
    ex.presentation.timing = ex.presentation.timing.with_overrides(
        reason="Focused native popup regression", pointer_move=0.01, before_click=0.01)
    ex.set_host = lambda host: ex.presentation.set_host(host)
    ex.wait = lambda predicate, reason, seconds: predicate
    def settle(seconds):
        end = monotonic() + seconds
        return lambda: monotonic() >= end
    ex.settle = settle
    owner = SimpleNamespace(ex=ex, dialog=None, error="", fail=errors.append)
    action.triggered.connect(lambda: triggered.append("save-only"))
    flow = click_save_only(owner)
    state = SimpleNamespace(waiting=None, finished=False, result=None)
    def advance():
        if state.waiting is not None and not state.waiting():
            return
        try:
            state.waiting = next(flow)
        except StopIteration as done:
            state.finished, state.result = True, done.value
            timer.stop()
        except Exception as error:
            errors.append(error)
            state.finished = True
            timer.stop()
    timer = QTimer(selector)
    timer.setInterval(10)
    timer.timeout.connect(advance)
    try:
        timer.start()
        qtbot.waitUntil(lambda: state.finished, timeout=5000)
        if legacy_reveal:
            assert len(errors) == 1
            assert "Область прокрутки сама находится вне кадра" in str(errors[0])
            assert not triggered
            return
        assert not errors
        assert triggered == ["save-only"]
        assert state.result.done
        assert not menu.isVisible()
        assert ex.presentation.host is selector
        assert area.verticalScrollBar().value() == 0
    finally:
        timer.stop()
        menu.close()
        flow.close()
        for cleanup in reversed(deferred):
            cleanup()
