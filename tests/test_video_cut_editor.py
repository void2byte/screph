from pathlib import Path
import sys
import time

import pytest
from utils.ffmpeg_runtime import FFmpegResolutionError, resolve_ffmpeg_executable

from screen_selector.capture.application.video_cut_editor import (
    TimelineVideoExportRequest,
    VideoCutBatchItem,
    cut_video_batch,
    VideoCutEditor,
    VideoCutCancelledError,
    VideoCutError,
    VideoCutRange,
    VideoCutRequest,
    VideoCutResult,
    kept_video_ranges,
    normalize_video_cut_ranges,
)


def test_ffmpeg_wait_drains_large_errors_and_reports_actual_frames():
    process = VideoCutEditor._start_ffmpeg_process([
        sys.executable, "-c",
        "import sys; sys.stderr.write('x' * 400000); "
        "print('frame=7\\nprogress=end', flush=True)",
    ])
    progress = []
    deadline = time.monotonic() + 10
    VideoCutEditor._wait_for_ffmpeg(
        process, expected_frames=7,
        progress_callback=lambda current, total: progress.append((current, total)),
        cancel_check=lambda: time.monotonic() >= deadline,
    )
    assert progress[-1] == (7, 7)
    assert process.poll() == 0
    assert process.stdout.closed and process.stderr.closed


@pytest.mark.parametrize("early_end", [False, True])
def test_ffmpeg_wait_can_cancel_silent_or_unfinished_process(early_end):
    process = VideoCutEditor._start_ffmpeg_process([
        sys.executable, "-c",
        ("print('frame=7\\nprogress=end', flush=True); " if early_end else "")
        + "import time; time.sleep(20)",
    ])
    start = time.monotonic()
    with pytest.raises(VideoCutCancelledError):
        VideoCutEditor._wait_for_ffmpeg(
            process, expected_frames=7,
            cancel_check=lambda: time.monotonic() - start >= 0.2,
        )
    assert time.monotonic() - start < 5
    assert process.poll() is not None
    assert process.stdout.closed and process.stderr.closed


def test_ffmpeg_success_with_incomplete_frames_is_rejected():
    process = VideoCutEditor._start_ffmpeg_process([
        sys.executable, "-c", "print('frame=2\\nprogress=end', flush=True)",
    ])
    with pytest.raises(VideoCutError, match="produced 2 frames; expected 7"):
        VideoCutEditor._wait_for_ffmpeg(process, expected_frames=7)


def test_video_publication_preserves_existing_destination_on_race_or_failure(tmp_path, monkeypatch):
    output = tmp_path / "output.mp4"
    output.write_bytes(b"original")
    staging = VideoCutEditor._temporary_output_path(output)
    staging.write_bytes(b"replacement")
    with pytest.raises(FileExistsError):
        VideoCutEditor._publish_output(staging, output, overwrite=False)
    assert output.read_bytes() == b"original"
    assert staging.read_bytes() == b"replacement"

    def fail_replace(*_):
        raise PermissionError("destination is in use")

    monkeypatch.setattr("utils.file_publication.os.replace", fail_replace)
    with pytest.raises(PermissionError):
        VideoCutEditor._publish_output(staging, output, overwrite=True)
    assert output.read_bytes() == b"original"


def test_video_cut_range_helpers_normalize_and_build_kept_ranges():
    delete_ranges = normalize_video_cut_ranges(
        [(4, 2), (3, 5), (20, 25), (-3, 0)],
        frame_count=10,
    )

    assert delete_ranges == (VideoCutRange(0, 0), VideoCutRange(2, 5))
    assert kept_video_ranges(delete_ranges, frame_count=8) == (
        VideoCutRange(1, 1),
        VideoCutRange(6, 7),
    )


def test_video_cut_editor_uses_lossless_encoding_for_mp4():
    editor = VideoCutEditor()

    assert editor._codec_name_for_output(Path("cut.mp4")) == "libx264"
    assert editor._ffmpeg_video_encoding_args(Path("cut.mp4")) == [
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "0",
        "-pix_fmt",
        "yuv420p",
    ]


def test_video_cut_batch_runs_items_and_reports_result(tmp_path: Path, monkeypatch):
    source_path = tmp_path / "source.mp4"
    output_path = tmp_path / "source_cut.mp4"
    source_path.write_bytes(b"placeholder")
    requests = []

    def _fake_cut_video(
        self,
        request,
        *,
        progress_callback=None,
        cancel_check=None,
    ):
        requests.append(request)
        assert cancel_check is not None
        assert cancel_check() is False
        if progress_callback is not None:
            progress_callback(1, request.frame_count)
            progress_callback(request.frame_count, request.frame_count)
        return VideoCutResult(
            output_path=request.output_path,
            manifest_path=None,
            kept_ranges=(VideoCutRange(0, 0), VideoCutRange(3, 4)),
            deleted_ranges=request.delete_ranges,
            deleted_frame_count=2,
            output_frame_count=3,
            warnings=("audio_not_preserved",),
        )

    monkeypatch.setattr(VideoCutEditor, "cut_video", _fake_cut_video)

    items = (
            VideoCutBatchItem(
                source_key="source-key",
                source_label="source.mp4",
                request=VideoCutRequest(
                    source_path=source_path,
                    output_path=output_path,
                    delete_ranges=(VideoCutRange(1, 2),),
                    fps=5.0,
                    frame_count=5,
                ),
            ),
    )
    progress_events = []
    result = cut_video_batch(items, progress_callback=progress_events.append, cancel_check=lambda: False)

    assert len(requests) == 1
    assert any(event.get("event") == "source_progress" for event in progress_events)
    assert result.success is True
    assert result.items[0].source_key == "source-key"
    assert result.items[0].result.output_frame_count == 3


