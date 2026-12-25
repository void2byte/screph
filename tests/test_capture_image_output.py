from dataclasses import replace
from pathlib import Path
import threading

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.capture.application.action_frame_writer import (
    ActionFrameDiskWriter,
    ActionFrameWriteJob,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.image_output import (
    prepare_image_for_output, save_new_capture_image,
)
from screen_selector.capture.domain.image_series import (
    image_series_filename, validate_image_series_filename_template,
)
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings,
    SimpleCaptureProcessor,
)


def _image():
    # Three RGB pixels require row padding in Qt's converted image.
    image = QImage(3, 2, QImage.Format_RGBA8888)
    image.fill(QColor(60, 120, 180, 255))
    return image


def _job(path, *, channel="none"):
    return ActionFrameWriteJob(
        path=str(path), image=_image(), image_format="PNG", quality=90,
        compression_level=0, grayscale=False, channel=channel, strip_alpha=True,
    )


@pytest.mark.parametrize("route", ["automatic", "series", "action"])
@pytest.mark.parametrize("channel,index", [("r", 0), ("g", 1), ("b", 2)])
def test_channel_encoding_preserves_pixels_and_row_padding(qapp, tmp_path, route, channel, index):
    source = _image()
    if route == "automatic":
        manager = FrameManager()
        manager.configure_storage(memory_limit_mb=1, output_dir=tmp_path, channel=channel)
        manager.add_frame(QPixmap.fromImage(source))
        manager.flush_storage()
        result = manager.get_frame(0).toImage()
    elif route == "series":
        settings = CaptureSettings()
        settings.output_dir = str(tmp_path)
        settings.channel = channel
        processor = SimpleCaptureProcessor(settings)
        path = processor.save_frame(QPixmap.fromImage(source))
        assert path is not None
        result = QImage(path)
    else:
        writer = ActionFrameDiskWriter()
        job = _job(tmp_path / "frame.png", channel=channel)
        try:
            assert writer.enqueue(job)
        finally:
            writer.close()
        assert writer.diagnostics()["jobs_written"] == 1
        result = QImage(job.path)

    expected = [0, 0, 0, 255]
    expected[index] = [60, 120, 180][index]
    assert not result.isNull()
    assert result.size() == source.size()
    for y in range(2):
        for x in range(3):
            assert result.pixelColor(x, y).getRgb() == tuple(expected)
            assert source.pixelColor(x, y).getRgb() == (60, 120, 180, 255)


def test_output_conversion_preserves_alpha_and_grayscale_precedence():
    source = _image()
    source.fill(QColor(60, 120, 180, 127))
    preserved = prepare_image_for_output(source, grayscale=False, channel="none", strip_alpha=False)
    stripped = prepare_image_for_output(source, grayscale=False, channel="none", strip_alpha=True)
    gray = prepare_image_for_output(source, grayscale=True, channel="r", strip_alpha=False)
    assert preserved.pixelColor(0, 0).alpha() == 127
    assert not stripped.hasAlphaChannel()
    assert gray == source.convertToFormat(QImage.Format_Grayscale8)


def test_series_numbers_every_saved_frame_and_preserves_previous_sessions(qapp, tmp_path):
    settings = CaptureSettings()
    settings.output_dir = str(tmp_path)
    settings.filename_template = "frame_{index:03d}"
    processor = SimpleCaptureProcessor(settings)
    frame = QPixmap.fromImage(_image())
    first = Path(processor.save_frame(frame))
    second = Path(processor.save_frame(frame))
    assert (first.name, second.name) == ("frame_000.png", "frame_001.png")
    assert first.parent == second.parent
    previous = first.read_bytes()
    # A stale index or duplicate request must never truncate a stored frame.
    processor.frame_index = 0
    assert processor.save_frame(frame) is None
    assert first.read_bytes() == previous
    assert processor.frame_index == 0
    processor.begin_output_series()
    third = Path(processor.save_frame(frame))
    assert third.name == first.name and third.parent != first.parent
    assert first.read_bytes() == previous


@pytest.mark.parametrize("template", [
    "../frame_{index}", r"C:\frame_{index}", "CON", "LPT1.txt", "name:stream",
    "frame_{index}\n", "{index:999999999d}", "{timestamp.__class__}",
    "{index:{timestamp}}", "{missing}", "{index!r}", "trailing.",
])
def test_filename_templates_reject_paths_devices_and_unbounded_formats(template):
    with pytest.raises(ValueError):
        validate_image_series_filename_template(template)


