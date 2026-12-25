"""Only public plugin contracts, Qt and standard-library code are used here."""
import json
from pathlib import Path
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QGridLayout, QLabel, QPlainTextEdit, QPushButton,
                              QTabWidget, QVBoxLayout, QWidget)
from application_plugins.api import PluginHandle
from mode_plugins.jobs import QtJobController

PLUGIN_ID = "lab.conformance"
ROOT = Path(__file__).resolve().parent.parent


class Unavailable(RuntimeError):
    pass


def ownership():
    marker = ROOT / ".conformance-owner.json"
    if marker.is_symlink() or marker.stat().st_size > 16384:
        raise Unavailable("owned_fixture_marker_invalid")
    value = json.loads(marker.read_text(encoding="utf-8"))
    if value.get("format") != "screph.conformance-owner.v1" or value.get("root") != str(ROOT):
        raise Unavailable("owned_fixture_marker_invalid")
    return value


def reject(callback):
    """A negative case passes only when the called public owner rejects it."""
    try:
        callback()
    except Unavailable:
        raise
    except (ValueError, RuntimeError) as error:
        return {"rejected": True, "reason": str(error), "exception": type(error).__name__}
    raise AssertionError("negative_case_was_accepted")


def bounded_work(_request, token):
    for _ in range(150):
        token.checkpoint()
        time.sleep(.01)
    return {"iterations": 150}


class ProbePanel(QWidget):
    """Visible, bounded receipts. No private widget traversal or global search."""
    def __init__(self, host, kind):
        super().__init__(host.parent)
        self.host, self.kind = host, kind
        self.prefix = "conformance" + kind.title()
        self.setObjectName(self.prefix + "Panel")
        self.records, self.refreshes, self.stops, self.closed = [], 0, 0, False
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName(self.prefix + "Tabs")
        self.status = QLabel("ready", self)
        self.status.setObjectName(self.prefix + "Status")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.log = QPlainTextEdit(self)
        self.log.setObjectName(self.prefix + "Receipts")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(100)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(self.status)
        layout.addWidget(self.log, 1)
        self.pages = {}
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._job_finished)
        self.counter = QLabel("0", self)
        self.counter.setObjectName(self.prefix + "Counter")
        self.child = QLabel("Owned child", self)
        self.child.setObjectName(self.prefix + "Child")
        self.page("UI").addWidget(self.counter, 0, 0)
        self.page("UI").addWidget(self.child, 0, 1)
        self.action("Increment", self.increment, page="UI")
        self.action("MutateChild", self.mutate_child, page="UI")
        self.action("HideChild", lambda: self.child.setVisible(not self.child.isVisible()), page="UI")
        self.action("AddChild", self.add_child, page="UI")
        self.action("Describe", host.describe, page="UI")
        self.action("RequireActive", lambda: (host.require_active(), {"active": True})[1], page="Negative")
        self.action("UnknownService", lambda: reject(lambda: host.service("conformance.absent")), page="Negative")
        self.action("InvalidSlot", self.invalid_slot, page="Negative")
        self.action("StartJob", self.start_job, page="Lifecycle")
        self.action("CancelJob", lambda: {"requested": self.jobs.cancel("Explicit conformance stop")}, page="Lifecycle")
        self.action("Lifecycle", self.lifecycle, page="Lifecycle")
        self.handle = PluginHandle(refresh=self.refresh, transition_blocker=self.blocker, shutdown=self.shutdown)
        host.own_lifecycle(self.handle)
        from .capabilities import install_capabilities
        install_capabilities(self)

    def page(self, name):
        if name not in self.pages:
            widget = QWidget(self.tabs)
            self.pages[name] = QGridLayout(widget)
            self.tabs.addTab(widget, name)
        return self.pages[name]

    def action(self, name, callback, *, page="Data", available=True):
        if not available:
            self.record(name, "unavailable", {"reason": "host_does_not_offer_capability"})
            return None
        button = QPushButton(self.tr(name), self)
        button.setObjectName(self.prefix + name)
        button.clicked.connect(lambda _checked=False: self.invoke(name, callback))
        grid = self.page(page)
        index = grid.count()
        grid.addWidget(button, index // 3 + 1, index % 3)
        return button

    def record(self, operation, status, value):
        # Never retain arrays, arbitrary owner objects, document contents or paths
        # beyond bounded JSON metadata in a receipt.
        text = json.dumps({"operation": operation, "status": status, "value": value},
                          ensure_ascii=False, default=lambda obj: type(obj).__name__)
        if len(text) > 12000:
            text = json.dumps({"operation": operation, "status": "error", "value": "receipt_size_limit"})
        self.records.append(json.loads(text))
        self.records[:] = self.records[-100:]
        self.status.setProperty("conformanceReceipt", text)
        self.status.setText(self.records[-1]["operation"] + ": " + self.records[-1]["status"])
        self.log.appendPlainText(text)
        return self.records[-1]

    def invoke(self, operation, callback):
        try:
            self.host.require_active()
            value = callback()
            return self.record(operation, "rejected" if isinstance(value, dict) and value.get("rejected") else "ok", value)
        except Unavailable as error:
            return self.record(operation, "unavailable", {"reason": str(error)})
        except Exception as error:
            return self.record(operation, "error", {"reason": str(error), "exception": type(error).__name__})

    def increment(self):
        self.counter.setText(str(int(self.counter.text()) + 1))
        return {"counter": int(self.counter.text())}

    def mutate_child(self):
        self.child.setText("Changed owned child")
        return {"text": self.child.text()}

    def add_child(self):
        if hasattr(self, "added_child"):
            raise ValueError("owned_child_already_added")
        self.added_child = QLabel("Added owned child", self)
        self.added_child.setObjectName(self.prefix + "AddedChild")
        self.page("UI").addWidget(self.added_child, 0, 2)
        self.added_child.show()
        return {"added": True}

    def invalid_slot(self):
        widget = QWidget(self)
        try:
            return reject(lambda: self.host.add_widget(widget, slot="conformance.invalid"))
        finally:
            widget.deleteLater()

    def start_job(self):
        request = self.jobs.start("conformance.bounded", bounded_work, timeout_seconds=3)
        return {"job_id": request.job_id, "maximum_iterations": 150}

    def _job_finished(self, result):
        if self.closed:
            return  # Retained owner drains without a late UI mutation.
        self.record("JobFinished", result.status.value, {"ok": result.ok, "value": result.value})

    def lifecycle(self):
        return {"refreshes": self.refreshes, "shutdown_requests": self.stops,
                "running": self.jobs.is_running, "closed": self.closed}

    def refresh(self):
        self.refreshes += 1

    def blocker(self):
        return "conformance_job_draining" if self.jobs.is_running else None

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        self.stops += 1
        self.jobs.shutdown()

    def require_project(self, target):
        marker = ownership()
        expected = marker.get("project_id")
        if not expected or target.project_identity() != expected:
            raise Unavailable("owned_disposable_project_not_bound")
        return marker

    def require_code(self, port):
        ownership()
        snapshot = port.snapshot()
        if Path(snapshot["root"]).resolve() != ROOT / "workspace":
            raise Unavailable("owned_disposable_code_workspace_not_open")
        return snapshot
