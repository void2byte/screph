from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.capture.application.media_timing_scan import MediaTimingUnavailable, scan_video_timing
from screen_selector.capture.application.media_import import import_media_sources
from screen_selector.capture.domain.external_sources import MediaSourceSpec, MediaSourceValidationCancelled


def _vfr_video(path):
    av = pytest.importorskip("av")
    import numpy as np
    with av.open(str(path), "w") as container:
        stream = container.add_stream("ffv1", rate=25)
        stream.width, stream.height, stream.pix_fmt = 8, 6, "bgr0"
        for pts in (1000, 1040, 1160, 1200):
            frame = av.VideoFrame.from_ndarray(np.zeros((6, 8, 3), np.uint8), format="bgr24")
            frame.pts, frame.time_base = pts, Fraction(1, 1000)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def test_real_vfr_keeps_nonzero_source_clock_and_unequal_intervals(tmp_path):
    path = tmp_path / "original-vfr.mkv"
    _vfr_video(path)
    timing = scan_video_timing(path, expected_frames=4)
    assert timing.pts_ns == (1_000_000_000, 1_040_000_000, 1_160_000_000, 1_200_000_000)
    assert timing.frame_duration_ns(0) == 40_000_000
    assert timing.frame_duration_ns(1) == 120_000_000
    assert timing.source_size_bytes == path.stat().st_size


def test_scan_cancellation_and_count_bound_are_explicit(tmp_path):
    with pytest.raises(MediaSourceValidationCancelled):
        scan_video_timing(tmp_path / "does-not-open.mkv", expected_frames=3, cancelled=lambda: True)
    with pytest.raises(MediaTimingUnavailable):
        scan_video_timing(tmp_path / "does-not-open.mkv", expected_frames=3, max_frames=2)


def test_scan_cancel_mid_decode_closes_container(tmp_path, monkeypatch):
    av = pytest.importorskip("av")
    path = tmp_path / "fixture.mkv"
    path.write_bytes(b"fixture")
    closed = []
    class Container:
        streams = SimpleNamespace(video=[SimpleNamespace(codec_context=SimpleNamespace(width=8, height=6))])
        def __enter__(self):
            return self
        def __exit__(self, *_):
            closed.append(True)
        def decode(self, **_):
            for pts in (0, 40, 80):
                yield SimpleNamespace(pts=pts, duration=40, time_base=Fraction(1, 1000))
    monkeypatch.setattr(av, "open", lambda *_args, **_kwargs: Container())
    checks = iter((False, False, True))
    with pytest.raises(MediaSourceValidationCancelled):
        scan_video_timing(path, expected_frames=3, cancelled=lambda: next(checks))
    assert closed == [True]


def test_import_worker_prepares_then_reuses_unchanged_source_timing(tmp_path, monkeypatch):
    path = tmp_path / "vfr.mkv"
    _vfr_video(path)
    statuses = []
    result = import_media_sources(job_id=1, operation="replace",
        specs=[MediaSourceSpec(kind="video_file", path=str(path))], backend="auto",
        success_message="Imported", status_callback=statuses.append)
    assert result.success, result.error_message
    assert result.specs[0].frame_timing is not None
    assert result.specs[0].frame_count == 4  # Not OpenCV's nominal duration estimate.
    monkeypatch.setattr("screen_selector.capture.application.media_import.scan_video_timing",
                        lambda *_a, **_kw: pytest.fail("Unchanged timing decoded again"))
    repeated = import_media_sources(job_id=2, operation="replace", specs=result.specs,
        backend="auto", success_message="Imported", status_callback=statuses.append)
    assert repeated.success, repeated.error_message
    assert repeated.specs[0].frame_timing is result.specs[0].frame_timing


def test_timing_unavailable_is_explicit_and_not_falsely_exact(tmp_path, monkeypatch):
    path = tmp_path / "vfr.mkv"
    _vfr_video(path)
    def unavailable(*_args, **_kwargs):
        raise MediaTimingUnavailable("PyAV runtime unavailable")
    monkeypatch.setattr("screen_selector.capture.application.media_import.scan_video_timing", unavailable)
    result = import_media_sources(job_id=1, operation="replace",
        specs=[MediaSourceSpec(kind="video_file", path=str(path))], backend="auto",
        success_message="Imported", status_callback=lambda _: None)
    assert result.success, result.error_message
    assert result.specs[0].frame_timing is None
    assert result.specs[0].timing_issue == "PyAV runtime unavailable"
    assert "Исходное время некоторых видео недоступно" in result.status_message
