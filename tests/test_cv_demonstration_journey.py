"""The Test Lab adapter selects only the finite existing practice lessons."""

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.journeys.cv_demonstration import _exercise, _link_playback_clock, _native_speed


@pytest.mark.parametrize("method_id", ("Edges", "Color", "AdaptiveThreshold"))
def test_cv_demonstration_selects_an_existing_practice_lesson(method_id):
    assert _exercise(method_id).method_id == method_id


def test_cv_demonstration_rejects_unknown_lesson_and_preserves_selected_speed():
    with pytest.raises(StopIteration):
        _exercise("not-a-method")
    assert _native_speed(25) == 0.25
    assert _native_speed(125) == 1.25
    assert _native_speed(100) == 1.0
    assert _native_speed(200) == 2.0


def test_native_pause_resumes_active_clock_before_resuming_narration(qtbot):
    now = [10.0]
    clock = ActiveClock(now=lambda: now[0])

    class Playback(QObject):
        changed = Signal()

        def __init__(self):
            super().__init__()
            self.state = "narrating"
            self.pause_clock_state = self.resume_clock_state = None

        def pause(self):
            self.pause_clock_state = clock.paused
            self.state = "paused"
            self.changed.emit()

        def play(self):
            self.resume_clock_state = clock.paused
            self.state = "narrating"
            self.changed.emit()

    dialog = QWidget()
    qtbot.addWidget(dialog)
    dialog.play = QPushButton(dialog)
    dialog.pause = QPushButton(dialog)
    dialog.playback = Playback()
    dialog.play_prepared = 0

    def native_play():
        dialog.play_prepared += 1
        dialog.playback.play()

    dialog._play = native_play
    # Match PracticeDemonstration's original connection: the adapter must
    # replace this slot, never add a second direct playback invocation.
    dialog.play.clicked.connect(dialog._play)
    dialog.pause.clicked.connect(dialog.playback.pause)
    _link_playback_clock(type("Execution", (), {"clock": clock})(), dialog)

    now[0] = 12.0
    dialog.pause.click()
    assert dialog.playback.pause_clock_state is True
    assert clock.paused
    now[0] = 17.0
    dialog.play.click()
    assert dialog.playback.resume_clock_state is False
    assert dialog.play_prepared == 1
    assert not clock.paused
    now[0] = 18.0
    assert clock.elapsed() == 3.0


def test_adapter_drains_jobs_before_closing_and_reports_cleanup_failure(qtbot, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    from PySide6.QtWidgets import QDialog
    from application_test_lab.journeys.cv_demonstration import CVDemonstrationExecution
    from application_test_lab.journeys.base import LiveJourneyExecution

    calls = []
    jobs = NS(is_running=True)
    demo = QDialog()
    qtbot.addWidget(demo)
    demo._disposed = False
    demo.panel = NS(context_ports=NS(jobs=jobs))
    demo.playback = NS(stop=lambda: calls.append('cancel'))
    demo.show()
    ex = CVDemonstrationExecution(NS(workspace_root=tmp_path), scenario_id='demo.cv-practice-edges',
                                  parameters={'method_id': 'Edges', 'record_video': True},
                                  journey=lambda ex: None)
    ex.output.mkdir(parents=True)
    ex.cv_demo = demo
    ex.cv_presentation = NS(close=lambda: calls.append('presentation'))

    def finish_base(self, *args, **kwargs):
        self.done = True
        calls.append('base')
        self.failed.emit('restore failed', '')

    monkeypatch.setattr(LiveJourneyExecution, '_finish', finish_base)
    ex._finish('cancelled')
    assert calls == ['cancel']
    assert demo.isVisible()
    jobs.is_running = False
    qtbot.waitUntil(lambda: ex.done, timeout=1000)
    assert calls == ['cancel', 'presentation', 'base']
    assert not demo.isVisible()
    report = json.loads((ex.output / 'tour-report.json').read_text('utf-8'))
    assert report['status'] == 'failed' and report['error'] == 'restore failed'
