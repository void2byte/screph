"""Applied receipt feedback stays visual, bounded and cancellable."""

from threading import Thread
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QScrollArea, QWidget
from shiboken6 import delete, isValid

from ui_common.action_presentation import ActionPresentation, ActionPresentationStep, MAX_STEPS, MAX_TEXT
from ui_common.demo_timing import DemoTiming
from ui_common.highlight_overlay import visible_widget_global_rect


def surface(qtbot):
    host = QWidget()
    host.resize(520, 360)
    qtbot.addWidget(host)
    scroll = QScrollArea(host)
    scroll.setGeometry(20, 50, 340, 250)
    content = QWidget()
    content.resize(600, 900)
    button = QPushButton("Target", content)
    button.setGeometry(60, 100, 100, 40)
    scroll.setWidget(content)
    editor = QLineEdit(host)
    editor.setGeometry(20, 5, 160, 30)
    host.show()
    qtbot.waitExposed(host)
    return host, scroll, button, editor


def timing(hold=.15):
    return DemoTiming().with_overrides(reason="Focused visual lifecycle regression", pointer_move=.02,
                                       pointer_min_move=.01, feedback=hold, reading_multiplier=0)


def step(host, target, text="mode: old → new", **kwargs):
    return ActionPresentationStep(host, lambda: target, text, **kwargs)


def test_receipt_feedback_tracks_scroll_and_preserves_focus_without_input(qtbot):
    host, scroll, button, editor = surface(qtbot)
    host.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is editor)
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing(2))
    presenter.present([step(host, button)])
    cursor, caption = presenter.cursor, presenter.caption
    original = cursor.target_rect
    pointer = QPoint(cursor.position.toPoint())
    assert caption.text() == "mode: old → new"
    assert cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert caption.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert caption.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert caption.textFormat() == Qt.TextFormat.PlainText
    assert QApplication.focusWidget() is editor and clicks == []
    scroll.verticalScrollBar().setValue(50)
    qtbot.waitUntil(lambda: cursor.target_rect == original.translated(0, -50))
    assert cursor.position.toPoint() == pointer
    assert caption.isVisible() and host.rect().contains(caption.geometry())
    assert QApplication.focusWidget() is editor and clicks == []
    presenter.cancel()
    assert not presenter.active and not cursor._highlight_timer.isActive()
    assert not caption.isVisible()


def test_reveal_resolves_rebuilt_visible_target_after_layout_change(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    button.hide()
    resolved = [button]
    def reveal():
        button.show()
        button.move(button.pos()+QPoint(35, 15))
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing())
    shown = []
    presenter.step_presented.connect(lambda index, cue: shown.append((index, cue.text)))
    presenter.present([ActionPresentationStep(host, lambda: resolved[0], "rules: old → new", reveal=reveal)])
    expected = visible_widget_global_rect(button, host).translated(-host.mapToGlobal(QPoint()))
    assert presenter.cursor.target_rect == expected
    assert shown == [(0, "rules: old → new")]
    qtbot.waitUntil(lambda: not presenter.active)


def test_each_new_receipt_replaces_queue_and_cancel_during_step_cannot_restart(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, timing=timing(.12))
    shown = []
    presenter.step_presented.connect(lambda index, cue: shown.append(cue.text))
    presenter.present([step(host, button, "old first"), step(host, button, "old second")])
    presenter.present([step(host, button, "new first"), step(host, button, "new second")])
    presenter.step_presented.connect(lambda index, cue: presenter.cancel() if cue.text == "new second" else None)
    qtbot.waitUntil(lambda: not presenter.active)
    assert shown == ["old first", "new first", "new second"]
    assert not presenter._timer.isActive() and presenter.cursor is None and presenter.caption is None
    assert not presenter._queue


def test_stale_guard_is_checked_during_hold_and_skips_stale_receipts(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    current = [True]
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing(2))
    shown = []
    presenter.step_presented.connect(lambda index, cue: shown.append(cue.text))
    presenter.present([step(host, button, "already stale", is_current=lambda: False),
                       step(host, button, "current", is_current=lambda: current[0]),
                       step(host, button, "next")])
    assert shown == ["current"]
    current[0] = False
    qtbot.waitUntil(lambda: shown == ["current", "next"])
    assert presenter.caption.text() == "next"
    presenter.cancel()


