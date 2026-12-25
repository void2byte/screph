from pathlib import Path

import cv2
import numpy as np
import pytest

from screen_selector.capture.application import media_import


class _Capture:
    def __init__(self, *, seek_ok=True, seek_offset=0, read_advance=1):
        self.position = 0
        self.seek_ok = seek_ok
        self.seek_offset = seek_offset
        self.read_advance = read_advance
        self.reads = 0
        self.grabs = 0
        self.released = False

    def isOpened(self):
        return not self.released

    def set(self, prop, index):
        assert prop == cv2.CAP_PROP_POS_FRAMES
        if self.seek_ok:
            self.position = index + self.seek_offset
        return self.seek_ok

    def get(self, prop):
        assert prop == cv2.CAP_PROP_POS_FRAMES
        return self.position

    def read(self):
        self.reads += 1
        pixels = np.full((4, 6, 3), int(self.position) * 10, dtype=np.uint8)
        self.position += self.read_advance
        return True, pixels

    def grab(self):
        self.grabs += 1
        self.position += 1
        return True

    def release(self):
        self.released = True


def _decode(worker, *, index=10, generation=1):
    worker.decode({
        "job_id": 7, "request_id": 10, "source_generation": generation,
        "purpose": "preview", "source_path": "clip.avi",
        "global_frame_index": index, "local_frame_index": index, "backend": "auto",
    })


@pytest.mark.parametrize("seek_ok,offset", [(False, 0), (True, -1)])
def test_seek_failure_or_wrong_position_never_publishes_a_mislabelled_image(monkeypatch, seek_ok, offset):
    capture = _Capture(seek_ok=seek_ok, seek_offset=offset)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)
    _decode(worker)
    result = results[0]
    assert not result.success and result.image is None
    assert (result.local_frame_index, result.source_generation, result.request_id) == (10, 1, 10)
    assert capture.reads == 0 and capture.released


def test_bad_read_cursor_is_discarded_and_next_request_reopens(monkeypatch):
    bad = _Capture(read_advance=2)
    good = _Capture()
    captures = iter((bad, good))
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: next(captures))
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)
    _decode(worker, index=0)
    _decode(worker, index=0)
    worker.close_session()
    assert not results[0].success and results[0].image is None
    assert results[1].success and not results[1].session_reused
    assert bad.released and good.released


def test_new_source_generation_reopens_same_path(monkeypatch):
    opened = []
    def open_capture(*args):
        capture = _Capture()
        opened.append(capture)
        return capture
    monkeypatch.setattr(cv2, "VideoCapture", open_capture)
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)
    _decode(worker, index=0, generation=1)
    _decode(worker, index=1, generation=2)
    worker.close_session()
    assert len(opened) == 2 and all(capture.released for capture in opened)
    assert all(result.success and not result.session_reused for result in results)


def test_cancellation_during_forward_grab_closes_cursor_without_read(monkeypatch):
    capture = _Capture()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    monkeypatch.setattr(media_import, "_current_thread_interrupted", lambda: capture.grabs > 0)
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)
    _decode(worker, index=0)
    _decode(worker, index=4)
    assert results[0].success
    assert not results[1].success and results[1].image is None
    assert "отменено" in results[1].error_message
    assert capture.reads == 1 and capture.grabs == 1 and capture.released


def test_trimmed_import_first_frame_uses_the_same_position_contract(monkeypatch):
    capture = _Capture(seek_ok=False)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    with pytest.raises(RuntimeError, match="could not seek"):
        media_import._decode_video_frame(Path("clip.avi"), 10, backend="auto")
    assert capture.reads == 0 and capture.released


def test_real_video_pixels_follow_forward_backward_and_repeated_ordinals(tmp_path):
    path = tmp_path / "identity.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 5.0, (32, 24))
    assert writer.isOpened()
    try:
        for ordinal in range(6):
            writer.write(np.full((24, 32, 3), ordinal * 40, np.uint8))
    finally:
        writer.release()
    session = media_import._VideoDecodeSession()
    try:
        for ordinal in (0, 2, 1, 5, 0, 0):
            image, _ = session.decode(path, ordinal, backend="auto")
            assert abs(image.pixelColor(4, 4).red() - ordinal * 40) <= 3
    finally:
        session.close()
