"""Finite owner-published UI capabilities; no discovery or arbitrary Qt access."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtWidgets import QWidget, QVBoxLayout


@dataclass
class WorkspaceSurface:
    id: str
    title: str
    visible: object
    allow: object
    get_title: object = None
    set_title: object = None
    enabled: object = None


@dataclass
class WorkspaceAction:
    id: str
    title: object
    enabled: object
    invoke: object
    visible: object = None
    agent_invocable: bool = False
    revision: object = None


class WorkspaceUi:
    """Presentation overlays combine per lease, independently of owner state."""
    def __init__(self, workspace_kind, *, surfaces=(), actions=()):
        self.workspace_kind = workspace_kind
        self.instance_id = uuid4().hex
        self.surfaces = {item.id: item for item in surfaces}
        self.actions = {item.id: item for item in actions}
        self._overlays = {}
        self._titles = {}
        self._policy = {}
        self._revision = 0
        self._fingerprint = None

    def _apply(self):
        for key, surface in self.surfaces.items():
            overlays = [values[key] for values in self._overlays.values() if key in values]
            surface.allow(self._policy.get(key, True) and all(value.get("visible", True) for value in overlays))
            if surface.set_title is not None:
                current = str(surface.get_title())
                state = self._titles.get(key)
                if state is None:
                    state = self._titles[key] = [current, None]
                elif current != state[1]:
                    state[0] = current  # owner retranslation/rename supersedes old base
                titles = [value["title"] for value in overlays if "title" in value]
                value = titles[-1] if titles else state[0]
                if current != value:
                    surface.set_title(value)
                state[1] = value

    def catalog(self):
        self._apply()
        surfaces = [{"id": key, "title": str(item.get_title()) if item.get_title else item.title,
                     "visible": bool(item.visible()), "title_editable": item.set_title is not None,
                     "enabled": bool(item.enabled()) if item.enabled else True}
                    for key, item in self.surfaces.items()]
        actions = [{"id": key, "title": str(item.title()), "enabled": bool(item.enabled()),
                    "visible": bool(item.visible()) if item.visible else True,
                    "agent_invocable": item.agent_invocable,
                    "context_revision": item.revision() if item.revision else None}
                   for key, item in self.actions.items()]
        fingerprint = repr((surfaces, actions, self._overlays))
        if fingerprint != self._fingerprint:
            self._revision += 1
            self._fingerprint = fingerprint
        return {"workspace_kind": self.workspace_kind, "instance_id": self.instance_id,
                "revision": self._revision, "surfaces": surfaces, "actions": actions}

    def port(self, guard, cleanup, *, lease=None):
        lease = lease or uuid4().hex
        if lease not in self._overlays:
            self._overlays[lease] = {}
            def release():
                self._overlays.pop(lease, None)
                self.catalog()
            cleanup.append(release)
        return WorkspaceUiPort(self, lease, guard)

    def set_allowed(self, identity, allowed):
        self._policy[identity] = bool(allowed)
        self._apply()


class WorkspaceUiPort:
    def __init__(self, owner, lease, guard):
        self._owner, self._lease, self._guard = owner, lease, guard

    def catalog(self):
        self._guard()
        return self._owner.catalog()

    def _admit(self, revision):
        snapshot = self.catalog()
        if type(revision) is not int or revision != snapshot["revision"]:
            raise RuntimeError("plugin_ui_revision_stale")

    def set_surface(self, surface_id, *, expected_revision, visible=None, title=None):
        self._admit(expected_revision)
        surface = self._owner.surfaces.get(surface_id)
        if surface is None:
            raise ValueError("plugin_ui_surface_unavailable")
        values = dict(self._owner._overlays[self._lease].get(surface_id, {}))
        if visible is not None:
            if type(visible) is not bool:
                raise TypeError("plugin_ui_visibility_requires_bool")
            values["visible"] = visible
        if title is not None:
            if surface.set_title is None:
                raise ValueError("plugin_ui_title_readonly")
            if not isinstance(title, str) or not title.strip() or len(title) > 160:
                raise ValueError("plugin_ui_title_invalid")
            values["title"] = title
        self._owner._overlays[self._lease][surface_id] = values
        return self.catalog()

    def reset_surface(self, surface_id, *, expected_revision):
        self._admit(expected_revision)
        if surface_id not in self._owner.surfaces:
            raise ValueError("plugin_ui_surface_unavailable")
        self._owner._overlays[self._lease].pop(surface_id, None)
        return self.catalog()

    def invoke_action(self, action_id, *, expected_revision):
        self._admit(expected_revision)
        action = self._owner.actions.get(action_id)
        if action is None:
            raise ValueError("plugin_ui_action_unavailable")
        if not action.enabled() or (action.visible is not None and not action.visible()):
            raise RuntimeError("plugin_ui_action_disabled")
        action.invoke()
        return {"invoked": True, "revision": self.catalog()["revision"]}


def gated_surface(identity, widget, *, layout=None, splitter=None, dock=None,
                  title=None, get_title=None, set_title=None):
    """A separate presentation gate preserves the child's owner/user visibility.

    The owner keeps its original widget and state. Only the explicit mounting
    container is hidden; hiding or disabling the child while gated is retained.
    """
    hidden = widget.isHidden()
    # Parenting to a QSplitter before replaceWidget would insert a sibling and
    # make Qt reject replacement. The explicit mounting call owns reparenting.
    gate = QWidget(None if splitter is not None else widget.parentWidget())
    gate.setObjectName("pluginSurface_" + identity.replace(".", "_"))
    if dock is not None:
        dock.setWidget(gate)
    elif splitter is not None:
        sizes = splitter.sizes()
        splitter.replaceWidget(splitter.indexOf(widget), gate)
        splitter.setSizes(sizes)
    elif layout is not None:
        index = layout.indexOf(widget)
        if index < 0:
            gate.deleteLater()
            raise ValueError("plugin_surface_not_in_owner_layout:" + identity)
        # ``replaceWidget`` would hand the old item to Python: alive it keeps the first height of the
        # surface, deleted from here it crashes the window at its end. ``addWidget`` below lets Qt drop it.
        layout.insertWidget(index, gate, layout.stretch(index))
    else:
        raise ValueError("plugin_surface_mount_required")
    box = QVBoxLayout(gate)
    box.setContentsMargins(0, 0, 0, 0)
    box.addWidget(widget)
    widget.setVisible(not hidden)
    gate.show()
    return WorkspaceSurface(identity, title or identity,
                            lambda: not gate.isHidden() and not widget.isHidden(),
                            gate.setVisible, get_title, set_title, widget.isEnabled)


def action_binding(identity, action, *, agent_invocable=False, revision=None):
    return WorkspaceAction(identity, action.text, action.isEnabled,
                           action.trigger if hasattr(action, "trigger") else action.click,
                           action.isVisible, agent_invocable, revision)


__all__ = ["WorkspaceUi", "WorkspaceUiPort", "WorkspaceSurface", "WorkspaceAction",
           "gated_surface", "action_binding"]
