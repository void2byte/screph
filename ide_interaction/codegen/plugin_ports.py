"""Scoped Code owner ports. Editor mutations use acknowledged owner operations."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path, PureWindowsPath
from threading import Event
from uuid import uuid4

from shiboken6 import isValid
from utils.qt_threading import require_qt_gui_thread
from runtime.agent_skills.task_kind import TaskKind
from ui_common.workspace_drafts import MAX_TASK_CHARS

MAX_OPEN_DOCUMENTS = 100


def require_code_gui():
    if not require_qt_gui_thread("code.workspace"):
        raise RuntimeError("code_workspace_requires_gui_thread")


class CodeWorkspaceOwner:
    """One identity/generation owner per Code widget; snapshots are metadata only."""
    def __init__(self, widget, initial_root):
        self.widget = widget
        self.initial_root = Path(initial_root)
        self.identity = uuid4().hex
        self.generation = 0
        self.draft_revision = 0
        self._binding = None
        self._generation_stop = Event()
        widget.destroyed.connect(lambda: self._generation_stop.set())
        widget.chat_input.textChanged.connect(self._draft_changed)

    def _draft_changed(self):
        self.draft_revision += 1

    def binding(self):
        widget = self.widget
        root = Path(widget._output_dir or (widget._project_json.parent if widget._project_json else self.initial_root)).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("code_workspace_directory_required")
        project = str(Path(widget._project_json).resolve()) if widget._project_json else None
        binding = (str(root), project)
        if binding != self._binding:
            self.invalidate()
            self._binding = binding
        return binding

    def port(self, guard=lambda: None):
        require_code_gui()
        binding = self.binding()
        return CodeWorkspacePort(self, guard, self.generation, binding)

    def draft_port(self, guard):
        return CodeDraftPort(self.port(guard))

    def invalidate(self):
        self._generation_stop.set()
        self._generation_stop = Event()
        self._binding = None
        self.generation += 1


class CodeWorkspacePort:
    def __init__(self, owner, guard, generation, binding):
        self.owner, self.guard = owner, guard
        self.generation, self.binding = generation, binding
        self._generation_stop = owner._generation_stop

    @staticmethod
    def _busy(widget):
        transition = getattr(widget, "desktop_transition", None)
        return bool(widget.editor_session_controller.document_operation_busy
                    or widget._tasks.any_running()
                    or (transition is not None and transition.busy)
                    or widget._file_runner_manager.active_status()["is_running"])

    def _admit(self, *, expected_generation=None, mutation=False):
        require_code_gui()
        self.guard()
        widget = self.owner.widget
        if not isValid(widget) or getattr(widget, "_background_tasks_stopping", False):
            raise RuntimeError("code_workspace_closed")
        binding = self.owner.binding()
        if binding != self.binding or self.owner.generation != self.generation:
            raise RuntimeError("code_workspace_stale")
        if expected_generation is not None and expected_generation != self.generation:
            raise RuntimeError("code_workspace_generation_mismatch")
        if mutation and self._busy(widget):
            raise RuntimeError("code_workspace_busy")
        return widget

    @staticmethod
    def _document(snapshot):
        return {"document_id": snapshot.document_id, "path": snapshot.file_path,
                "version": snapshot.version, "dirty": bool(snapshot.dirty),
                "language": snapshot.language}

    def _document_in_scope(self, snapshot):
        if not snapshot.file_path:
            return True
        try:
            return Path(snapshot.file_path).resolve().is_relative_to(Path(self.binding[0]))
        except (OSError, ValueError, RuntimeError):
            return False

    def snapshot(self):
        widget = self._admit()
        editor = widget.editor_session_controller
        documents = [item for item in editor.document_store.snapshots() if self._document_in_scope(item)]
        active = editor.active_snapshot()
        if active is not None and not self._document_in_scope(active):
            active = None
        return {"workspace_id": self.owner.identity, "generation": self.generation,
                "root": self.binding[0], "project_path": self.binding[1],
                "task_kind": TaskKind.CODE.value, "task_type": widget.tr("Работа с кодом"),
                "active_document": self._document(active) if active else None,
                "documents": [self._document(item) for item in documents[:MAX_OPEN_DOCUMENTS]],
                "documents_truncated": len(documents) > MAX_OPEN_DOCUMENTS,
                "busy": self._busy(widget)}

    def open_file(self, relative_path, *, expected_generation=None):
        widget = self._admit(expected_generation=expected_generation, mutation=True)
        path = self._file_path(relative_path)
        snapshot = widget.editor_session_controller.open_path(path)
        if snapshot is None:
            raise RuntimeError("code_workspace_open_failed")
        return {"opened": True, "generation": self.generation,
                "document": self._document(snapshot), "task_kind": "code"}

    def _file_path(self, relative_path):
        self._admit()
        if not isinstance(relative_path, str) or not relative_path or len(relative_path) > 4096:
            raise ValueError("code_workspace_path_invalid")
        parts = relative_path.replace("\\", "/").split("/")
        if (PureWindowsPath(relative_path).drive or relative_path.startswith(("/", "\\"))
                or any(part in {"", ".", ".."} or ":" in part or any(ord(c) < 32 for c in part) for part in parts)):
            raise ValueError("code_workspace_relative_path_required")
        root = Path(self.binding[0])
        raw = self.owner.widget._output_dir or (self.owner.widget._project_json.parent
              if self.owner.widget._project_json else self.owner.initial_root)
        for component in (Path(raw).absolute(), *Path(raw).absolute().parents):
            if component.is_symlink() or component.is_junction():
                raise ValueError("code_workspace_links_rejected")
        path = root
        for part in parts:
            path = path / part
            if path.is_symlink() or path.is_junction():
                raise ValueError("code_workspace_links_rejected")
        path = path.resolve(strict=True)
        if not path.is_file() or not path.is_relative_to(root):
            raise ValueError("code_workspace_path_outside_root")
        return path

    def stage_task(self, message, *, expected_generation=None):
        widget = self._admit(expected_generation=expected_generation, mutation=True)
        if not isinstance(message, str) or not message.strip() or len(message) > MAX_TASK_CHARS:
            raise ValueError("code_workspace_task_invalid")
        existing = widget.chat_input.toPlainText()
        draft = existing + "\n\n" + message if existing else message
        if len(draft) > MAX_TASK_CHARS:
            raise ValueError("code_workspace_draft_size_limit")
        # The ordinary initial-message helper strips text. Reviewed appends
        # preserve the human composer and every supplied character verbatim.
        widget.chat_input.append_text(message)
        actual = widget.chat_input.toPlainText()
        return {"opened": True, "task_submitted": False, "task_kind": "code",
                "generation": self.generation,
                "requested_sha256": sha256(draft.encode("utf-8")).hexdigest(),
                "editor_normalized": actual != draft,
                "draft_sha256": sha256(actual.encode("utf-8")).hexdigest()}


class CodeDraftPort:
    """Neutral draft/file projection, composed from the existing Code owner."""
    def __init__(self, workspace):
        self.workspace = workspace

    def snapshot(self):
        widget = self.workspace._admit()
        state = self.workspace.snapshot()
        root = Path(self.workspace.binding[0])
        def document(row):
            if row is None:
                return None
            return {**row, "path": str(Path(row["path"]).relative_to(root)) if row["path"] else None}
        draft = widget.chat_input.toPlainText()
        context = getattr(getattr(widget, "agent_conversation_replay_controller", None), "identity", None)
        return {key: state[key] for key in ("workspace_id", "generation", "task_kind", "busy")} | {
            "root_name": root.name, "project_bound": bool(self.workspace.binding[1]),
            "project_identity": sha256(str(self.workspace.binding).encode("utf-8")).hexdigest(),
            "conversation": ({key: getattr(context, key) for key in ("session_id", "conversation_id", "backend")}
                             if context is not None else None),
            "active_document": document(state["active_document"]),
            "documents": [document(row) for row in state["documents"]],
            "documents_truncated": state["documents_truncated"],
            "draft_revision": self.workspace.owner.draft_revision,
            "draft_sha256": sha256(draft.encode("utf-8")).hexdigest(), "draft_chars": len(draft),
            "max_draft_chars": MAX_TASK_CHARS}

    def file_metadata(self, relative_path):
        from .editor_documents.save_operations import document_file_identity
        path = self.workspace._file_path(relative_path)
        return {"relative_path": path.relative_to(Path(self.workspace.binding[0])).as_posix(),
                "file_identity": list(document_file_identity(path))}

    def open_file(self, relative_path):
        self.file_metadata(relative_path)
        result = self.workspace.open_file(relative_path, expected_generation=self.workspace.generation)
        return {**result, "document": self.snapshot()["active_document"], "task_submitted": False}

    def stage_task(self, message, *, expected_draft_revision):
        if self.snapshot()["draft_revision"] != expected_draft_revision:
            raise ValueError("code_workspace_stale_draft")
        return self.workspace.stage_task(message, expected_generation=self.workspace.generation)


def build_plugin_services(widget):
    from gui.settings_plugin_port import build_plugin_services as appearance_services

    owner = widget.code_workspace_owner
    return {"code.workspace": owner.port,
            "code.documents": lambda guard: CodeDocumentsPort(owner.port(guard)),
            **appearance_services(widget.settings_manager)}


class CodeDocumentsPort:
    """Read/replace/save open documents in this workspace, never the global registry.

    A pending receipt is not a completed edit. Poll operation_status until the
    editor acknowledges it. Each replacement preview is consumed once.
    """
    def __init__(self, workspace):
        self._workspace = workspace
        self._previews = {}
        self._operations = set()
        self._revoked = False
        self._worker_stop = Event()
        widget = workspace._admit()
        self._editor = widget.editor_session_controller.agent_documents

    def _admit(self, document_id=None, *, expected_revision=None, mutation=False):
        if self._revoked:
            raise RuntimeError("code_documents_inactive")
        widget = self._workspace._admit(mutation=mutation)
        if document_id is None:
            return widget
        if not isinstance(document_id, str):
            raise ValueError("code_document_id_invalid")
        snapshot = widget.editor_session_controller.document_store.document_snapshot(document_id)
        if snapshot is None:
            raise ValueError("code_document_unavailable")
        if not self._workspace._document_in_scope(snapshot):
            raise ValueError("code_document_outside_workspace")
        if expected_revision is not None and self._editor.revision(snapshot) != expected_revision:
            raise ValueError("code_document_stale_revision")
        return snapshot

    def describe(self):
        self._admit()
        return {"scope": "open_workspace_documents", "max_text_chars": 120_000,
                "operations": {"documents": "read", "read": "read", "preview_replace": "preview",
                               "apply_replace": "write", "save": "write", "operation_status": "read",
                               "cancel": "cancel_owned"},
                "write_preconditions": ["workspace_generation", "document_revision", "editor_checkpoint"],
                "completion": "acknowledged_operation"}

    def documents(self):
        self._admit()
        rows = []
        for row in self._editor.documents():
            try:
                self._admit(row["document_id"])
            except ValueError as error:
                if str(error) == "code_document_outside_workspace":
                    continue
                raise
            rows.append(dict(row))
        return rows[:MAX_OPEN_DOCUMENTS]

    @staticmethod
    def _revision(value):
        if not isinstance(value, str) or not value:
            raise ValueError("code_document_revision_required")

    def _execute(self, kind, document_id, expected_revision, text=None):
        self._revision(expected_revision)
        self._admit(document_id, expected_revision=expected_revision, mutation=True)
        # Recheck the lease, root and document at queued dispatch and immediately
        # before the existing editor owner applies its checkpoint/save.
        authorize = lambda: self._admit(document_id)
        # The I/O hook captures only Events. It never calls a GUI guard or
        # reads QWidget/controller state from the worker thread.
        stops = (self._worker_stop, self._workspace._generation_stop)

        def authorize_worker():
            if any(stop.is_set() for stop in stops):
                raise RuntimeError("code_documents_inactive")

        receipt = self._editor.execute(kind, document_id, expected_revision=expected_revision,
                                       text=text, authorize=authorize, authorize_worker=authorize_worker)
        self._operations.intersection_update(self._editor.jobs)
        self._operations.add(receipt["operation_ref"])
        return dict(receipt)

    def read(self, document_id, *, expected_revision):
        return self._execute("read", document_id, expected_revision)

    def preview_replace(self, document_id, text, *, expected_revision):
        from ui_common.editor_documents import MAX_TEXT

        self._revision(expected_revision)
        self._admit(document_id, expected_revision=expected_revision, mutation=True)
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise ValueError("code_document_text_limit")
        if len(self._previews) >= 16:
            raise ValueError("code_document_preview_limit")
        token = uuid4().hex
        self._previews[token] = (document_id, expected_revision, text)
        return {"preview_token": token, "document_id": document_id, "expected_revision": expected_revision,
                "diff": dict(self._editor.preview_replacement(document_id, text)), "mutation_applied": False}

    def discard_preview(self, preview_token):
        self._admit()
        if self._previews.pop(preview_token, None) is None:
            raise ValueError("code_document_preview_unavailable")
        return {"discarded": True}

    def apply_replace(self, preview_token):
        self._admit()
        candidate = self._previews.pop(preview_token, None)
        if candidate is None:
            raise ValueError("code_document_preview_unavailable")
        document_id, expected_revision, text = candidate
        return self._execute("replace", document_id, expected_revision, text)

    def save(self, document_id, *, expected_revision):
        return self._execute("save", document_id, expected_revision)

    def operation_status(self, operation_ref):
        self._admit()
        if operation_ref not in self._operations:
            raise ValueError("code_document_operation_unavailable")
        return self._editor.operation_status(operation_ref)

    def cancel(self, operation_ref):
        self._admit()
        if operation_ref not in self._operations:
            raise ValueError("code_document_operation_unavailable")
        self._editor.cancel(operation_ref)
        return self._editor.operation_status(operation_ref)

    def revoke(self):
        require_code_gui()
        self._revoked = True
        self._worker_stop.set()
        self._previews.clear()
        if isValid(self._editor):
            for token in self._operations:
                if token in self._editor.jobs:
                    self._editor.cancel(token)


__all__ = ["CodeWorkspaceOwner", "CodeWorkspacePort", "CodeDocumentsPort"]
