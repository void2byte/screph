import json
from queue import Queue
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from application_test_lab.guided_tour.recording import TourRecording


def test_busy_writer_defers_capture_and_preserves_elapsed_video_time(qtbot, tmp_path):
    host = QWidget()
    host.resize(320, 240)
    qtbot.addWidget(host)
    host.show()
    now = [0.0]
    ex = QObject()
    ex.output, ex.host = tmp_path, host
    ex.clock = SimpleNamespace(elapsed=lambda: now[0], paused=False)
    recording = TourRecording(ex, video=False, viewport=(320, 240), fps=24)
    pending = Queue(maxsize=1)
    recording.writer = SimpleNamespace(
        queue=pending, error='', bytes_written=0, close=lambda: None,
        submit=lambda *frame: pending.put_nowait(frame),
    )
    recording.start_step({'id': 'first'}, 'Narration', record=True)
    assert len(recording.frames) == 1
    now[0] = .2
    recording._tick()
    assert len(recording.frames) == 1 and not recording.error
    pending.get_nowait()
    now[0] = .4
    host.setStyleSheet('background-color: red')
    recording._tick()
    now[0] = .6
    recording.close()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    assert report['writer_status'] == 'passed'
    assert report['capture_backpressure_events'] == 1
    assert report['frame_count'] == 2
    assert report['frames'][0]['duration'] == pytest.approx(.4)
    assert report['duration_seconds'] == pytest.approx(.6)


def test_first_capture_latency_is_preserved_across_recording_cuts(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    qtbot.addWidget(host)
    host.show()
    now = [0.0]
    grab = host.grab

    def slow_grab():
        now[0] += .04
        return grab()

    monkeypatch.setattr(host, 'grab', slow_grab)
    ex = QObject()
    ex.output, ex.host = tmp_path, host
    ex.clock = SimpleNamespace(elapsed=lambda: now[0], paused=False)
    recording = TourRecording(ex, video=False, viewport=(320, 240))
    recording.writer = SimpleNamespace(queue=Queue(), submit=lambda *args: None)
    recording.start_step({'id': 'first'}, '', record=True)
    now[0] = 1.0
    recording.end_step()
    recording.start_step({'id': 'second'}, '', record=True)
    now[0] = 2.0
    recording.end_step()
    assert sum(s['duration'] for s in recording.segments) == pytest.approx(2.0)