def test_video_cut_editor_cuts_middle_range_to_new_file(tmp_path: Path):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")

    source_path = tmp_path / "source.mp4"
    output_path = tmp_path / "source_cut.mp4"
    _create_pyav_test_video(av, np, source_path, frame_count=5)

    result = VideoCutEditor().cut_video(
        VideoCutRequest(
            source_path=source_path,
            output_path=output_path,
            delete_ranges=(VideoCutRange(1, 2),),
            fps=5.0,
            frame_count=5,
            codec_policy="frame_accurate_reencode",
        )
    )

    assert source_path.exists()
    assert output_path.exists()
    assert result.deleted_frame_count == 2
    assert result.output_frame_count == 3
    assert result.manifest_path is not None
    assert result.manifest_path.exists()
    assert _decode_frame_count(av, output_path) == 3


@pytest.fixture
def ffmpeg_executable(monkeypatch):
    try:
        executable = resolve_ffmpeg_executable()
    except FFmpegResolutionError as exc:
        pytest.skip(str(exc))
    monkeypatch.setenv("SCREPH_FFMPEG_EXE", executable)
    return executable


def test_video_cut_editor_ffmpeg_backend_cuts_middle_range_to_new_file(
    tmp_path: Path,
    ffmpeg_executable,
):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")

    source_path = tmp_path / "source.mp4"
    output_path = tmp_path / "source_cut.mp4"
    _create_pyav_test_video(av, np, source_path, frame_count=6)
    progress_events = []

    result = VideoCutEditor().cut_video(
        VideoCutRequest(
            source_path=source_path,
            output_path=output_path,
            delete_ranges=(VideoCutRange(1, 3),),
            fps=5.0,
            frame_count=6,
            codec_policy="ffmpeg_frame_accurate_reencode",
        ),
        progress_callback=lambda current, total: progress_events.append(
            (current, total)
        ),
    )

    assert source_path.exists()
    assert output_path.exists()
    assert result.deleted_frame_count == 3
    assert result.output_frame_count == 3
    assert result.manifest_path is not None
    assert result.manifest_path.exists()
    assert progress_events
    assert progress_events[-1] == (3, 3)
    assert _decode_frame_count(av, output_path) == 3
    source_frames = _decode_rgb_frames(av, source_path)
    output_frames = _decode_rgb_frames(av, output_path)
    expected_frames = [source_frames[index] for index in (0, 4, 5)]
    assert len(output_frames) == len(expected_frames)
    for actual, expected in zip(output_frames, expected_frames):
        difference = np.abs(
            actual.astype(np.int16) - expected.astype(np.int16)
        )
        assert float(difference.mean()) <= 1.0
        assert int(difference.max()) <= 4


def test_video_cut_editor_exports_virtual_timeline_segments(
    tmp_path: Path,
    ffmpeg_executable,
):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")

    source_path = tmp_path / "source.mp4"
    output_path = tmp_path / "timeline.mp4"
    _create_pyav_test_video(av, np, source_path, frame_count=8)
    progress_events = []

    result_path = VideoCutEditor().export_timeline_video(
        TimelineVideoExportRequest(
            output_path=output_path,
            clips=(
                {
                    "source_kind": "video_file",
                    "source_path": str(source_path),
                    "source_start_frame": 0,
                    "frame_count": 2,
                },
                {
                    "source_kind": "video_file",
                    "source_path": str(source_path),
                    "source_start_frame": 5,
                    "frame_count": 3,
                },
            ),
            fps=5.0,
        ),
        progress_callback=lambda current, total: progress_events.append(
            (current, total)
        ),
    )

    assert result_path == output_path
    assert source_path.exists()
    assert _decode_frame_count(av, output_path) == 5
    assert progress_events[-1] == (5, 5)
    source_frames = _decode_rgb_frames(av, source_path)
    output_frames = _decode_rgb_frames(av, output_path)
    expected_frames = [source_frames[index] for index in (0, 1, 5, 6, 7)]
    assert len(output_frames) == len(expected_frames)
    for actual, expected in zip(output_frames, expected_frames):
        difference = np.abs(
            actual.astype(np.int16) - expected.astype(np.int16)
        )
        assert float(difference.mean()) <= 1.0
        assert int(difference.max()) <= 4


def _create_pyav_test_video(av, np, path: Path, *, frame_count: int) -> None:
    try:
        container = av.open(str(path), mode="w")
        stream = container.add_stream("mpeg4", rate=5)
        stream.width = 32
        stream.height = 24
        stream.pix_fmt = "yuv420p"
        for index in range(frame_count):
            array = np.zeros((24, 32, 3), dtype=np.uint8)
            array[:, :, 0] = 20 + index * 20
            array[:, :, 1] = 80
            array[:, :, 2] = 140
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            frame = frame.reformat(width=32, height=24, format="yuv420p")
            frame.pts = None
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
        container.close()
    except Exception as exc:
        pytest.skip(f"PyAV test video encoder unavailable: {exc}")


def _decode_frame_count(av, path: Path) -> int:
    container = av.open(str(path))
    try:
        return sum(1 for _frame in container.decode(video=0))
    finally:
        container.close()


def _decode_rgb_frames(av, path: Path):
    container = av.open(str(path))
    try:
        return [
            frame.to_ndarray(format="rgb24")
            for frame in container.decode(video=0)
        ]
    finally:
        container.close()
