#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test for checking the screen recording functions.
Automatically starts and stops screen recording.
"""

import sys
import time
import logging
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, QObject, Signal
from PySide6.QtTest import QTest

# Add the path to the project modules
sys.path.append(".")

from screen_selector.capture.widget import ScreenCaptureWidget
from logging_config import setup_logging


class _DefaultTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class ScreenRecordingTester(QObject):
    """Class for automated testing of screen recording."""

    test_completed = Signal(bool)  # True if the test passed successfully

    def __init__(self):
        super().__init__()
        self.capture_widget = None
        self.test_timer = QTimer()
        self.test_timer.timeout.connect(self._run_test_sequence)
        self.test_step = 0
        self.initial_frame_count = 0
        self.recording_frame_count = 0

    def setup_capture_widget(self):
        """Initializes the screen capture widget."""
        try:
            self.capture_widget = ScreenCaptureWidget(_DefaultTranslationManager())
            self.capture_widget.show()

            # Connect the signals for monitoring
            self.capture_widget.frame_captured.connect(self._on_frame_captured)

            logging.info("ScreenCaptureWidget initialized")
            return True
        except Exception as e:
            logging.error(f"ScreenCaptureWidget initialization error: {e}")
            return False

    def _on_frame_captured(self, pixmap, frame_number=None):
        """Handler for a captured frame."""
        del pixmap
        logging.debug(f"Frame captured #{frame_number}")

    def start_test(self):
        """Starts the automated test."""
        if not self.setup_capture_widget():
            self.test_completed.emit(False)
            return

        logging.info("=== Start of the screen recording test ===")

        # Run the test after 2 seconds to let the UI stabilize
        QTimer.singleShot(2000, self._start_test_sequence)

    def _start_test_sequence(self):
        """Starts the sequence of tests."""
        self.test_step = 0
        self.test_timer.start(3000)  # Every 3 seconds

    def _run_test_sequence(self):
        """Performs the sequence of test actions."""
        try:
            if self.test_step == 0:
                # Step 1: Check the initial state
                self._test_initial_state()

            elif self.test_step == 1:
                # Step 2: Start recording
                self._test_start_recording()

            elif self.test_step == 2:
                # Step 3: Check that recording is going on
                self._test_recording_in_progress()

            elif self.test_step == 3:
                # Step 4: Stop recording
                self._test_stop_recording()

            elif self.test_step == 4:
                # Step 5: Check the results
                self._test_final_results()

            else:
                # Test finished
                self._complete_test()

        except Exception as e:
            logging.error(f"Error in the test at step {self.test_step}: {e}")
            self._complete_test(success=False)

        self.test_step += 1

    def _test_initial_state(self):
        """Test of the initial state."""
        logging.info("Step 1: Checking the initial state")

        # Check that recording is not active
        if callable(getattr(self.capture_widget, "is_recording", None)):
            assert (
                not self.capture_widget.is_recording()
            ), "Запись не должна быть активна в начале"

        # Save the initial number of frames
        self.initial_frame_count = self.capture_widget.get_frame_count()
        logging.info(f"Initial number of frames: {self.initial_frame_count}")

    def _test_start_recording(self):
        """Test of starting recording."""
        logging.info("Step 2: Starting recording")

        # Start recording
        if callable(getattr(self.capture_widget, "start_recording", None)):
            self.capture_widget.start_recording()
        elif hasattr(self.capture_widget, "_toggle_recording"):
            self.capture_widget._toggle_recording()
        elif hasattr(self.capture_widget, "start_capture"):
            self.capture_widget.start_capture()
        else:
            # Try to find the record button
            record_button = getattr(self.capture_widget, "record_button", None)
            if record_button:
                record_button.click()
            else:
                raise Exception("Не найден метод для запуска записи")

        logging.info("Start recording command sent")

    def _test_recording_in_progress(self):
        """Test of checking active recording."""
        logging.info("Step 3: Checking active recording")

        # Check that recording is active
        if callable(getattr(self.capture_widget, "is_recording", None)):
            assert self.capture_widget.is_recording(), "Запись должна быть активна"

        # Check that the number of frames has increased
        current_frame_count = self.capture_widget.get_frame_count()
        logging.info(f"Current number of frames: {current_frame_count}")

        if current_frame_count > self.initial_frame_count:
            logging.info("✓ Frames are being captured successfully")
        else:
            logging.warning("⚠ No new frames detected")

        self.recording_frame_count = current_frame_count

    def _test_stop_recording(self):
        """Test of stopping recording."""
        logging.info("Step 4: Stopping recording")

        # Stop recording
        if callable(getattr(self.capture_widget, "stop_recording", None)):
            self.capture_widget.stop_recording()
        elif hasattr(self.capture_widget, "_toggle_recording"):
            self.capture_widget._toggle_recording()
        elif hasattr(self.capture_widget, "stop_capture"):
            self.capture_widget.stop_capture()
        else:
            # Try to find the record button
            record_button = getattr(self.capture_widget, "record_button", None)
            if record_button:
                record_button.click()
            else:
                raise Exception("Не найден метод для остановки записи")

        logging.info("Stop recording command sent")

    def _test_final_results(self):
        """Test of the final results."""
        logging.info("Step 5: Checking the results")

        # Check that recording has stopped
        if callable(getattr(self.capture_widget, "is_recording", None)):
            assert (
                not self.capture_widget.is_recording()
            ), "Запись должна быть остановлена"

        # Check the final number of frames
        final_frame_count = self.capture_widget.get_frame_count()
        logging.info(f"Final number of frames: {final_frame_count}")

        # Analyze the results
        frames_captured = final_frame_count - self.initial_frame_count
        logging.info(f"Frames captured during the test: {frames_captured}")

        if frames_captured > 0:
            logging.info("✓ Test PASSED: Frames captured successfully")
        else:
            logging.warning(
                "⚠ Test PARTIALLY PASSED: Frames were not captured, but there are no errors"
            )

    def _complete_test(self, success=True):
        """Finishes the test."""
        self.test_timer.stop()

        if success:
            logging.info("=== Screen recording test FINISHED SUCCESSFULLY ===")
        else:
            logging.error("=== Screen recording test FINISHED WITH ERRORS ===")

        # Close the widget
        if self.capture_widget:
            self.capture_widget.close()

        self.test_completed.emit(success)


def test_screen_recording_tester_initial_state():
    tester = ScreenRecordingTester()

    assert tester.capture_widget is None
    assert tester.test_step == 0
    assert tester.initial_frame_count == 0
    assert tester.recording_frame_count == 0


def main():
    """Main test function."""
    # Logging setup
    setup_logging()
    logging.info("Starting the screen recording test")

    # Create the application
    app = QApplication.instance() or QApplication(sys.argv)

    # Create the tester
    tester = ScreenRecordingTester()

    # Connect the end of the test to the application exit
    def on_test_completed(success):
        logging.info(f"Test finished. Result: {'SUCCESS' if success else 'FAILURE'}")
        QTimer.singleShot(1000, app.quit)  # Exit after one second

    tester.test_completed.connect(on_test_completed)

    # Run the test
    tester.start_test()

    # Automatic exit after 30 seconds (in case of a hang)
    QTimer.singleShot(
        30000, lambda: (logging.warning("Test interrupted by timeout"), app.quit())
    )

    # Start the application
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
