from PySide6.QtWidgets import QWidget

from screen_selector.selector.ui.image_inspection.evidence_refresh import EvidenceRefreshScheduler


def test_hidden_reports_are_deferred_and_visible_bursts_are_coalesced(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    calls = []
    scheduler = EvidenceRefreshScheduler(panel, lambda: calls.append(1))
    for _ in range(8):
        scheduler.request()
    assert not scheduler._timer.isActive()
    panel.show()
    qtbot.waitUntil(lambda: len(calls) == 1)
    for _ in range(8):
        scheduler.request()
    qtbot.waitUntil(lambda: len(calls) == 2)
    scheduler.request()
    panel.hide()
    assert not scheduler._timer.isActive()
    assert len(calls) == 2
    panel.show()
    qtbot.waitUntil(lambda: len(calls) == 3)


def test_parent_hidden_report_refreshes_when_parent_becomes_visible(qtbot):
    parent = QWidget()
    panel = QWidget(parent)
    qtbot.addWidget(parent)
    calls = []
    scheduler = EvidenceRefreshScheduler(panel, lambda: calls.append(1))
    scheduler.request()
    parent.show()
    qtbot.waitUntil(lambda: len(calls) == 1)
    parent.hide()
    scheduler.request()
    parent.show()
    qtbot.waitUntil(lambda: len(calls) == 2)
