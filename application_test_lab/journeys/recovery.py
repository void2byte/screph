"""Deliberate fault injection observes production Qt/Python error paths."""

import logging
import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox


def failure_recovery(ex):
    diagnostics = ex.context.diagnostics
    guard = ex.context.dialog_guard
    before = len(guard.records)
    with guard.expectations.expect("QMessageBox", "Test Lab expected storage error"):
        dialog = QMessageBox(QMessageBox.Icon.Critical, "Test Lab", "Test Lab expected storage error", parent=ex.selector)
        dialog.setObjectName("testLabExpectedFailure")
        ex.defer(dialog.deleteLater)
        dialog.open()
        yield ex.wait(lambda: len(guard.records) > before, "Expected error was captured and dismissed")
        ex.check("Error does not block the event loop", False, dialog.isVisible(), matches=not dialog.isVisible())

    def slot_failure():
        raise RuntimeError("Test Lab expected Qt slot failure")

    before = len(diagnostics.records)
    with diagnostics.expectations.expect("python.exception", "Test Lab expected Qt slot failure"):
        QTimer.singleShot(0, slot_failure)
        yield ex.wait(lambda: len(diagnostics.records) > before, "Unhandled Qt slot exception reached diagnostics")

    def thread_failure():
        raise RuntimeError("Test Lab expected worker failure")

    before = len(diagnostics.records)
    with diagnostics.expectations.expect("thread.exception", "Test Lab expected worker failure"):
        worker = threading.Thread(target=thread_failure, name="test-lab-fault-probe", daemon=True)
        worker.start()
        yield ex.wait(lambda: not worker.is_alive() and len(diagnostics.records) > before,
                      "Unhandled worker exception reached diagnostics")
        worker.join(timeout=0)
    with diagnostics.expectations.expect("logging.exception", "Test Lab expected logged failure"):
        try:
            raise ValueError("bounded fault injection")
        except ValueError:
            logging.getLogger(__name__).exception("Test Lab expected logged failure")
    subject = ex.scene.add("ordinary", (50, 50, 160, 130))
    ex.scene.click(90, 90)
    yield ex.settle()
    ex.check("Canvas remains interactive after expected faults", subject.id, ex.canvas.selection_subject.id,
             matches=ex.canvas.selection_subject == subject)

