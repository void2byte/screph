"""Worker-only bounded decoding for the explicit Agent attachment control."""

from PySide6.QtCore import QObject, QRunnable, Signal

from ..adapters.cv_sequence_images import decode_sequence_images


class SequenceAttachmentSignals(QObject):
    completed = Signal(int, object, str)
    finished = Signal(int)


class SequenceAttachmentWorker(QRunnable):
    def __init__(self, prepared, generation, cancelled, signals):
        super().__init__()
        self.prepared, self.generation = prepared, generation
        self.cancelled, self.signals = cancelled, signals

    def run(self):
        try:
            images, error = decode_sequence_images(self.prepared, self.cancelled), ""
        except Exception as exc:
            images, error = (), str(exc)[:256]
        try:
            if not self.cancelled.is_set():
                self.signals.completed.emit(self.generation, images, error)
            self.signals.finished.emit(self.generation)
        except RuntimeError:
            pass  # The attachment widget was destroyed; the reader is closed.
