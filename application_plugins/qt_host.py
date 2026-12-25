"""Owner-composed Qt contributions with retained, revocable plugin lifecycle."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from utils.qt_threading import require_qt_gui_thread
from .api import API_VERSION, PluginContribution, PluginHandle
from .diagnostics import record_error, register_host


@dataclass
class _Mount:
    spec: PluginContribution
    handle: PluginHandle = field(default_factory=PluginHandle)
    handles: list[PluginHandle] = field(default_factory=list)
    stopped_handle_ids: set[int] = field(default_factory=set)
    cleanup: list = field(default_factory=list)
    widgets: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    active: bool = True
    failed: bool = False
    stopping: bool = False
    stop_in_progress: bool = False
    installing: bool = True
    teardown_failure: str | None = None
    ports: list = field(default_factory=list)

    def retain(self, handle):
        if not any(retained is handle for retained in self.handles):
            self.handles.append(handle)
        self.handle = handle


class _ScopedHost:
    def __init__(self, owner, mount):
        self._owner, self._mount = owner, mount
        self.parent = owner.parent()

    def require_active(self):
        self._owner._gui()
        from shiboken6 import isValid
        if not isValid(self._owner) or self._owner.closed or not self._mount.active or self._mount.failed:
            raise RuntimeError("plugin_host_inactive")

    def add_widget(self, widget, *, slot):
        self.require_active()
        if not isinstance(widget, QWidget) or slot not in self._owner.widget_slots:
            raise ValueError("plugin_widget_slot_invalid")
        title = QCoreApplication.translate(self._mount.spec.translation_context, self._mount.spec.title)
        undo = self._owner.widget_slots[slot](widget, title)
        if not callable(undo):
            raise TypeError("plugin_slot_requires_cleanup")
        self._mount.cleanup.append(undo)
        self._mount.widgets.append(widget)

    def add_action(self, action, *, slot):
        self.require_active()
        if not isinstance(action, QAction) or slot not in self._owner.action_slots:
            raise ValueError("plugin_action_slot_invalid")
        if action.parent() is None:
            action.setParent(self.parent)
        undo = self._owner.action_slots[slot](action)
        if not callable(undo):
            raise TypeError("plugin_slot_requires_cleanup")
        self._mount.cleanup.append(undo)
        self._mount.actions.append(action)

    def service(self, name):
        self.require_active()
        if len(self._mount.ports) >= 1024:
            raise RuntimeError("plugin_service_lease_limit")
        if name == "ui.workspace" and self._owner.workspace_ui is not None:
            port = self._owner.workspace_ui.port(self.require_active, self._mount.cleanup, lease=self._mount.spec.id)
        elif name == "plugin.preferences":
            from .preferences_port import PluginPreferencesPort
            port = PluginPreferencesPort(self._mount.spec.id, self.require_active)
        else:
            if name not in self._owner.services:
                raise ValueError("plugin_service_unavailable:" + str(name))
            port = self._owner.services[name](self.require_active)
        self._mount.ports.append(port)
        return port

    def describe(self):
        self.require_active()
        return {"api_version": API_VERSION, "host_kind": self._owner.host_kind,
                "plugin_id": self._mount.spec.id,
                "widget_slots": sorted(self._owner.widget_slots),
                "action_slots": sorted(self._owner.action_slots),
                "services": sorted(self._owner.service_names()),
                "workspace_kind": self._owner.workspace_kind,
                "instance_id": self._owner.workspace_ui.instance_id if self._owner.workspace_ui else self._owner.instance_id,
                "ports": {name: {"access": self._owner.port_access.get(name, "owner_scoped")}
                          for name in sorted(self._owner.service_names())},
                "surfaces": sorted(self._owner.surface_controls)}

    def own_lifecycle(self, handle):
        self.require_active()
        if not isinstance(handle, PluginHandle):
            raise TypeError("plugin_lifecycle_requires_PluginHandle")
        self._mount.retain(handle)


class QtPluginHost(QObject):
    """Slots/services belong to the composing owner, never to this manager.

    shutdown starts cancellation once and acknowledges only after every retained
    handle drains. Unknown/failed drain keeps the owner alive with diagnostics.
    """
    def __init__(self, parent, *, host_kind, widget_slots, action_slots, services,
                 surface_controls=None, contributions=None, workspace_kind=None,
                 workspace_ui=None, port_access=None, root_kind=None,
                 settings_manager=None, workspace_ports=None):
        if root_kind == "settings.main" or workspace_kind == "settings.main":
            raise ValueError("plugin_protected_root")
        super().__init__(parent)
        self._gui()
        self.host_kind = host_kind
        from uuid import uuid4
        self.instance_id = uuid4().hex
        self.workspace_kind = workspace_kind or host_kind
        self.workspace_ui = workspace_ui
        self.port_access = dict(port_access or {})
        self.port_access.setdefault("plugin.preferences", "read_write_plugin_private")
        self.port_access.setdefault("ui.workspace", "read_write_presentation")
        self.widget_slots, self.action_slots = dict(widget_slots), dict(action_slots)
        self.services = dict(services)
        self.surface_controls = dict(surface_controls or {})
        self.mounts, self.errors = {}, {}
        self._diagnostic_issues = {}
        self.closed = False
        self._callbacks = []
        self._drained = False
        self._polling = False
        self._shutting_down = False
        self._initializing = True
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll_shutdown)
        register_host(self, host_kind=self.host_kind, workspace_kind=self.workspace_kind,
                      instance_id=self.workspace_ui.instance_id if self.workspace_ui else self.instance_id,
                      issues=self._diagnostic_issues)
        parent.installEventFilter(self)
        if contributions is None:
            from .catalog import load_contributions
            contributions = load_contributions(host_kind)
        for spec in contributions:
            self._install(spec)
        self._initializing = False
        self._apply_visibility()
        self._poll_shutdown()
        if workspace_ui is not None and settings_manager is not None:
            from ui_common.workspace_owners import workspace_owner_registry
            self.workspace_ref = workspace_owner_registry().register(
                self.workspace_kind, parent, settings_manager, workspace_ui, self, ports=workspace_ports)

    def service_names(self):
        return set(self.services) | {"plugin.preferences"} | ({"ui.workspace"} if self.workspace_ui else set())

    @staticmethod
    def _gui():
        if not require_qt_gui_thread("application_plugins"):
            raise RuntimeError("plugin_host_requires_gui_thread")

    def _install(self, spec):
        identity = getattr(spec, "id", "invalid")
        mount = None
        try:
            if self.closed:
                raise RuntimeError("plugin_host_inactive")
            if not isinstance(spec, PluginContribution) or spec.api_version != API_VERSION:
                raise ValueError("plugin_api_version_unsupported")
            if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", spec.id) or spec.id in self.mounts:
                raise ValueError("plugin_identity_invalid_or_duplicate")
            if not callable(spec.install) or not isinstance(spec.hidden_surfaces, frozenset):
                raise TypeError("plugin_descriptor_invalid")
            unknown = spec.hidden_surfaces - set(self.surface_controls)
            if unknown:
                raise ValueError("plugin_surface_unavailable:" + ",".join(sorted(unknown)))
            mount = _Mount(spec)
            self.mounts[spec.id] = mount
            handle = spec.install(_ScopedHost(self, mount))
            if not isinstance(handle, PluginHandle):
                raise TypeError("plugin_install_requires_PluginHandle")
            mount.retain(handle)
            if self.closed:
                mount.active = False
                self._stop(mount)
        except Exception as exc:
            self._record_error(str(identity), "install", exc)
            if mount is not None and not mount.failed:
                mount.failed, mount.active = True, False
                for widget in mount.widgets:
                    widget.setEnabled(False)
                    widget.hide()
                for action in mount.actions:
                    action.setEnabled(False)
                    action.setVisible(False)
                self._stop(mount)
                # Failed installation may already own an asynchronous job.
                # Keep its UI until Stop has really drained, even while the
                # healthy workspace and its other contributions remain open.
                self._poll_shutdown()
                if any(item.failed for item in self.mounts.values()):
                    self._timer.start()
        finally:
            if mount is not None:
                mount.installing = False
                if self.closed or mount.failed:
                    self._poll_shutdown()

    def _apply_visibility(self):
        hidden = set().union(*(mount.spec.hidden_surfaces for mount in self.mounts.values()
                               if mount.active and not mount.failed))
        for name, apply in self.surface_controls.items():
            apply(name not in hidden)

    def _record_error(self, identity, stage, exc):
        # Existing owner blockers retain local detail; the shared read model
        # exposes only bounded identities and finite codes.
        prefix = {"install": "", "refresh": "refresh:", "revoke": "shutdown:revoke:",
                  "shutdown": "shutdown:", "cleanup": "shutdown:"}[stage]
        self.errors[identity] = f"{prefix}{type(exc).__name__}: {exc}"
        mount = self.mounts.get(identity)
        if (mount is not None and stage in {"revoke", "shutdown", "cleanup"}
                and mount.teardown_failure is None):
            mount.teardown_failure = self.errors[identity]
        record_error(self._diagnostic_issues, identity, stage, exc)

    def refresh(self):
        self._gui()
        if self.closed:
            return
        if self.workspace_ui is not None:
            self.workspace_ui.catalog()
        for identity, mount in self.mounts.items():
            if mount.active and not mount.failed:
                try:
                    mount.handle.refresh()
                except Exception as exc:
                    self._record_error(identity, "refresh", exc)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange and not self.closed:
            QTimer.singleShot(0, self, self.refresh)
        return False

    def _blocker(self, mount):
        if mount.installing or mount.stop_in_progress:
            return "plugin_lifecycle_in_progress"
        if mount.teardown_failure is not None:
            return mount.teardown_failure
        reason = None
        for handle in tuple(mount.handles):
            try:
                current = handle.transition_blocker() or None
            except Exception as exc:
                record_error(self._diagnostic_issues, mount.spec.id, "drain", exc)
                current = f"plugin_drain_unknown:{type(exc).__name__}"
            reason = reason or current
        return reason

    def transition_blocker(self):
        self._gui()
        return next((f"{mount.spec.title}: {reason}" for mount in self.mounts.values()
                     if (reason := self._blocker(mount))), None)

    def _stop(self, mount):
        if mount.stop_in_progress:
            return
        mount.stop_in_progress = True
        try:
            if not mount.stopping:
                mount.stopping = True
                for port in mount.ports:
                    revoke = getattr(port, "revoke", None)
                    if callable(revoke):
                        try:
                            revoke()
                        except Exception as exc:
                            self._record_error(mount.spec.id, "revoke", exc)
            for handle in tuple(mount.handles):
                if id(handle) in mount.stopped_handle_ids:
                    continue
                mount.stopped_handle_ids.add(id(handle))
                try:
                    handle.shutdown()
                except Exception as exc:
                    self._record_error(mount.spec.id, "shutdown", exc)
        finally:
            mount.stop_in_progress = False

    def _unmount(self, mount):
        while mount.cleanup:
            undo = mount.cleanup[-1]
            try:
                undo()
            except Exception as exc:
                self._record_error(mount.spec.id, "cleanup", exc)
                return False
            mount.cleanup.pop()
        return True

    def shutdown(self, on_complete=None):
        self._gui()
        if self._drained:
            if on_complete is not None:
                on_complete()
            return
        if on_complete is not None and on_complete not in self._callbacks:
            self._callbacks.append(on_complete)
        self.closed = True
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            for mount in tuple(self.mounts.values()):
                mount.active = False
                for widget in mount.widgets:
                    widget.setEnabled(False)
                for action in mount.actions:
                    action.setEnabled(False)
                self._stop(mount)
            self._apply_visibility()
            self._poll_shutdown()
            if not self._drained:
                self._timer.start()
        finally:
            self._shutting_down = False

    def _poll_shutdown(self):
        if self._polling or self._initializing:
            return
        self._polling = True
        try:
            self._poll_shutdown_once()
        finally:
            self._polling = False

    def _poll_shutdown_once(self):
        if not self.closed:
            for identity, mount in tuple(self.mounts.items()):
                if mount.failed and self._blocker(mount) is None and self._unmount(mount):
                    del self.mounts[identity]
            if not self.closed:
                if not any(mount.failed for mount in self.mounts.values()):
                    self._timer.stop()
                return
        if self.transition_blocker():
            return
        if not all(self._unmount(mount) for mount in self.mounts.values()):
            return
        self._timer.stop()
        self._drained = True
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback()


__all__ = ["QtPluginHost"]
