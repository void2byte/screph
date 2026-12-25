#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test for checking the functionality of RecordedScreenCapture.
Checks the mode of reading frames from a video file and from a folder with images.
"""

import os
import sys
import tempfile
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

# Add the path to the project root
ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "automation_runtime" / "manager_gui"))

from gui_automation.recorded_capture import (
    RecordedCaptureError,
    RecordedScreenCapture,
    RecordedSourceState,
    _ImageSequenceSource,
    _VideoSource,
    create_screen_capture,
)


def create_test_images(folder: Path, count: int = 5) -> list[Path]:
    """Creates test images in the specified folder."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(count):
        # Create an image with a unique color for each frame
        color = ((i * 50) % 256, (i * 30) % 256, (i * 70) % 256)
        img = Image.new("RGB", (320, 240), color)
        # Add the frame number to the image
        img_path = folder / f"frame_{i:04d}.png"
        img.save(img_path)
        paths.append(img_path)
    return paths


def create_test_video(video_path: Path, frame_count: int = 10) -> None:
    """Creates a test video file with OpenCV."""
    import cv2

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    out = cv2.VideoWriter(str(video_path), fourcc, 10.0, (320, 240))

    for i in range(frame_count):
        # Create a frame with a unique color
        color = ((i * 50) % 256, (i * 30) % 256, (i * 70) % 256)
        img = Image.new("RGB", (320, 240), color)
        # PIL is in RGB, OpenCV requires BGR
        frame = np.array(img)[:, :, ::-1]  # RGB -> BGR
        out.write(frame)

    out.release()


