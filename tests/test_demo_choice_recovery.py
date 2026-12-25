"""A lost native popup may retry only before any item press was dispatched."""
from ui_common.combobox import set_combo_item_enabled
from types import SimpleNamespace
from contextlib import nullcontext

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QWidget

from application_test_lab.demo_choices import choose_combo


class _Combo(QComboBox):
    opens = 0

    def showPopup(self):
        self.opens += 1
        super().showPopup()


class _Cursor(QWidget):
    reduced_motion = True
    action_forecast = None

    def plan_action(self, *_args, **_timing):
        return None

    def intent(self, _action, **_timing):
        return nullcontext()

    def set_host(self, host):
        self.setParent(host)

    def point(self, *_args, **_kwargs):
        return 10

    def finish_point(self):
        pass

    def click_pulse(self):
        pass

    def key_pulse(self, _text):
        pass


def _surface(qtbot, hook, *, modal=False):
    host = QDialog() if modal else QWidget()
    if modal:
        host.setModal(True)
    host.resize(400, 300)
    qtbot.addWidget(host)
    combo = _Combo(host)
    combo.setGeometry(20, 20, 220, 30)
    combo.addItem("First", "first")
    combo.addItem("Required", "required")
    host.show()
    qtbot.waitExposed(host)
    cursor = _Cursor(host)
    timing = SimpleNamespace(before_click=.02, click_hold=.03, feedback=.04, pointer_move=.01,
                             key_hold=.025, key_feedback=.015)
    presenter = SimpleNamespace(host=host, cursor=cursor, timing=timing,
                                ex=SimpleNamespace(parameters={}))
    presenter._settle = lambda seconds: lambda: hook(combo, cursor, seconds, timing)

    def move(_widget):
        yield None

    return presenter, combo, move


def _run(qtbot, gestures):
    for tick in gestures:
        if callable(tick):
            tick()
        qtbot.wait(1)


def test_native_combo_popup_inside_modal_dialog_accepts_real_choice(qtbot):
    presenter, combo, move = _surface(qtbot, lambda *_args: None, modal=True)
    assert QApplication.activeModalWidget() is presenter.host
    _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.currentData() == "required"
    assert combo.opens == 1
    assert presenter.cursor.parentWidget() is presenter.host


def test_foreign_active_combo_popup_does_not_bypass_modal_owner(qtbot):
    from application_test_lab.demo_gestures import _require_modal_access

    presenter, combo, _move = _surface(qtbot, lambda *_args: None)
    modal = QDialog(presenter.host)
    modal.setModal(True)
    qtbot.addWidget(modal)
    modal.show()
    qtbot.waitExposed(modal)
    assert QApplication.activeModalWidget() is modal
    combo.showPopup()
    try:
        assert QApplication.activePopupWidget() is combo.view().window()
        with pytest.raises(RuntimeError, match="blocked by a modal"):
            _require_modal_access(combo.view().viewport())
    finally:
        combo.hidePopup()


def test_closed_control_is_resolved_after_queued_layout_change(qtbot):
    from PySide6.QtCore import QTimer
    from application_test_lab.guided_tour.visibility import input_point

    presenter, combo, _move = _surface(qtbot, lambda *_args: None)
    blocker = QWidget(presenter.host)
    blocker.setGeometry(combo.geometry())
    blocker.hide()
    activations = []

    def relayout(_index):
        activations.append(True)
        blocker.show()
        blocker.raise_()
        QTimer.singleShot(30, blocker.hide)

    combo.activated.connect(relayout)
    presenter._settle = lambda seconds: lambda: qtbot.wait(round(seconds * 1000))

    def move(widget):
        input_point(widget, presenter.host)
        yield None

    _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert activations == [True]
    assert combo.currentData() == "required" and not blocker.isVisible()


def test_popup_closed_before_press_reopens_once_and_resolves_moved_row(qtbot, capsys):
    closed = []

    def hook(combo, cursor, seconds, timing):
        if cursor.parentWidget() is combo.view().window() and seconds == timing.before_click and not closed:
            closed.append(True)
            combo.hidePopup()
            combo.insertItem(0, "Inserted while closed", "inserted")

    presenter, combo, move = _surface(qtbot, hook)
    _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 2
    assert combo.currentIndex() == 2 and combo.currentData() == "required"
    assert presenter.cursor.parentWidget() is presenter.host
    output = capsys.readouterr().out
    assert '"event": "choice_popup_closed"' in output
    assert '"attempt": 2, "model_row": 2' in output
    assert '"popup_visible": false' in output


