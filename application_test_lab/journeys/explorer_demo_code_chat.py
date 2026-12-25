"""Present the exact prerecorded Explorer reply in the normal Code workspace."""
from pathlib import Path

from PySide6.QtWidgets import QApplication

from ..applied_code_demo.window_cleanup import OwnedCodeWindowCleanup
from ..recorded_agent_demo.code_chat import present_code_reply
from ..demo_timing import emit_timing
from .base import PrerequisiteUnavailable


def present_recorded_code(ex, checkpoint, finish):
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Screph Code требует готовые Monaco и QtWebEngine")
    path = Path(checkpoint["candidate"]["path"]).resolve(strict=True)
    if any(Path(workspace).resolve() == path.parent for widget in QApplication.topLevelWidgets()
           if (workspace := getattr(getattr(widget, "codegen_widget", None), "_output_dir", None)) is not None):
        raise ValueError("Recorded Explorer workspace already has another editor")
    cleanup = OwnedCodeWindowCleanup()
    def close():
        ex.host = ex.selector
        ex.presentation.set_host(ex.selector)
        if not cleanup.poll():
            raise RuntimeError("Recorded Explorer Code window did not finish cleanup")
    ex.defer(close)
    window = open_codegen_workspace_file(path.parent, path, settings_manager=ex.selector.settings_manager)
    cleanup.bind(window)
    window.showMaximized()
    window.raise_()
    ex.host = window
    ex.presentation.set_host(window)
    emit_timing(ex, "scene_ready", surface="Screph Code chat")
    widget = window.codegen_widget
    editor = widget.editor_session_controller
    yield ex.wait(lambda: editor.host.bridge.is_ready and editor.host.bridge.applied_configuration
                  and editor.is_bound_to_path(path), "Monaco opened the recorded Explorer program", 45)
    snapshot = editor.host.snapshot()
    if snapshot is None or snapshot.current_text != path.read_text("utf-8"):
        raise ValueError("Monaco changed the exact recorded Explorer program")
    reply = checkpoint["reply"]
    label = present_code_reply(widget, prompt=reply["prompt"], answer=reply["answer"],
                               model=reply["origin_receipt"]["model"])
    yield ex.wait(lambda: label in widget.chat_view.toPlainText(), "Recorded model label is visible in Code", 10)
    yield from ex.presentation.point(widget.chat_view)
    yield from finish()
    yield ex.settle(ex.presentation.timing.result_hold)
    ex.final_evidence["recorded_agent_replies"] = [{"label": label, "surface": "Screph Code chat",
        "model": reply["origin_receipt"]["model"], "answer_sha256": reply["answer_sha256"],
        "program_sha256": checkpoint["candidate"]["sha256"], "fresh_generation": False}]
    ex.host = ex.selector
    ex.presentation.set_host(ex.selector)
    yield ex.wait(cleanup.poll, "Owned recorded Code workspace finished cleanup", 20)