class TestImageSequenceSource:
    """Tests for _ImageSequenceSource."""

    def test_read_frames_no_loop(self):
        """Test of reading frames without looping."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            paths = create_test_images(folder, count=3)

            source = _ImageSequenceSource(paths, loop=False)

            # Read all frames
            frames = []
            for _ in range(5):  # Try to read more than there is
                frame = source.next_frame()
                if frame is None:
                    break
                frames.append(frame)

            assert len(frames) == 3, f"Ожидалось 3 кадра, получено {len(frames)}"
            print("[OK] Test of reading frames without looping passed")

    def test_read_frames_with_loop(self):
        """Test of reading frames with looping."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            paths = create_test_images(folder, count=3)

            source = _ImageSequenceSource(paths, loop=True)

            # Read more frames than there are in the folder
            frames = []
            for _ in range(7):
                frame = source.next_frame()
                assert frame is not None, "Кадр не должен быть None при зацикливании"
                frames.append(frame)

            assert len(frames) == 7, f"Ожидалось 7 кадров, получено {len(frames)}"
            print("[OK] Test of reading frames with looping passed")

    def test_empty_folder(self):
        """Test of reading from an empty folder."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            source = _ImageSequenceSource([], loop=False)

            frame = source.next_frame()
            assert frame is None, "Кадр должен быть None для пустой папки"
            print("[OK] Test of reading from an empty folder passed")

    def test_frames_are_normalized_to_rgb_and_close_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            frame_path = Path(tmpdir) / "gray.png"
            Image.new("L", (12, 8), 127).save(frame_path)
            source = _ImageSequenceSource([frame_path], loop=True)

            frame = source.next_frame()
            assert frame is not None
            assert frame.shape == (8, 12, 3)

            source.close()
            source.close()
            assert source.next_frame() is None


class TestVideoSource:
    """Tests for _VideoSource."""

    def test_read_video_frames_no_loop(self):
        """Test of reading frames from a video without looping."""
        with tempfile.TemporaryDirectory() as tmpdir:
            video_path = Path(tmpdir) / "test.mp4"
            create_test_video(video_path, frame_count=5)

            source = _VideoSource(video_path, loop=False)
            try:
                frames = []
                for _ in range(10):  # Try to read more
                    frame = source.next_frame()
                    if frame is None:
                        break
                    frames.append(frame)

                assert len(frames) == 5, f"Ожидалось 5 кадров, получено {len(frames)}"
                assert frames[0].shape == (
                    240,
                    320,
                    3,
                ), f"Неверный размер кадра: {frames[0].shape}"
                print("[OK] Test of reading frames from a video without looping passed")
            finally:
                source.close()

    def test_read_video_frames_with_loop(self):
        """Test of reading frames from a video with looping."""
        with tempfile.TemporaryDirectory() as tmpdir:
            video_path = Path(tmpdir) / "test.mp4"
            create_test_video(video_path, frame_count=3)

            source = _VideoSource(video_path, loop=True)
            try:
                frames = []
                for _ in range(7):
                    frame = source.next_frame()
                    assert (
                        frame is not None
                    ), "Кадр не должен быть None при зацикливании"
                    frames.append(frame)

                assert len(frames) == 7, f"Ожидалось 7 кадров, получено {len(frames)}"
                print("[OK] Test of reading frames from a video with looping passed")
            finally:
                source.close()

    def test_non_loop_eof_is_terminal_and_releases_decoder(self, tmp_path):
        video_path = tmp_path / "terminal.mp4"
        create_test_video(video_path, frame_count=2)
        source = _VideoSource(video_path, loop=False, speed_factor=1000)

        assert source.next_frame() is not None
        assert source.next_frame() is not None
        assert source.next_frame() is None
        assert source.next_frame() is None
        assert source.status.state is RecordedSourceState.EOF
        assert source.status.current_frame_index == 2
        assert source._cap is None

    def test_loop_rewind_failure_is_sticky_and_releases_decoder(
        self, monkeypatch, tmp_path
    ):
        import cv2

        class BrokenRewindCapture:
            def __init__(self):
                self.read_count = 0
                self.released = False

            def isOpened(self):
                return True

            def get(self, property_id):
                if property_id == cv2.CAP_PROP_FRAME_COUNT:
                    return 1
                if property_id == cv2.CAP_PROP_FPS:
                    return 1000
                return 0

            def read(self):
                self.read_count += 1
                if self.read_count == 1:
                    return True, np.zeros((4, 4, 3), dtype=np.uint8)
                return False, None

            def set(self, _property_id, _value):
                return False

            def release(self):
                self.released = True

        decoder = BrokenRewindCapture()
        monkeypatch.setattr(cv2, "VideoCapture", lambda _path: decoder)
        source = _VideoSource(tmp_path / "broken.mp4", loop=True)

        assert source.next_frame() is not None
        with pytest.raises(RecordedCaptureError, match="video_rewind_failed"):
            source.next_frame()
        with pytest.raises(RecordedCaptureError, match="video_rewind_failed"):
            source.next_frame()
        assert source.status.state is RecordedSourceState.FAILED
        assert decoder.released

    def test_close_interrupts_slow_video_pacing(self, tmp_path):
        video_path = tmp_path / "slow.mp4"
        create_test_video(video_path, frame_count=2)
        source = _VideoSource(video_path, loop=False, speed_factor=1000)
        assert source.next_frame() is not None
        source._fps = 0.001
        source.speed_factor = 1.0
        result = []
        worker = threading.Thread(target=lambda: result.append(source.next_frame()))
        worker.start()
        time.sleep(0.02)

        source.close()
        worker.join(1)

        assert not worker.is_alive()
        assert result == [None]
        assert source.status.state is RecordedSourceState.CLOSED


class TestRecordedScreenCapture:
    """Tests for RecordedScreenCapture."""

    def test_capture_from_image_folder(self):
        """Test of screen capture from a folder with images."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            create_test_images(folder, count=3)

            capture = RecordedScreenCapture(str(folder), loop=False)

            # Check capture_screen_numpy
            frame = capture.capture_screen_numpy()
            assert frame is not None, "Кадр не должен быть None"
            assert isinstance(frame, np.ndarray), "Кадр должен быть numpy array"
            assert frame.shape == (240, 320, 3), f"Неверный размер: {frame.shape}"

            # Check capture_screen (returns a PIL Image)
            pil_image = capture.capture_screen()
            assert pil_image is not None, "PIL Image не должен быть None"
            assert isinstance(pil_image, Image.Image), "Должен быть PIL Image"

            print("[OK] Test of capture from a folder with images passed")

    def test_capture_from_video(self):
        """Test of screen capture from a video file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            video_path = Path(tmpdir) / "test.mp4"
            create_test_video(video_path, frame_count=5)

            with RecordedScreenCapture(str(video_path), loop=False) as capture:
                # Check capture_screen_numpy
                frame = capture.capture_screen_numpy()
                assert frame is not None, "Кадр не должен быть None"
                assert isinstance(frame, np.ndarray), "Кадр должен быть numpy array"

            print("[OK] Test of capture from a video file passed")

    def test_capture_with_region(self):
        """Test of capture with a specified region."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            create_test_images(folder, count=1)

            capture = RecordedScreenCapture(str(folder), loop=True)

            # Capture with a region
            region = (10, 10, 100, 100)  # left, top, right, bottom
            frame = capture.capture_screen_numpy(region=region)

            assert frame is not None, "Кадр не должен быть None"
            expected_height = 100 - 10  # 90
            expected_width = 100 - 10  # 90
            assert (
                frame.shape[0] == expected_height
            ), f"Неверная высота: {frame.shape[0]}"
            assert (
                frame.shape[1] == expected_width
            ), f"Неверная ширина: {frame.shape[1]}"

            print("[OK] Test of capture with a region passed")

    def test_file_not_found(self):
        """Test of handling a nonexistent file."""
        try:
            RecordedScreenCapture("/nonexistent/path/video.mp4", loop=False)
            assert False, "Должно было возникнуть исключение FileNotFoundError"
        except FileNotFoundError:
            print("[OK] Test of handling a nonexistent file passed")

    def test_close_is_idempotent_and_stops_image_sequence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            create_test_images(folder, count=1)
            capture = RecordedScreenCapture(str(folder), loop=True)

            capture.close()
            capture.close()

            assert capture.capture_screen_numpy() is None