def test_second_popup_loss_fails_without_a_third_open(qtbot):
    def hook(combo, cursor, seconds, timing):
        if cursor.parentWidget() is combo.view().window() and seconds == timing.before_click:
            combo.hidePopup()

    presenter, combo, move = _surface(qtbot, hook)
    with pytest.raises(RuntimeError, match="closed before item press"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 2
    assert combo.currentData() == "first"
    assert presenter.cursor.parentWidget() is presenter.host


def test_popup_lost_during_keyboard_open_retries_before_any_item_press(qtbot, capsys):
    closed, presses = [], []
    def hook(combo, cursor, seconds, timing):
        if seconds == timing.key_hold and not closed:
            assert combo.view().isVisible()
            closed.append(True)
            combo.hidePopup()
            combo.insertItem(0, 'Inserted after keyboard opening', 'inserted')

    presenter, combo, move = _surface(qtbot, hook)
    class PressProbe(QObject):
        def eventFilter(self, _owner, event):
            if event.type() == QEvent.Type.MouseButtonPress:
                presses.append(True)
            return False
    probe = PressProbe(combo)
    combo.view().viewport().installEventFilter(probe)
    _run(qtbot, choose_combo(presenter, combo, 'required', move=move))
    assert combo.opens == 2 and presses == [True]
    assert combo.currentData() == 'required' and combo.currentIndex() == 2
    assert presenter.cursor.parentWidget() is presenter.host
    output = capsys.readouterr().out
    assert '"stage": "keyboard_open", "opened": true' in output
    assert '"attempt": 2, "model_row": 2' in output


def test_never_opened_popup_fails_without_retry(qtbot, monkeypatch, capsys):
    def do_not_open(combo):
        combo.opens += 1

    monkeypatch.setattr(_Combo, "showPopup", do_not_open)
    presenter, combo, move = _surface(qtbot, lambda *_args: None)
    with pytest.raises(RuntimeError, match="popup did not open"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 1
    assert combo.currentData() == "first"
    output = capsys.readouterr().out
    assert '"key": "F4"' in output
    assert '"event": "click"' not in output


@pytest.mark.parametrize("missing", [False, True])
def test_retry_preserves_absent_or_disabled_semantic_choice_failure(qtbot, missing):
    closed = []

    def hook(combo, cursor, seconds, timing):
        if cursor.parentWidget() is combo.view().window() and seconds == timing.before_click and not closed:
            closed.append(True)
            combo.hidePopup()
            if missing:
                combo.removeItem(1)
            else:
                set_combo_item_enabled(combo, 1, False)

    presenter, combo, move = _surface(qtbot, hook)
    with pytest.raises(RuntimeError, match="absent" if missing else "disabled"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 2
    assert combo.currentData() == "first"


def test_failure_after_item_press_does_not_reopen(qtbot):
    presses = []

    class CloseOnPress(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.MouseButtonPress:
                presses.append(True)
                combo.hidePopup()
                return True
            return False

    presenter, combo, move = _surface(qtbot, lambda *_args: None)
    closer = CloseOnPress(combo)
    combo.view().viewport().installEventFilter(closer)
    with pytest.raises(AssertionError, match="did not accept"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert len(presses) == combo.opens == 1


def test_disabled_viewport_is_not_treated_as_a_closed_popup(qtbot):
    def hook(combo, cursor, seconds, timing):
        if cursor.parentWidget() is combo.view().window() and seconds == timing.before_click:
            combo.view().viewport().setEnabled(False)

    presenter, combo, move = _surface(qtbot, hook)
    with pytest.raises(RuntimeError, match="click target is unavailable"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 1


@pytest.mark.parametrize("missing", [False, True])
def test_absent_or_disabled_choice_never_opens(qtbot, missing):
    presenter, combo, move = _surface(qtbot, lambda *_args: None)
    if missing:
        combo.removeItem(1)
    else:
        set_combo_item_enabled(combo, 1, False)
    with pytest.raises(RuntimeError, match="absent" if missing else "disabled"):
        _run(qtbot, choose_combo(presenter, combo, "required", move=move))
    assert combo.opens == 0
