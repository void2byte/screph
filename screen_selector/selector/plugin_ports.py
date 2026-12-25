"""Selector-owned scoped services for application plugin composition.

The external contract is the returned service, never the window or Canvas.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from uuid import uuid4

from utils.qt_threading import require_qt_gui_thread
from .application.element_commands import ElementCommandService, QUERY_SCHEMA, INSPECT_OBJECTS_SCHEMA


class SelectorCommandsPort:
    """A mount-local facade over the existing reviewed command owner."""

    def __init__(self, owner, *, require_active):
        self._owner = owner
        self._require_active = require_active
        self._canvas = owner.canvas_controller
        self._identity = self._project_identity()
        self._commands = ElementCommandService(self._canvas)
        self._pending = OrderedDict()
        self._owner_id = uuid4().hex

    def _project_identity(self):
        canvas = self._owner.canvas_controller
        manager = canvas.data_manager
        history = canvas.main_window_logic.project_undo_service
        project_id = manager.current_project_id
        if not isinstance(project_id, str) or not project_id:
            raise ValueError("selector_project_unavailable")
        return canvas, manager, project_id, history, history.project_generation

    def _admit(self, *, mutation=False):
        if not require_qt_gui_thread("selector.plugin_ports"):
            raise RuntimeError("plugin_service_requires_gui_thread")
        self._require_active()
        if self._project_identity() != self._identity:
            raise RuntimeError("selector_project_changed")
        if mutation:
            panel = getattr(self._owner, "cv_panel_widget", None)
            jobs = getattr(getattr(panel, "context_ports", None), "jobs", None)
            if bool(getattr(jobs, "is_running", False)):
                raise RuntimeError("selector_operation_active")

    def snapshot(self) -> dict:
        self._admit()
        revision = self._commands.capture_turn_revision()
        return {"owner_id": self._owner_id, "project_id": self._identity[2],
                "project_generation": self._identity[4], "revision": revision.digest,
                "source_revision": revision.source_revision,
                "coordinates": "source_image_px"}

    def describe(self) -> dict:
        self._admit()
        return {"scope": "active_plugin_project", "coordinates": "source_image_px",
                "query_schema": deepcopy(QUERY_SCHEMA), "inspect_schema": deepcopy(INSPECT_OBJECTS_SCHEMA),
                "operations": ["select", "visibility", "lock", "rename", "delete", "area", "grid"],
                "page_size": 50, "max_results": 5000, "max_previews": 32,
                "review_required": True, "apply_single_use": True}

    def query(self, filters: dict) -> dict:
        self._admit()
        return self._commands.query(filters)

    def read_query_page(self, query_ref: str, offset: int = 0) -> dict:
        self._admit()
        return self._commands.read_query_page(query_ref, offset)

    def inspect_objects(self, arguments: dict) -> dict:
        self._admit()
        return self._commands.inspect_objects(arguments)

    def prepare(self, query_ref: str, operation: str, arguments: dict) -> dict:
        self._admit(mutation=True)
        arguments = deepcopy(arguments)
        token, preview = self._commands.prepare(query_ref, operation, arguments)
        self._pending[token] = (query_ref, operation, arguments)
        while len(self._pending) > self._commands.CACHE_LIMIT:
            expired, _ = self._pending.popitem(last=False)
            self._commands.discard(expired)
        return {**preview, "token": token}

    def apply(self, token: str) -> dict:
        self._admit(mutation=True)
        prepared = self._pending.pop(token, None)
        if prepared is None:
            raise ValueError("selector_preview_expired")
        return self._commands.apply(token, *prepared)

    def discard(self, token: str) -> None:
        self._admit()
        self._pending.pop(token, None)
        self._commands.discard(token)


def build_plugin_services(owner) -> dict:
    """Internal composition: owner is the exact Selector MainWindow."""
    from mode_plugins.owner_adapter import owner_service

    services = {"selector.commands": lambda require_active: SelectorCommandsPort(
        owner, require_active=require_active)}
    for name in ("selector.authoring", "cv.authoring", "project.target"):
        services[name] = lambda require_active, name=name: owner_service(
            owner.cv_panel_widget, name, guard=require_active)
    return services


__all__ = ["SelectorCommandsPort"]
