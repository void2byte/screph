"""Public workspace opening and short publication guards for Screph Code."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from pathlib import Path


@contextmanager
def guard_codegen_workspace_writes(paths):
    """Hold current-process editor guards through a short, exact file publication."""
    from .editor_documents.write_guards import EditorFileOperationError, editor_write_guard
    with ExitStack() as stack:
        for path in sorted({str(Path(path).resolve()) for path in paths}):
            if stack.enter_context(editor_write_guard(path)):
                raise EditorFileOperationError("dirty_buffer", f"Save or close the modified document before replacing it: {path}")
        yield


_open_workspaces = {}


def _forget_codegen_workspace(key, window_ref):
    if _open_workspaces.get(key) is window_ref():
        _open_workspaces.pop(key, None)


def _open_codegen_workspace(workspace_root, project_json=None, settings_manager=None):
    """Open the declared authoring workspace without starting code or an agent."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from utils.qt_threading import require_qt_gui_thread
    from .gui.codegen_window import CodegenWindow

    if not require_qt_gui_thread("open_codegen_workspace_file"):
        raise RuntimeError("Opening Screph Code requires the QApplication GUI thread.")
    if QApplication.instance() is None:
        raise RuntimeError("Opening Screph Code requires the existing QApplication.")
    root = Path(workspace_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("The code workspace must be an existing directory.")
    key = str(root)
    window = _open_workspaces.get(key)
    if window is not None and window.codegen_widget.code_workspace_owner.binding()[0] != key:
        # The user may have changed this window's output/project since it was
        # cached. Its current draft and dirty documents belong to that new root.
        _open_workspaces.pop(key)
        window = None
    if window is None:
        window = CodegenWindow(project_json=Path(project_json) if project_json else None,
                               output_dir=root, settings_manager=settings_manager, workspace_only=True)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _open_workspaces[key] = window
        from weakref import ref
        window.destroyed.connect(lambda *_args, workspace_key=key, owner_ref=ref(window):
                                 _forget_codegen_workspace(workspace_key, owner_ref))
    elif project_json and Path(project_json).resolve() != Path(window.codegen_widget._project_json or "").resolve():
        window.codegen_widget.set_project(Path(project_json), root)
    return window


def _present(window):
    window.show()
    window.raise_()
    window.activateWindow()


def open_codegen_workspace_file(workspace_root, file_path, project_json=None, settings_manager=None, parent=None):
    """Open an existing file in the current QApplication; never run an agent/code."""
    root = Path(workspace_root).resolve(strict=True)
    path = Path(file_path).resolve(strict=True)
    if not path.is_file() or not path.is_relative_to(root):
        raise ValueError("The code file must belong to its declared workspace.")
    window = _open_codegen_workspace(root, project_json, settings_manager)
    window.codegen_widget._open_code_path(path)
    _present(window)
    return window


def open_codegen_workspace_task(workspace_root, message, settings_manager=None, backend="codex"):
    """Stage a Code chat draft in an existing workspace; never dispatch a turn."""
    from PySide6.QtCore import QSignalBlocker

    if backend not in {"codex", "openhands", "auto"}:
        raise ValueError("Unknown Code chat backend.")
    draft = str(message or "").strip()
    if not draft:
        raise ValueError("A Code chat draft is required.")
    window = _open_codegen_workspace(workspace_root, settings_manager=settings_manager)
    widget = window.codegen_widget
    existing = widget.chat_input.toPlainText().strip()
    combo = widget.codegen_chat_backend_combo
    with QSignalBlocker(combo):
        combo.setCurrentIndex(combo.findData(backend))
    widget._refresh_codegen_chat_model_picker(reload_models=False)
    widget._refresh_codegen_conversation_identity()
    widget.agent_chat_controller.set_input_message(
        existing + "\n\n" + draft if existing else draft
    )
    _present(window)
    return window


def open_codegen_plugin_task(workspace_root, message, settings_manager=None):
    """Stage a user-requested Code draft without changing backend or sending it."""
    from .plugin_ports import MAX_TASK_CHARS, require_code_gui
    require_code_gui()
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_TASK_CHARS:
        raise ValueError("code_workspace_task_invalid")
    window = _open_codegen_workspace(workspace_root, settings_manager=settings_manager)
    receipt = window.codegen_widget.code_workspace_owner.port().stage_task(message)
    _present(window)
    return {**receipt, "workspace_root": str(Path(workspace_root).resolve())}


def open_codegen_context_task(*, prepared, settings_manager=None):
    """Stage worker-verified UI context in a fresh Code workspace, without I/O reads."""
    from uuid import uuid4
    from feedback.agent_context import PreparedTaskContext
    from feedback.paths import get_feedback_dir
    from .plugin_ports import require_code_gui
    require_code_gui()
    if not isinstance(prepared, PreparedTaskContext):
        raise TypeError("code_prepared_context_required")
    payload, receipt = prepared.payload, prepared.receipt
    # This explicit user action owns a new writable workspace. Reviewed source
    # assets remain external, are attached read-only, and are rehashed by worker
    # staging before any model dispatch. Never reuse the last/global workspace.
    workspace = get_feedback_dir() / "agent_tasks" / ("code-" + uuid4().hex)
    workspace.mkdir(parents=True, exist_ok=False)
    window = _open_codegen_workspace(workspace, settings_manager=settings_manager)
    widget = window.codegen_widget
    context_path = Path(receipt["path"]) / "context.json"
    paths = [context_path, *(Path(path) for path in prepared.image_paths)]
    digests = {str(context_path): receipt["document_sha256"]}
    digests.update({str(Path(path)): media["sha256"]
                    for path, media in zip(prepared.image_paths, payload["media"], strict=True)})
    # A fresh workspace has no unrelated draft. All approved assets are normal
    # Code attachments; no synthetic Canvas/source identity is introduced.
    widget.chat_attachment_controller.add_reviewed_paths(paths, expected_sha256=digests)
    result = widget.code_workspace_owner.port().stage_task(payload["text"])
    _present(window)
    return {**result, "workspace_root": str(workspace.resolve()),
            "context_sha256": receipt["document_sha256"], "media_count": len(prepared.image_paths)}


def open_codegen_object(workspace_root, object_ref, *, project_json, navigation_adapter,
                        settings_manager=None, parent=None):
    """Open the shared locations list for a typed Selector object."""
    catalog = navigation_adapter.catalog()
    if object_ref.project_id != catalog.project_id or object_ref.key not in {node.key for node in catalog.nodes}:
        raise ValueError("The navigation object does not belong to this Selector project.")
    from .navigation.session_transport import request_open_object
    selector_window = getattr(navigation_adapter, "main_window", None)
    if selector_window is not None:
        request_id = request_open_object(selector_window, object_ref)
        if request_id is not None:
            return request_id
    window = _open_codegen_workspace(workspace_root, project_json, settings_manager)
    controller = window.codegen_widget.code_navigation_controller
    controller.set_adapter(navigation_adapter)
    controller.show_from_selector(object_ref)
    _present(window)
    return window
