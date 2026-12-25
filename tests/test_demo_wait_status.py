"""Operational waits remain real while their silent intervals become visible."""
from types import SimpleNamespace as NS

from PySide6.QtWidgets import QWidget

from application_test_lab.execution import ScenarioExecution
from application_test_lab.ui.demo_wait_status import update_wait_status


def setup(qtbot, *, register_host=True):
    ex = ScenarioExecution()
    ex.scenario_id, ex.parameters, ex.final_evidence = "demo.test", {}, {}
    ex.host = QWidget()
    ex.host.resize(700, 450)
    if register_host:
        qtbot.addWidget(ex.host)
    ex.host.show()
    now = [2.]
    ex.clock = NS(elapsed=lambda: now[0])
    ex.demo_narration = NS(busy=False)
    return ex, now


def present(ex, elapsed, *, completed=False, timed_hold=False):
    update_wait_status(ex, 1, "Ожидаем сохранённый результат", elapsed,
                       completed=completed, timed_hold=timed_hold)


def test_silent_operation_has_one_bounded_card_with_elapsed_and_completion_evidence(qtbot):
    ex, now = setup(qtbot)
    present(ex, 1.9)
    assert not hasattr(ex, "_demo_wait_status")
    present(ex, 2.)
    card = ex._demo_wait_status
    assert card.isVisible() and "2 с" in card.title.text()
    now[0] = 4.
    present(ex, 4.)
    assert "4 с" in card.title.text()
    assert len(ex.final_evidence["demo_silent_waits"]) == 1
    present(ex, 4., completed=True)
    row = ex.final_evidence["demo_silent_waits"][0]
    assert not card.isVisible() and row["status"] == "completed" and row["visible_seconds"] == 2.
    ex.finishing.emit()


def test_voice_and_authored_holds_suppress_wait_card_without_altering_wait(qtbot):
    ex, _ = setup(qtbot)
    present(ex, 5., timed_hold=True)
    ex.demo_narration.busy = True
    present(ex, 5.)
    assert not hasattr(ex, "_demo_wait_status")
    ex.demo_narration.busy = False
    present(ex, 5.)
    assert ex._demo_wait_status.isVisible()
    ex.demo_narration.busy = True
    present(ex, 6.)
    assert not ex._demo_wait_status.isVisible()
    assert ex.final_evidence["demo_silent_waits"][0]["end_reason"] == "presentation_resumed"
    ex.finishing.emit()


def test_wait_card_tolerates_host_deletion_and_early_clockless_wait(qtbot):
    from shiboken6 import delete
    ex, _ = setup(qtbot, register_host=False)
    clock, ex.clock = ex.clock, None
    present(ex, 10.)
    assert not hasattr(ex, "_demo_wait_status")
    ex.clock = clock
    present(ex, 10.)
    delete(ex.host)
    present(ex, 11.)
    ex.finishing.emit()