class TestCreateScreenCapture:
    """Tests for the create_screen_capture function."""

    def test_with_env_variable(self):
        """Test of creation with the AM_RECORDING_PATH environment variable."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            create_test_images(folder, count=2)

            # Set the environment variable
            old_value = os.environ.get("AM_RECORDING_PATH")
            try:
                os.environ["AM_RECORDING_PATH"] = str(folder)

                capture = create_screen_capture()

                assert isinstance(
                    capture, RecordedScreenCapture
                ), f"Должен быть RecordedScreenCapture, получен: {type(capture)}"

                frame = capture.capture_screen_numpy()
                assert frame is not None, "Кадр не должен быть None"

                print("[OK] Test with the AM_RECORDING_PATH environment variable passed")
            finally:
                # Restore the environment variable
                if old_value is None:
                    os.environ.pop("AM_RECORDING_PATH", None)
                else:
                    os.environ["AM_RECORDING_PATH"] = old_value

    def test_with_config(self):
        """Test of creation with a configuration."""
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            create_test_images(folder, count=2)

            # Make sure the environment variable is not set
            old_value = os.environ.pop("AM_RECORDING_PATH", None)
            try:
                config = {"recorded_capture_path": str(folder)}
                capture = create_screen_capture(config)

                assert isinstance(
                    capture, RecordedScreenCapture
                ), f"Должен быть RecordedScreenCapture, получен: {type(capture)}"

                print("[OK] Test with the recorded_capture_path configuration passed")
            finally:
                if old_value is not None:
                    os.environ["AM_RECORDING_PATH"] = old_value

    def test_config_loop_and_speed_take_precedence_over_environment(
        self,
        monkeypatch,
        tmp_path,
    ):
        create_test_images(tmp_path, count=2)
        monkeypatch.setenv("AM_RECORDING_LOOP", "true")
        monkeypatch.setenv("AM_SPEED_FACTOR", "9")

        capture = create_screen_capture(
            {
                "recorded_capture_path": str(tmp_path),
                "recorded_capture_loop": False,
                "recorded_capture_speed_factor": "2.5",
            }
        )
        try:
            assert capture.speed_factor == 2.5
            assert capture.capture_screen_numpy() is not None
            assert capture.capture_screen_numpy() is not None
            assert capture.capture_screen_numpy() is None
        finally:
            capture.close()

    def test_invalid_environment_values_use_safe_defaults(
        self,
        monkeypatch,
        tmp_path,
    ):
        create_test_images(tmp_path, count=1)
        monkeypatch.setenv("AM_RECORDING_PATH", str(tmp_path))
        monkeypatch.setenv("AM_RECORDING_LOOP", "not-a-bool")
        monkeypatch.setenv("AM_SPEED_FACTOR", "nan")

        capture = create_screen_capture()
        try:
            assert capture.speed_factor == 1.0
            assert capture.capture_screen_numpy() is not None
            assert capture.capture_screen_numpy() is not None
        finally:
            capture.close()


def run_all_tests():
    """Runs all tests."""
    print("=" * 60)
    print("Testing RecordedScreenCapture")
    print("=" * 60)

    test_classes = [
        TestImageSequenceSource,
        TestVideoSource,
        TestRecordedScreenCapture,
        TestCreateScreenCapture,
    ]

    passed = 0
    failed = 0

    for test_class in test_classes:
        print(f"\n--- {test_class.__name__} ---")
        instance = test_class()
        for name in dir(instance):
            if name.startswith("test_"):
                try:
                    getattr(instance, name)()
                    passed += 1
                except Exception as e:
                    print(f"[FAIL] {name}: {e}")
                    failed += 1

    print("\n" + "=" * 60)
    print(f"Result: {passed} tests passed, {failed} tests failed")
    print("=" * 60)

    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