def test_valid_filename_and_failed_encoder_leave_no_partial_file(monkeypatch, tmp_path):
    assert image_series_filename("frame_{index:06d}", index=23, image_format="PNG") == "frame_000023.png"

    class BrokenEncoder:
        def __init__(self, output, _format):
            self.output = output

        def setCompression(self, _compression):
            pass

        def write(self, _image):
            assert self.output.write(b"partial") == 7
            return False

        def errorString(self):
            return "injected encoder failure"

    monkeypatch.setattr("screen_selector.capture.domain.image_output.QImageWriter", BrokenEncoder)
    target = tmp_path / "broken.png"
    with pytest.raises(OSError, match="encode"):
        save_new_capture_image(
            _image(), target, image_format="PNG", quality=90, compression_level=0,
        )
    assert not target.exists()


@pytest.mark.parametrize("route", ["automatic", "disk"])
def test_png_zero_means_uncompressed_and_nine_compresses_losslessly(qapp, tmp_path, route):
    source = QImage(128, 96, QImage.Format_RGB32)
    source.fill(QColor(30, 60, 90))
    sizes = []
    for level in (0, 9):
        if route == "automatic":
            manager = FrameManager()
            manager.configure_storage(memory_limit_mb=1, output_dir=tmp_path, compression_level=level)
            manager.add_frame(QPixmap.fromImage(source))
            manager.flush_storage()
            data = Path(manager.get_frame_path(0)).read_bytes()
        else:
            path = tmp_path / f"level-{level}.png"
            save_new_capture_image(
                source, path, image_format="PNG", quality=90,
                compression_level=level,
            )
            data = path.read_bytes()
        assert QImage.fromData(data).convertToFormat(source.format()) == source
        sizes.append(len(data))
    # DEFLATE stored blocks must be larger than the raw RGB image. This guards
    # the real codec output, not just a mock writer's parameter value.
    assert sizes[0] > source.width() * source.height() * 3
    assert sizes[1] < sizes[0] // 10


def test_action_writer_does_not_overwrite_existing_frame(tmp_path):
    target = tmp_path / "frame.png"
    target.write_bytes(b"original")
    writer = ActionFrameDiskWriter()
    assert writer.enqueue(_job(target))
    writer.close()
    assert target.read_bytes() == b"original"
    assert writer.diagnostics()["jobs_failed"] == 1


def test_writer_close_timeout_keeps_worker_and_drains_accepted_jobs(monkeypatch, tmp_path):
    writer = ActionFrameDiskWriter(max_queue_size=1)
    entered, release = threading.Event(), threading.Event()
    original_write = writer._write_job

    def blocked_write(job):
        entered.set()
        assert release.wait(2)
        original_write(job)

    monkeypatch.setattr(writer, "_write_job", blocked_write)
    first = _job(tmp_path / "first.png")
    second = replace(first, path=str(tmp_path / "second.png"))
    try:
        assert writer.enqueue(first)
        assert entered.wait(1)
        assert writer.enqueue(second)
        assert not writer.enqueue(first)  # queue full
        with pytest.raises(TimeoutError, match="flushing"):
            writer.flush(timeout=0.01)
        thread = writer._thread
        with pytest.raises(TimeoutError, match="closing"):
            writer.close(timeout=0.01)
        assert writer._thread is thread and thread.is_alive()
        assert not writer.enqueue(first)  # close rejects late producers
    finally:
        release.set()
        writer.close(timeout=2)
    writer.flush(timeout=0)
    assert writer.diagnostics()["jobs_written"] == 2
    assert writer.diagnostics()["jobs_dropped"] == 2
    assert not writer.diagnostics()["active"]
    assert (tmp_path / "first.png").exists()
    assert (tmp_path / "second.png").exists()
    with pytest.raises(RuntimeError, match="closed"):
        writer.start()


def test_writer_close_before_start_is_terminal_and_invalid_job_cannot_kill_worker(tmp_path):
    writer = ActionFrameDiskWriter()
    with pytest.raises(TypeError, match="ActionFrameWriteJob"):
        writer.enqueue(None)
    assert writer._thread is None
    writer.close()
    assert not writer.enqueue(_job(tmp_path / "late.png"))
    assert not (tmp_path / "late.png").exists()