def test_deleted_target_host_and_presentation_owner_are_safe(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    owner = QObject()
    presenter = ActionPresentation(owner, reduced_motion=True, timing=timing(2))
    presenter.present([step(host, button)])
    old_cursor = presenter.cursor
    delete(button)
    qtbot.waitUntil(lambda: not presenter.active)
    assert not isValid(old_cursor) or not old_cursor.isVisible()
    presenter.present([step(host, button)])
    assert not presenter.active
    target = QPushButton("new", host)
    target.setGeometry(200, 15, 100, 30)
    target.show()
    presenter.present([step(host, target)])
    delete(host)
    qtbot.waitUntil(lambda: not presenter.active)
    other, _scroll, target, _editor = surface(qtbot)
    presenter.present([step(other, target)])
    cursor = presenter.cursor
    delete(owner)
    qtbot.waitUntil(lambda: not isValid(cursor) or not cursor.isVisible())
    assert not isValid(presenter) and not presenter.active


def test_reduced_motion_bounds_sequence_and_caption_plain_text(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing(.001))
    shown = []
    presenter.step_presented.connect(lambda index, cue: shown.append((index, cue.text)))
    presenter.present(step(host, button, "<b>old → new</b>"+"x"*700) for _ in range(100))
    assert presenter.cursor.reduced_motion and not presenter.cursor.timer.isActive()
    assert presenter.caption.textFormat() == Qt.TextFormat.PlainText
    assert len(presenter.caption.text()) == MAX_TEXT
    qtbot.waitUntil(lambda: not presenter.active, timeout=3000)
    assert len(shown) == MAX_STEPS and shown[-1][0] == MAX_STEPS-1


def test_presentation_rejects_worker_thread_without_touching_ui(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host)
    errors = []
    def worker():
        try:
            presenter.present([step(host, button)])
        except RuntimeError as error:
            errors.append(str(error))
    thread = Thread(target=worker)
    thread.start()
    thread.join(timeout=2)
    assert errors == ["Action presentation requires the GUI thread"]
    assert not presenter.active and presenter.cursor is None


def test_cancellation_inside_local_resolver_does_not_emit_or_resurrect_queue(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing())
    shown, finished = [], []
    presenter.step_presented.connect(lambda *_: shown.append(True))
    presenter.finished.connect(lambda: finished.append(True))
    def resolve():
        presenter.cancel()
        return button
    presenter.present([ActionPresentationStep(host, resolve, "cancelled"), step(host, button, "queued")])
    assert shown == [] and finished == []
    assert not presenter.active and not presenter._timer.isActive()


def test_invalid_geometry_resolver_is_skipped_without_timer_failure(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    bad = SimpleNamespace(isVisible=lambda: True, rect=lambda: "invalid", mapTo=lambda *_: QPoint())
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing())
    shown = []
    presenter.step_presented.connect(lambda index, cue: shown.append(index))
    presenter.present([step(host, bad), step(host, button)])
    assert shown == [1] and presenter.active
    presenter.cancel()


def test_arrival_uses_current_geometry_and_starts_reading_after_delayed_travel(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, timing=timing(.2))
    started, settled = [], []
    presenter.step_presented.connect(lambda *_: started.append(True))
    presenter.step_settled.connect(lambda index, cue: settled.append(
        (index, cue.text, presenter.cursor.position.toPoint(), presenter.caption.isVisible())))
    presenter.present([step(host, button)])
    assert started == [True] and not settled
    # Simulate travel becoming overdue while the GUI cannot deliver timers.
    # No blocking sleep or nested event loop is needed to reproduce ordering.
    presenter.cursor.clock = SimpleNamespace(elapsed=lambda: 5000)
    button.move(button.pos()+QPoint(25, 15))
    presenter._tick()
    expected = visible_widget_global_rect(button, host).translated(-host.mapToGlobal(QPoint())).center()
    assert settled == [(0, "mode: old → new", expected, True)]
    assert presenter.active and presenter._clock.elapsed() < 50
    presenter._tick()
    assert presenter.active and len(settled) == 1
    qtbot.waitUntil(lambda: not presenter.active)
    assert len(settled) == 1


@pytest.mark.parametrize("invalidation", ["cancel", "stale", "deleted"])
def test_unfinished_travel_never_emits_arrival_after_invalidation(qtbot, invalidation):
    host, _scroll, button, _editor = surface(qtbot)
    current = [True]
    presenter = ActionPresentation(host, timing=timing(2))
    settled = []
    presenter.step_settled.connect(lambda *_: settled.append(True))
    presenter.present([step(host, button, is_current=lambda: current[0])])
    if invalidation == "cancel":
        presenter.cancel()
    elif invalidation == "stale":
        current[0] = False
    else:
        delete(button)
    qtbot.waitUntil(lambda: not presenter.active)
    qtbot.wait(60)
    assert settled == [] and presenter.caption is None and presenter.cursor is None


def test_reduced_motion_settles_once_and_signal_cancellation_clears_queue(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing())
    events = []
    presenter.step_presented.connect(lambda index, cue: events.append(("start", cue.text)))
    def arrived(index, cue):
        events.append(("settled", cue.text))
        assert presenter.cursor.position.toPoint() == presenter.cursor.target_rect.center()
        presenter.cancel()
    presenter.step_settled.connect(arrived)
    presenter.present([step(host, button, "first"), step(host, button, "never")])
    qtbot.wait(60)
    assert events == [("start", "first"), ("settled", "first")]
    assert not presenter.active and not presenter._timer.isActive()
    assert presenter.cursor is None and presenter.caption is None


def test_new_receipt_inside_arrival_signal_replaces_old_queue(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, reduced_motion=True, timing=timing(.02))
    settled = []
    def arrived(index, cue):
        settled.append(cue.text)
        if cue.text == "old":
            presenter.present([step(host, button, "replacement"), step(host, button, "next")])
    presenter.step_settled.connect(arrived)
    presenter.present([step(host, button, "old"), step(host, button, "discarded")])
    assert presenter.caption.text() == "replacement"
    qtbot.waitUntil(lambda: not presenter.active)
    assert settled == ["old", "replacement", "next"]


def test_replacing_travelling_receipt_cannot_emit_old_arrival(qtbot):
    host, _scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, timing=timing(.05))
    settled = []
    presenter.step_settled.connect(lambda index, cue: settled.append(cue.text))
    presenter.present([step(host, button, "old"), step(host, button, "discarded")])
    presenter.present([step(host, button, "replacement")])
    qtbot.waitUntil(lambda: not presenter.active)
    assert settled == ["replacement"]


def test_target_scrolled_out_before_arrival_skips_without_unbounded_hold(qtbot):
    host, scroll, button, _editor = surface(qtbot)
    presenter = ActionPresentation(host, timing=timing(2))
    settled = []
    presenter.step_settled.connect(lambda *_: settled.append(True))
    presenter.present([step(host, button)])
    scroll.verticalScrollBar().setValue(400)
    qtbot.waitUntil(lambda: not presenter.active)
    assert settled == [] and presenter.caption is None
