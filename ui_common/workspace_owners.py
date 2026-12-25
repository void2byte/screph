"""Explicit owner publication for workspace presentation and typed draft ports."""
from dataclasses import dataclass, field
from uuid import uuid4
import weakref

from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


def _settings_identity(value):
    try:
        return weakref.ref(value)
    except TypeError:
        # SettingsManager's public contract does not require weak references.
        # Retention is bounded by the publishing host, which also owns it.
        return lambda: value


@dataclass
class WorkspaceOwner:
    workspace_ref: str
    kind: str
    owner_ref: object
    settings_ref: object
    ui_ref: object
    host_ref: object
    ports: dict = field(default_factory=dict)

    def owner(self):
        owner, host = self.owner_ref(), self.host_ref()
        if (owner is None or not isValid(owner) or host is None or not isValid(host)
                or host.closed):
            return None
        return owner

    def ui(self):
        if self.owner() is None or self.ui_ref() is None:
            raise ValueError("workspace.owner_unavailable")
        return self.ui_ref()


class WorkspaceOwnerRegistry(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._owners = {}

    def _gui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("workspace.gui_thread_required")

    def register(self, kind, owner, settings_manager, ui, host, *, ports=None):
        self._gui()
        if not isinstance(owner, QWidget) or not isValid(owner) or settings_manager is None:
            raise ValueError("workspace.owner_unavailable")
        if kind == "settings.main":
            raise ValueError("workspace.protected_root")
        token = uuid4().hex
        self._owners[token] = WorkspaceOwner(token, kind, weakref.ref(owner), _settings_identity(settings_manager),
                                             weakref.ref(ui), weakref.ref(host), dict(ports or {}))
        host.destroyed.connect(lambda *_: self._owners.pop(token, None))
        return token

    def records(self, settings_manager):
        self._gui()
        return tuple(row for row in self._owners.values()
                     if row.settings_ref() is settings_manager and row.owner() is not None)

    def resolve(self, workspace_ref, settings_manager):
        self._gui()
        row = self._owners.get(workspace_ref)
        if row is None or row.settings_ref() is not settings_manager or row.owner() is None:
            raise ValueError("workspace.owner_unavailable")
        return row


def workspace_owner_registry():
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    if QThread.currentThread() != app.thread():
        raise RuntimeError("workspace.gui_thread_required")
    registry = getattr(app, "_screph_workspace_owners", None)
    if registry is None:
        registry = WorkspaceOwnerRegistry(app)
        app._screph_workspace_owners = registry
    return registry
