#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QRunnable class implementation for working with voice annotations.
Uses the QThreadPool thread pool to improve performance.
"""

import logging
from PySide6.QtCore import QRunnable, QObject, Signal, QPoint, QThreadPool

# Set up the logger
logger = logging.getLogger(__name__)


class VoiceAnnotationSignals(QObject):
    """
    Signals for use with VoiceAnnotationRunnable.
    QRunnable cannot have signals, so we use a separate class.
    """

    finished = Signal()  # Signal that work has finished
    position_widget = Signal(QPoint)  # Signal to position the widget
    show_widget = Signal()  # Signal to show the widget
    start_recording = Signal()  # Signal to start recording
    error = Signal(str)  # Error signal


class VoiceAnnotationRunnable(QRunnable):
    """
    Voice annotation implemented as a QRunnable for use in QThreadPool.

    Advantages over QThread:
    - Lower overhead for creating/destroying separate threads
    - Automatic distribution of tasks among available threads
    - Improved scalability and performance
    """

    def __init__(self, pos=None):
        """
        Initialization of the voice annotation task.

        Args:
            pos (QPoint, optional): Widget position. Defaults to None.
        """
        super().__init__()

        # Signals
        self.signals = VoiceAnnotationSignals()

        # Save the position
        self.pos = pos

    def run(self):
        """
        Main method executed in the thread.
        Emits signals to update the UI.
        """
        try:
            logger.debug("[VOICE ANNOTATION] Starting the task")

            # If a position was passed, emit the signal to position the widget
            if self.pos:
                logger.debug(
                    f"[VOICE ANNOTATION] Setting widget position: {self.pos.x()}, {self.pos.y()}"
                )
                self.signals.position_widget.emit(self.pos)

            # Emit the signal to show the widget
            logger.debug("[VOICE ANNOTATION] Showing the widget")
            self.signals.show_widget.emit()

            # Emit the signal to start recording
            logger.debug("[VOICE ANNOTATION] Starting recording")
            self.signals.start_recording.emit()

            # Emit the task-finished signal
            logger.debug("[VOICE ANNOTATION] Task finished")
            self.signals.finished.emit()

        except Exception as e:
            logger.error(f"[VOICE ANNOTATION] Error: {e}", exc_info=True)
            self.signals.error.emit(str(e))
