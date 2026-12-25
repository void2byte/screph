"""Generic Qt contribution host. This module has no domain plugin imports."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QEvent, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from application_plugins.diagnostics import register_host, record_error

from .api import ImageSnapshot, PluginHandle
from .catalog import get_registry

logger = logging.getLogger(__name__)


@dataclass
class _Mount:
    spec: object
    containers: dict[str, QWidget] = field(default_factory=dict)
    actions: list[QAction] = field(default_factory=list)
    handle: PluginHandle = field(default_factory=PluginHandle)
    surfaces: dict[str, QWidget] = field(default_factory=dict)
    ports: list = field(default_factory=list)
    failed: bool = False
    stopping: bool = False
    shutdown_error: str = ""
    cleanup_error: str = ""


class QtExtensionHost:
    """One scoped capability port per plugin installation."""
    def __init__(self, manager, mount):
        self._manager = manager
        self._mount = mount
        self.parent = manager.panel

    def add_widget(self, widget, *, slot="cv.workspace"):
        self.require_active()
        if not isinstance(widget, QWidget) or slot not in {"cv.header", "cv.workspace"}:
            raise ValueError("extension_widget_slot_invalid")
        container = self._container(slot)
        container.layout().addWidget(widget)

    def _container(self, slot):
        if slot not in self._mount.containers:
            container = QWidget(self.parent)
            container.setObjectName("extension_" + self._mount.spec.id + "_" + slot)
            layout = QVBoxLayout(container)
            layout.setContentsMargins(0, 0, 0, 0)
            self._mount.containers[slot] = container
            if slot == "cv.header":
                self.parent.layout().insertWidget(0, container)
            else:
                self._manager.workspace_layout.addWidget(container)
        return self._mount.containers[slot]

    def add_action(self, action, *, slot="shell.file"):
        self.require_active()
        if not isinstance(action, QAction) or slot != "shell.file":
            raise ValueError("extension_action_slot_invalid")
        if action.parent() is None:
            action.setParent(self.parent)
        self._mount.actions.append(action)
        self._manager.attach_actions()

    def image_snapshot(self):
        self.require_active()
        # Input acquisition stays with the CV owner; return a detached image.
        panel = self._manager.panel
        port = panel.context_ports.input
        snapshot = port.capture_selected_roi(panel)
        if snapshot is None:
            snapshot = port.capture_full_image(panel)
        if snapshot is None:
            raise ValueError(QCoreApplication.translate("QtExtensionHost", "Нет изображения для обработки. Откройте источник или выделите область."))
        image = snapshot.image.copy()
        image.setflags(write=False)
        return ImageSnapshot(image, snapshot.canonical_source_ref, snapshot.source_revision, tuple(snapshot.rect))

    def service(self, name):
        self.require_active()
        if name == "plugin.preferences":
            from application_plugins.preferences_port import PluginPreferencesPort
            port = PluginPreferencesPort(self._mount.spec.id, self.require_active)
        else:
            from .owner_adapter import owner_service
            port = owner_service(self._manager.panel, name, guard=self.require_active)
        self._mount.ports.append(port)
        return port

    def describe(self):
        """Detached machine-readable public contract and available surfaces."""
        self.require_active()
        from .contract import describe_api
        from .surfaces import available_surfaces
        result = describe_api()
        result["available_block_surfaces"] = list(available_surfaces(self._manager.panel))
        result["plugin_id"] = self._mount.spec.id
        result["workspace_kind"] = "cv"
        if getattr(getattr(self._manager.panel, "mw", None), "settings_manager", None) is not None:
            from .owner_adapter import owner_service
            result["services"]["settings.appearance"] = owner_service(
                self._manager.panel, "settings.appearance", guard=self.require_active,
            ).describe()
        return result

    def own_lifecycle(self, handle):
        self.require_active()
        if not isinstance(handle, PluginHandle):
            raise TypeError("extension_lifecycle_requires_PluginHandle")
        self._mount.handle = handle

    def require_active(self):
        from utils.qt_threading import require_qt_gui_thread
        if not require_qt_gui_thread("mode_plugins"):
            raise RuntimeError("extension_requires_gui_thread")
        from shiboken6 import isValid
        if not isValid(self._manager) or not isValid(self.parent):
            raise RuntimeError("extension_context_inactive")
        from screen_selector.cv.extension_policy import panel_context
        mode, context = panel_context(self._manager.panel)
        spec = self._mount.spec
        registry = get_registry()
        policy = registry.policy(mode, context)
        installed = registry.resolve(spec.mode, spec.context)
        active = ((spec.mode == mode and spec.context in {"default", context})
                  or (mode == "general" and context == "default" and spec.context == "default"))
        if (self._manager.closed or self._mount.failed or self._mount.stopping
                or not active or not installed.selectable
                or spec.surface_id in policy.hidden_surfaces
                or installed.id != spec.id
                or self._manager.mounts.get(spec.id) is not self._mount):
            raise RuntimeError("extension_context_inactive")


class PanelExtensions(QObject):
    def __init__(self, panel, workspace_layout):
        super().__init__(panel)
        self.panel = panel
        self.workspace_layout = workspace_layout
        self.mounts: dict[str, _Mount] = {}
        self.error = ""
        self.closed = False
        self._drained = False
        self.instance_id = uuid4().hex
        self.issues = {}
        register_host(self, host_kind="mode", workspace_kind="cv",
                      instance_id=self.instance_id, issues=self.issues)
        self.common_surfaces = {}
        self.failed_installs = {}
        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(30)
        self._drain_timer.timeout.connect(self._poll_failed_installs)
        self.notice = QLabel(panel)
        self.notice.setWordWrap(True)
        self.notice.hide()
        workspace_layout.addWidget(self.notice)
        panel.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange and not self.closed:
            QTimer.singleShot(0, self, self.refresh)
        return False

    def attach_actions(self):
        menu = getattr(getattr(self.panel, "mw", None), "_selector_file_menu", None)
        if menu is not None:
            for mount in self.mounts.values():
                for action in mount.actions:
                    if action not in menu.actions():
                        menu.addAction(action)

    def _install(self, spec):
        mount = _Mount(spec)
        self.mounts[spec.id] = mount
        try:
            if spec.install is not None:
                handle = spec.install(QtExtensionHost(self, mount))
                if not isinstance(handle, PluginHandle):
                    raise TypeError("extension_install_requires_PluginHandle")
                mount.handle = handle
        except Exception as exc:
            record_error(self.issues, spec.id, "install", exc)
            mount.failed = True
            self._discard(mount)
            raise
        return mount

    def _discard(self, mount):
        # Revoke the scoped host before Stop; retained worker callbacks must not
        # acquire fresh owner authority while cancellation is pending.
        mount.failed = True
        for action in mount.actions:
            action.setEnabled(False)
            action.setVisible(False)
        for widget in mount.containers.values():
            widget.setEnabled(False)
            widget.hide()
        self._shutdown_mount(mount)
        if self._mount_blocker(mount):
            self._drain_timer.start()
            return
        if not self._remove_mount(mount):
            self._drain_timer.start()

    def _remove_mount(self, mount):
        try:
            while mount.actions:
                action = mount.actions[-1]
                menu = getattr(getattr(self.panel, "mw", None), "_selector_file_menu", None)
                if menu is not None:
                    menu.removeAction(action)
                action.deleteLater()
                mount.actions.pop()
            while mount.containers:
                slot = next(iter(mount.containers))
                widget = mount.containers[slot]
                widget.hide()
                widget.deleteLater()
                del mount.containers[slot]
        except Exception as exc:
            record_error(self.issues, mount.spec.id, "cleanup", exc)
            mount.cleanup_error = f"extension_cleanup_failed:{type(exc).__name__}: {exc}"
            return False
        mount.cleanup_error = ""
        self.mounts.pop(mount.spec.id, None)
        return True

    def _poll_failed_installs(self):
        pending = False
        for mount in list(self.mounts.values()):
            if not mount.failed:
                continue
            if self._mount_blocker(mount):
                pending = True
            elif not self._remove_mount(mount):
                pending = True
        if self.closed:
            # Existing close owners retain Qt deletion authority. Diagnostics
            # may retire this host only when Stop and drain are both known.
            self._drained = self.transition_blocker() is None and not pending
            pending = pending or not self._drained
        if not pending:
            self._drain_timer.stop()

    def refresh(self):
        if self.closed:
            return
        from screen_selector.cv.extension_policy import panel_context
        try:
            mode, context = panel_context(self.panel)
            registry = get_registry()
            policy = registry.policy(mode, context)
            desired = (list(item for item in registry.modes() if item.selectable)
                       if mode == "general" and context == "default" else [registry.mode(mode)])
            if context != "default":
                desired.append(registry.resolve(mode, context))
            desired = [spec for spec in desired if spec.surface_id not in policy.hidden_surfaces]
            active = {spec.id for spec in desired}
            for spec in desired:
                if spec.id not in self.mounts:
                    try:
                        if spec.id in self.failed_installs:
                            raise RuntimeError(self.failed_installs[spec.id])
                        self._install(spec)
                    except Exception as exc:
                        self.failed_installs[spec.id] = str(exc)
                        if mode != "general" or context != "default" or spec.mode == "general":
                            raise
                        logger.exception("Optional contribution unavailable in General: %s", spec.id)
            for identity, mount in self.mounts.items():
                if mount.failed:
                    continue
                enabled = identity in active
                for container in mount.containers.values():
                    container.setVisible(enabled)
                    container.setEnabled(enabled)
                for action in mount.actions:
                    action.setVisible(enabled)
                    action.setEnabled(enabled)
                if enabled:
                    try:
                        mount.handle.refresh()
                    except Exception as exc:
                        record_error(self.issues, identity, "refresh", exc)
                        raise
                for surface_id, widget in mount.surfaces.items():
                    widget.setVisible(enabled and surface_id not in policy.hidden_surfaces)
            for surface_id, widget in self.common_surfaces.items():
                widget.setVisible(surface_id not in policy.hidden_surfaces)
            from .surfaces import apply_surface_policy
            apply_surface_policy(self.panel, policy.hidden_surfaces)
            self.attach_actions()
            self.error = ""
            self.notice.setVisible(bool(self.failed_installs))
            if self.failed_installs:
                self.notice.setText(self.tr("Некоторые расширения недоступны: {plugins}.").format(plugins=", ".join(self.failed_installs)))
        except Exception as exc:
            self.error = str(exc)
            for mount in self.mounts.values():
                for container in mount.containers.values():
                    container.hide()
                for action in mount.actions:
                    action.setVisible(False)
                    action.setEnabled(False)
            self.notice.setText(self.tr("Расширение недоступно: {error}. Выберите доступный режим; сохранённые данные сохранены.").format(error=exc))
            self.notice.show()
            logger.exception("Extension context refresh failed")
            raise

    def transition_blocker(self):
        for mount in self.mounts.values():
            reason = self._mount_blocker(mount) or mount.cleanup_error
            if reason:
                return str(reason)
        return None

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        for mount in self.mounts.values():
            self._shutdown_mount(mount)
            for action in mount.actions:
                action.setEnabled(False)
                action.setVisible(False)
        self._poll_failed_installs()
        if not self._drained:
            self._drain_timer.start()

    def _mount_blocker(self, mount):
        if mount.shutdown_error:
            return mount.shutdown_error
        try:
            return mount.handle.transition_blocker() or None
        except Exception as exc:
            record_error(self.issues, mount.spec.id, "drain", exc)
            return f"extension_drain_unknown:{type(exc).__name__}: {exc}"

    def _shutdown_mount(self, mount):
        if mount.stopping:
            return
        mount.stopping = True
        for port in mount.ports:
            revoke = getattr(port, "revoke", None)
            if callable(revoke):
                try:
                    revoke()
                except Exception as exc:
                    record_error(self.issues, mount.spec.id, "revoke", exc)
                    mount.shutdown_error = f"extension_shutdown_revoke:{type(exc).__name__}: {exc}"
        try:
            mount.handle.shutdown()
        except Exception as exc:
            record_error(self.issues, mount.spec.id, "shutdown", exc)
            # A failed Stop cannot establish drain. Keep the mount and expose
            # the blocker instead of deleting a possibly running Qt owner.
            mount.shutdown_error = f"extension_shutdown_failed:{type(exc).__name__}: {exc}"
            logger.exception("Extension shutdown failed: %s", mount.spec.id)


def install_panel_extensions(panel, workspace_layout):
    manager = PanelExtensions(panel, workspace_layout)
    panel.extension_host = manager
    from .owner_adapter import register_common_surfaces
    register_common_surfaces(manager)
    panel.context_ports.close_callbacks.append(manager.shutdown)
    # Layout construction precedes some of the shared panel controls. The first
    # mount is deferred until their owner has completed construction.
    def initial_refresh():
        if not manager.closed:
            try:
                manager.refresh()
            except Exception:
                pass  # The host presents the explicit unavailable state.
    # A closed parent can destroy the panel without sending it closeEvent.
    # Binding the deferred call to its QObject cancels it with that Qt tree.
    QTimer.singleShot(0, manager, initial_refresh)
    return manager


def refresh_panel_extensions(panel):
    manager = getattr(panel, "extension_host", None)
    if manager is not None:
        manager.refresh()


def attach_panel_actions(panel):
    manager = getattr(panel, "extension_host", None)
    if manager is not None:
        manager.attach_actions()


def panel_extension_blocker(panel):
    manager = getattr(panel, "extension_host", None)
    return manager.transition_blocker() if manager is not None else None


def shutdown_panel_extensions(panel):
    manager = getattr(panel, "extension_host", None)
    if manager is not None:
        manager.shutdown()