def test_concurrent_writer_start_owns_one_thread(monkeypatch):
    writer = ActionFrameDiskWriter()
    entered, release = threading.Event(), threading.Event()
    original_start = threading.Thread.start
    starts = []
    errors = []

    def delayed_start(thread):
        if thread.name == "screph-action-frame-writer":
            starts.append(thread)
            entered.set()
            assert release.wait(2)
        return original_start(thread)

    def start_writer():
        try:
            writer.start()
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(threading.Thread, "start", delayed_start)
    first = threading.Thread(target=start_writer)
    second = threading.Thread(target=start_writer)
    try:
        first.start()
        assert entered.wait(1)
        second.start()
    finally:
        release.set()
        first.join(2)
        second.join(2)
        writer.close(timeout=2)
    assert not errors
    assert len(starts) == 1


def _jpeg_components(data: bytes):
    """Sampling factors of every component from the JPEG frame header."""
    position = 2
    while position + 4 <= len(data):
        marker = data[position + 1]
        length = int.from_bytes(data[position + 2:position + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            count = data[position + 9]
            return [(data[position + 11 + 3 * i] >> 4, data[position + 11 + 3 * i] & 15)
                    for i in range(count)]
        position += 2 + length
    raise AssertionError("no JPEG frame header")


def _striped_image(image_format=QImage.Format_RGB888):
    # One-pixel red and blue columns: halved colour resolution turns them purple.
    image = QImage(64, 48, image_format)
    for x in range(image.width()):
        color = QColor(220, 30, 30) if x % 2 else QColor(30, 30, 220)
        for y in range(image.height()):
            image.setPixelColor(x, y, color)
    return image


@pytest.mark.parametrize("format_name", ["JPEG", "jpg"])
@pytest.mark.parametrize("image_format", [QImage.Format_RGB888, QImage.Format_RGBA8888, QImage.Format_RGB32])
def test_jpeg_keeps_full_colour_resolution(qapp, tmp_path, format_name, image_format):
    source = _striped_image(image_format)
    path = tmp_path / "frame.jpeg"
    save_new_capture_image(source, path, image_format=format_name, quality=95, compression_level=0)
    data = path.read_bytes()
    assert _jpeg_components(data) == [(1, 1), (1, 1), (1, 1)]  # 4:4:4
    decoded = QImage(str(path)).convertToFormat(QImage.Format_RGB888)
    expected = source.convertToFormat(QImage.Format_RGB888)
    assert decoded.size() == expected.size()
    worst = max(
        abs(a - b)
        for x in range(expected.width()) for y in range(0, expected.height(), 7)
        for a, b in zip(expected.pixelColor(x, y).getRgb()[:3], decoded.pixelColor(x, y).getRgb()[:3])
    )
    # 4:2:0 at the same quality moves these pixels by more than 100 levels.
    assert worst <= 8
    # JFIF stores whole dots per inch: the density survives to the nearest one.
    assert abs(decoded.dotsPerMeterX() - source.dotsPerMeterX()) <= 20


def test_jpeg_quality_changes_the_file_and_grayscale_stays_one_component(qapp, tmp_path):
    source = QImage(96, 64, QImage.Format_RGB888)
    for x in range(source.width()):
        for y in range(source.height()):
            source.setPixelColor(x, y, QColor((x * 37 + y * 11) % 256, (x * 5 + y * 53) % 256, (x * y) % 256))
    sizes = {}
    for quality in (70, 95):
        path = tmp_path / f"q{quality}.jpeg"
        save_new_capture_image(source, path, image_format="JPEG", quality=quality, compression_level=0)
        sizes[quality] = path.stat().st_size
    assert sizes[70] < sizes[95]
    gray = prepare_image_for_output(source, grayscale=True, channel="none", strip_alpha=True)
    path = tmp_path / "gray.jpeg"
    save_new_capture_image(gray, path, image_format="JPEG", quality=95, compression_level=0)
    assert len(_jpeg_components(path.read_bytes())) == 1
    assert QImage(str(path)).format() == QImage.Format_Grayscale8


def test_a_short_jpeg_write_fails_and_leaves_no_file(qapp, tmp_path, monkeypatch):
    from screen_selector.capture.domain import image_output

    monkeypatch.setattr(image_output, "encode_capture_jpeg", lambda _image, _quality: b"x" * 64)
    monkeypatch.setattr(image_output.QFile, "write", lambda self, data: 7)
    target = tmp_path / "short.jpeg"
    with pytest.raises(OSError, match="write"):
        save_new_capture_image(_image(), target, image_format="JPEG", quality=95, compression_level=0)
    assert not target.exists()
