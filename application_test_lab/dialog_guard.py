"""Bound unexpected Qt dialogs only in an explicitly managed live test session."""

import json
from pathlib import Path
from time import monotonic
from uuid import uuid4
from weakref import WeakKeyDictionary, WeakSet, ref
from shiboken6 import isValid

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QErrorMessage, QMessageBox, QProgressDialog, QWidget
from .expectations import Expectations


class LiveDialogGuard(QObject):
    dismissed = Signal(object)

    def __init__(self, output: Path, *, parent=None, grace_ms=400):
        super().__init__(parent)
        self.output = output
        self.grace_seconds = grace_ms / 1000
        self.records = []
        self.expectations = Expectations()
        self._closed = False
        self._seen = {}
        self._dialog_deadlines = WeakKeyDictionary()
        self._demoted = WeakSet()
        self._operator_dialogs = WeakSet()
        self._old_native = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        self._old_test_mode = QApplication.instance().property("screph.test_mode")
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.inspect)

    def start(self):
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
        QApplication.instance().setProperty("screph.test_mode", True)
        QApplication.instance().installEventFilter(self)
        self.timer.start()

    def eventFilter(self, watched, event):
        # PySide can deliver a foreign/invalid wrapper during deferred Qt
        # destruction. Calling QEvent.type() through it can crash natively.
        if not isinstance(event, QEvent) or not isValid(event):
            return False
        if (event.type() == QEvent.Type.Show and isinstance(watched, QWidget)
                and isValid(watched) and watched.isWindow()):
            if (watched.isModal() or isinstance(watched, (QMessageBox, QErrorMessage))):
                self._demoted.add(watched)
                # Progress is not a decision. Give expected decision dialogs
                # their bounded response window before rejecting them; changing
                # a live QDialog.exec() to modeless also exits its nested loop.
                if isinstance(watched, QProgressDialog) or not isinstance(watched, QDialog):
                    QTimer.singleShot(0, lambda target=ref(watched): self._make_modeless(target))
        return False

    @staticmethod
    def _make_modeless(target):
        widget = target()
        if widget is None or not isValid(widget):
            return
        handle = widget.windowHandle()
        if (not widget.isModal() and QApplication.activeModalWidget() is not widget
                and (handle is None or handle.modality() == Qt.WindowModality.NonModal)):
            return
        visible = widget.isVisible()
        # Qt's application modal stack updates on hide/show, not just when a
        # visible QWidget's modality flag changes.
        widget.hide()
        widget.setWindowModality(Qt.WindowModality.NonModal)
        if isinstance(widget, QDialog):
            widget.setModal(False)
        handle = widget.windowHandle()
        if handle is not None:
            handle.setModality(Qt.WindowModality.NonModal)
        if visible:
            widget.show()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self.inspect(force=True)
        QApplication.instance().removeEventFilter(self)
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, self._old_native)
        QApplication.instance().setProperty("screph.test_mode", self._old_test_mode)

    def defer_dialog(self, dialog, seconds):
        """Allow one bounded teaching interaction with this exact dialog."""
        if (not isinstance(dialog, QDialog) or type(seconds) not in (int, float)
                or not 0 < seconds <= 180):
            raise ValueError("Invalid dialog lease")
        self._dialog_deadlines.setdefault(dialog, monotonic() + seconds)

    def release_dialog(self, dialog):
        self._dialog_deadlines.pop(dialog, None)
        self._operator_dialogs.discard(dialog)

    def allow_operator_dialog(self, dialog):
        """The runner owns this decision while inference is safely suspended."""
        if not isinstance(dialog, QDialog):
            raise ValueError("Invalid operator dialog")
        self._operator_dialogs.add(dialog)

    def failures_since(self, index):
        return [record for record in self.records[index:] if record["failure"]]

    def inspect(self, *, force=False):
        live = {}
        active = QApplication.activeModalWidget()
        for dialog in QApplication.topLevelWidgets():
            if not isinstance(dialog, QDialog) or not dialog.isVisible():
                continue
            if dialog in self._operator_dialogs:
                continue
            notification = isinstance(dialog, (QMessageBox, QErrorMessage))
            if not notification and not dialog.isModal() and dialog is not active and dialog not in self._demoted:
                continue
            since = self._seen.get(id(dialog), monotonic())
            live[id(dialog)] = since
            if not force and monotonic() < self._dialog_deadlines.get(dialog, 0):
                continue
            # Scenarios get time to operate the real, expected decision dialog.
            # Finishing a scenario drains its acknowledgement-only messages now.
            if not force and monotonic() - since < self.grace_seconds:
                continue
            record = {"type": type(dialog).__name__, "name": dialog.objectName(),
                      "title": dialog.windowTitle(), "failure": True}
            progress = isinstance(dialog, QProgressDialog)
            if progress:
                record.update(text=dialog.labelText()[:4000], failure=False, action="made_non_modal")
            elif isinstance(dialog, QMessageBox):
                record["text"] = dialog.text()[:4000]
                record["detail"] = dialog.detailedText()[:8000]
                record["failure"] = not (notification and dialog.icon() == QMessageBox.Icon.Information)
            else:
                record["text"] = "Unexpected modal dialog was rejected by the live test session"
            record["expected"] = self.expectations.consume(record["type"], record["text"])
            if record["expected"]:
                record["failure"] = False
            self.records.append(record)
            try:
                self.output.mkdir(parents=True, exist_ok=True)
                snapshot = self.output / f"dialog-{uuid4().hex[:8]}.png"
                if dialog.grab().save(str(snapshot)):
                    record["screenshot"] = str(snapshot)
                with (self.output / "dialogs.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as error:
                record["recording_error"] = str(error)
            if progress:
                # A progress window reports work; rejecting it would cancel that work.
                dialog.setWindowModality(Qt.WindowModality.NonModal)
                dialog.setModal(False)
            else:
                # Rejection never authorizes a destructive/default affirmative choice.
                self._make_modeless(ref(dialog))
                QDialog.done(dialog, QDialog.DialogCode.Rejected)
            # .exec() must unwind before an asynchronous execution is cancelled.
            QTimer.singleShot(0, lambda record=record: self.dismissed.emit(record))
            self._demoted.discard(dialog)
        self._seen = live
