"""Agent-owned metadata and draft editing for a single contributed workspace."""
from __future__ import annotations

from hashlib import sha256
from uuid import uuid4
import weakref

from PySide6.QtCore import QObject
from shiboken6 import isValid
from utils.qt_threading import require_qt_gui_thread
from ui_common.workspace_drafts import MAX_TASK_CHARS


class AgentWorkspaceOwner(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = weakref.ref(window)
        self.identity = uuid4().hex
        self.revision = 0
        self.generation = 0
        self._context = window.context
        window.views.task_edit.textChanged.connect(self._draft_changed)
        window.conversation_changed.connect(self._conversation_changed)

    def _draft_changed(self):
        self.revision += 1

    def _conversation_changed(self, _identity):
        self.generation += 1

    def port(self, require_active):
        window = self.window()
        if window is not None and window.context is not self._context:
            self._context = window.context
            self.generation += 1
        return AgentWorkspacePort(self, require_active)


class AgentWorkspacePort:
    def __init__(self, owner, require_active):
        self._owner, self._guard = owner, require_active
        window = owner.window()
        self._binding = (window.store.session_id, owner.generation, window.context)

    def _admit(self, *, expected_draft_revision=None, mutation=False):
        if not require_qt_gui_thread("agent.workspace"):
            raise RuntimeError("agent_workspace_requires_gui_thread")
        self._guard()
        window = self._owner.window()
        if window is None or not isValid(window):
            raise RuntimeError("agent_workspace_closed")
        if (window.store.session_id != self._binding[0] or self._owner.generation != self._binding[1]
                or window.context is not self._binding[2]):
            raise RuntimeError("agent_workspace_stale")
        if expected_draft_revision is not None and expected_draft_revision != self._owner.revision:
            raise ValueError("agent_workspace_stale_draft")
        if mutation and (window.is_chat_busy() or window._delegated_execution.waiter.active):
            raise RuntimeError("agent_workspace_busy")
        return window

    def describe(self):
        self._admit()
        return {"operations": {"snapshot": "read", "stage_task": "write"},
                "write_precondition": "expected_draft_revision", "submits_model": False,
                "max_task_chars": MAX_TASK_CHARS}

    def snapshot(self):
        window = self._admit()
        return {"workspace_id": self._owner.identity, "session_id": self._binding[0],
                "generation": self._owner.generation, "task_id": window._task_state.task_id,
                "task_kind": "program", "phase": window._task_state.phase,
                "draft_revision": self._owner.revision,
                "draft_chars": len(window.views.task_edit.toPlainText()),
                "max_draft_chars": MAX_TASK_CHARS,
                "busy": bool(window.is_chat_busy() or window._delegated_execution.waiter.active)}

    def stage_task(self, message, *, expected_draft_revision):
        if type(expected_draft_revision) is not int:
            raise ValueError("agent_workspace_draft_revision_required")
        window = self._admit(expected_draft_revision=expected_draft_revision, mutation=True)
        if not isinstance(message, str) or not message.strip() or len(message) > MAX_TASK_CHARS:
            raise ValueError("agent_workspace_task_invalid")
        before = window.views.task_edit.toPlainText()
        draft = before + "\n\n" + message if before else message
        if len(draft) > MAX_TASK_CHARS:
            raise ValueError("agent_workspace_draft_size_limit")
        # set_initial_task strips a task and skips a repeated one. This reviewed
        # append preserves both the existing composer and supplied text exactly.
        window.views.task_edit.append_text(message)
        actual = window.views.task_edit.toPlainText()
        return {"task_submitted": False, "task_kind": "program", "draft_revision": self._owner.revision,
                "requested_sha256": sha256(draft.encode("utf-8")).hexdigest(),
                "editor_normalized": actual != draft,
                "draft_sha256": sha256(actual.encode("utf-8")).hexdigest()}


def build_plugin_services(window):
    from gui.settings_plugin_port import build_plugin_services as appearance_services

    owner = getattr(window, "_plugin_workspace_owner", None)
    if owner is None:
        owner = window._plugin_workspace_owner = AgentWorkspaceOwner(window)
    return {"agent.workspace": owner.port,
            **appearance_services(window.runtime.settings_manager)}


__all__ = ["AgentWorkspacePort"]
