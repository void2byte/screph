import json
from random import Random
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from application_test_lab.guided_tour import recording as recording_module
from application_test_lab.guided_tour.movie_io import PngWriter


def _recording(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    qtbot.addWidget(host)
    host.show()
    now = [0.0]
    image = QImage(Random(0).randbytes(64 * 48 * 4), 64, 48,
                   QImage.Format.Format_RGBA8888).copy()
    capture = SimpleNamespace(image=image, bounds=QRect(0, 0, 64, 48), popups=())
    monkeypatch.setattr(recording_module, 'capture_window', lambda _host: capture)
    ex = QObject()
    ex.output, ex.host = tmp_path, host
    ex.clock = SimpleNamespace(elapsed=lambda: now[0], paused=False)
    recording = recording_module.TourRecording(ex, video=False, viewport=(64, 48), fps=12)
    recording.writer = PngWriter(tmp_path)
    return recording, now, capture


def _drain(recording, qtbot):
    qtbot.waitUntil(lambda: recording.writer.queue.unfinished_tasks == 0)


def test_static_video_uses_periodic_keyframes_with_exact_duration(qtbot, tmp_path, monkeypatch):
    recording, now, _ = _recording(qtbot, tmp_path, monkeypatch)
    recording.start_step({'id': 'hold'}, 'Still visible', record=True)
    _drain(recording, qtbot)
    try:
        for sample in range(1, 3001):
            now[0] = sample / 12
            recording._tick()
        recording.close()
    finally:
        recording.writer.close()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    paths = sorted((tmp_path / 'frames').glob('*.png'))
    assert report['writer_status'] == 'passed'
    assert report['capture_backpressure_events'] == 0
    assert report['capture_duplicate_frames'] == 2998
    assert report['frame_count'] == len(paths) == 3
    assert [frame['duration'] for frame in report['frames']] == pytest.approx([110, 110, 30])
    assert report['duration_seconds'] == report['segments'][0]['duration'] == 250
    assert report['segments'][0]['first_frame'] == 0
    assert report['segments'][0]['last_frame'] == 2
    # Real worker output proves the reduction on disk, not just in metadata.
    sizes = [path.stat().st_size for path in paths]
    assert len({path.read_bytes() for path in paths}) == 1
    assert report['bytes_written'] == sum(sizes)
    assert sum(sizes) < sizes[0] * 3001 * .0011
    assert (tmp_path / 'movie.ffconcat').read_text('utf-8').count('duration ') == 3


def test_pixel_changes_metadata_and_step_cuts_preserve_audio_timeline(qtbot, tmp_path, monkeypatch):
    recording, now, capture = _recording(qtbot, tmp_path, monkeypatch)
    original = capture.image.copy()
    recording.start_step({'id': 'first'}, 'First narration', record=True)
    _drain(recording, qtbot)
    try:
        now[0] = .5
        recording._tick()
        now[0] = 1
        capture.image.setPixelColor(32, 24, QColor('red'))
        recording._tick()
        _drain(recording, qtbot)
        now[0] = 1.5
        recording._tick()
        now[0] = 2
        capture.image = original
        recording._tick()
        _drain(recording, qtbot)
        now[0] = 3
        recording.end_step()
        now[0] = 9
        recording.start_step({'id': 'omitted'}, '', record=False)
        now[0] = 10
        recording.start_step({'id': 'second'}, 'Second narration', record=True)
        _drain(recording, qtbot)
        now[0] = 10.25
        audio = tmp_path / 'speech.wav'
        audio.write_bytes(b'local narration fixture')
        recording.start_audio(audio, source_start=.125)
        now[0] = 10.5
        capture.bounds = QRect(1, 0, 64, 48)
        recording._tick()
        _drain(recording, qtbot)
        now[0] = 11
        recording.end_audio()
        now[0] = 11.5
        recording.close()
    finally:
        recording.writer.close()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    frames = report['frames']
    assert report['capture_duplicate_frames'] == 2
    assert report['frame_count'] == 5
    assert [frame['duration'] for frame in frames] == pytest.approx([1, 1, 1, .5, 1])
    assert report['duration_seconds'] == 4.5
    assert [(step['id'], step['first_frame'], step['last_frame'], step['duration'])
            for step in report['segments']] == [('first', 0, 2, 3), ('second', 3, 4, 1.5)]
    assert report['segments'][1]['cut_before'] is True
    pixels = [(tmp_path / frame['file']).read_bytes() for frame in frames]
    assert pixels[0] != pixels[1]
    assert pixels[0] == pixels[2] == pixels[3] == pixels[4]
    assert frames[3]['capture_bounds'] == [0, 0, 64, 48]
    assert frames[4]['capture_bounds'] == [1, 0, 64, 48]
    clip, = report['audio_clips']
    assert clip['start'] == 3.25
    assert clip['duration'] == .75
    assert clip['source_start'] == .125
    assert (tmp_path / clip['file']).read_bytes() == audio.read_bytes()
    assert '00:00:03,000 --> 00:00:04,500' in (tmp_path / 'subtitles.ru.srt').read_text('utf-8')


def test_late_close_splits_hold_without_shortening_time(qtbot, tmp_path, monkeypatch):
    recording, now, _ = _recording(qtbot, tmp_path, monkeypatch)
    recording.start_step({'id': 'hold'}, '', record=True)
    _drain(recording, qtbot)
    now[0] = 250.5
    try:
        recording.close()
    finally:
        recording.writer.close()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    assert report['writer_status'] == 'passed'
    assert [frame['duration'] for frame in report['frames']] == [120, 120, 10.5]
    assert report['duration_seconds'] == report['segments'][0]['duration'] == 250.5
    assert report['segments'][0]['last_frame'] == 2
    assert len({(tmp_path / frame['file']).read_bytes() for frame in report['frames']}) == 1


def test_late_close_writer_failure_is_reported_and_stopped(qtbot, tmp_path, monkeypatch):
    recording, now, _ = _recording(qtbot, tmp_path, monkeypatch)
    recording.start_step({'id': 'hold'}, '', record=True)
    _drain(recording, qtbot)
    recording.writer.max_bytes = recording.writer.bytes_written
    now[0] = 250.5
    with pytest.raises(RuntimeError, match='Превышен лимит размера кадров фильма'):
        recording.close()
    assert not recording.writer.thread.is_alive()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    assert report['writer_status'] == 'failed'
    assert 'Превышен лимит размера кадров фильма' in report['error']


def test_changed_frame_after_long_capture_gap_is_retained(qtbot, tmp_path, monkeypatch):
    recording, now, capture = _recording(qtbot, tmp_path, monkeypatch)
    recording.start_step({'id': 'hold'}, '', record=True)
    _drain(recording, qtbot)
    now[0] = 250
    capture.image.setPixelColor(32, 24, QColor('red'))
    try:
        recording._tick()
        now[0] = 251
        recording.close()
    finally:
        recording.writer.close()
    report = json.loads((tmp_path / 'movie.json').read_text('utf-8'))
    assert report['writer_status'] == 'passed'
    assert [frame['duration'] for frame in report['frames']] == [120, 120, 10, 1]
    assert report['duration_seconds'] == report['segments'][0]['duration'] == 251
    pixels = [(tmp_path / frame['file']).read_bytes() for frame in report['frames']]
    assert pixels[0] == pixels[1] == pixels[2]
    assert pixels[2] != pixels[3]
