"""
Module for working with voice annotations in a separate thread.
"""

import logging
from PySide6.QtCore import QThread, Signal, QPoint, QObject

# Set up the logger
logger = logging.getLogger(__name__)


class VoiceAnnotationWorker(QObject):
    """Worker class that performs voice annotation operations in a separate thread"""

    # Signals for communicating with the main thread
    finished = Signal()  # Signal that work has finished
    position_widget = Signal(QPoint)  # Signal to position the widget
    show_widget = Signal()  # Signal to show the widget
    start_recording = Signal()  # Signal to start recording
    error_occurred = Signal(str, str)  # code, detail

    def __init__(self, parent=None):
        super().__init__(parent)

    def process(self):
        """Main method that processes a voice annotation"""
        logger.debug("[VOICE ANNOTATION THREAD] Thread started working")
        try:
            # If a position is passed, emit the signal that positions the widget
            if hasattr(self, "pos") and self.pos:
                logger.debug(
                    f"[VOICE ANNOTATION THREAD] Setting widget position: {self.pos.x()}, {self.pos.y()}"
                )
                self.position_widget.emit(self.pos)

            # Emit the signal to show the widget
            logger.debug("[VOICE ANNOTATION THREAD] Showing the widget")
            self.show_widget.emit()

            # Emit the signal to start recording
            logger.debug("[VOICE ANNOTATION THREAD] Starting recording")
            self.start_recording.emit()
        except Exception as e:
            logger.exception(
                "VA-TH-010: Error while the voice annotation thread was running",
                exc_info=True,
            )
            try:
                self.error_occurred.emit("VA-TH-010", str(e))
            except Exception:
                pass
        finally:
            # Emit the signal that work has finished
            logger.debug("[VOICE ANNOTATION THREAD] Thread finished")
            self.finished.emit()


class VoiceAnnotationThread(QThread):
    """Thread class for working with voice annotation"""

    error_occurred = Signal(str, str)  # code, detail

    def __init__(self, parent=None):
        super().__init__(parent)

        # Create the worker object
        self.worker = VoiceAnnotationWorker()
        self.worker.moveToThread(self)

        # Connect the signals
        self.started.connect(self.worker.process)
        self.worker.finished.connect(self.quit)
        self.finished.connect(self._on_thread_finished)
        # Propagate errors upward
        self.worker.error_occurred.connect(self.error_occurred)

        # Flag for tracking the thread state
        self.is_running = False

    def _on_thread_finished(self):
        self.is_running = False

    def run_with_position(self, pos=None):
        """
        Start the thread, passing the position

        Args:
            pos: Position at which to show the widget (QPoint)
        """
        if self.isRunning():
            logger.debug("[VOICE ANNOTATION THREAD] Thread is already running")
            return

        # Save the position to pass to the worker object
        self.worker.pos = pos

        # Start the thread
        logger.debug("[VOICE ANNOTATION THREAD] Starting the thread")
        self.is_running = True
        self.start()

    def connect_signals(self, voice_annotation_widget):
        """
        Connecting signals to the voice annotation widget

        Args:
            voice_annotation_widget: Voice annotation widget
        """
        if not voice_annotation_widget:
            logger.warning("[VOICE ANNOTATION THREAD] No widget passed")
            return

        # Connect the worker object's signals to the widget's methods
        try:
            self.worker.position_widget.connect(
                lambda pos: voice_annotation_widget.move(pos)
            )
            self.worker.show_widget.connect(voice_annotation_widget.show)
            self.worker.start_recording.connect(voice_annotation_widget.start_recording)
            logger.debug("[VOICE ANNOTATION THREAD] Signals connected")
        except Exception as e:
            logger.exception(
                "VA-TH-020: Error connecting thread signals to the widget", exc_info=True
            )
            try:
                self.error_occurred.emit("VA-TH-020", str(e))
            except Exception:
                pass
