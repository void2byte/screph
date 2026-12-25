"""Inspect the saved ROS CV package in the real workspace-only Screph Code."""

import ast
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from application_test_lab.applied_code_demo.window_cleanup import OwnedCodeWindowCleanup


@dataclass(frozen=True)
class ExportedSource:
    workspace: Path
    path: Path
    text: str
    source_sha256: str
    manifest_sha256: str
    run_id: str
    subject_id: str
    package: str
    start_line: int
    end_line: int


def _read_member(root, relative, *, digest=None):
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Exported CV member is outside the bounded workspace")
    raw = path.read_bytes()
    if digest is not None and sha256(raw).hexdigest() != digest:
        raise ValueError("Exported CV member integrity mismatch")
    return path, raw


def verified_source(evidence, managed_root):
    """Resolve only the exact owner-selected saved run, never a preview draft."""
    root = Path(evidence["workspace"]).resolve(strict=True)
    if not root.is_dir() or not root.is_relative_to(Path(managed_root).resolve(strict=True)):
        raise ValueError("Code inspection requires the managed film export workspace")
    _, raw_receipt = _read_member(root, "ROS_PACKAGE.json", digest=evidence["package_receipt_sha256"])
    receipt = json.loads(raw_receipt)
    inventory = receipt["files"]
    if receipt != evidence["package_receipt"] or evidence["files_verified"] != len(inventory):
        raise ValueError("Export inventory differs from its owner receipt")
    ros_package = receipt["package_name"]
    if not ros_package.isidentifier():
        raise ValueError("Invalid ROS package name")
    module = f"src/{ros_package}/{ros_package}"
    package_manifest_ref = f"{module}/package_manifest.json"
    _, raw_package = _read_member(root, package_manifest_ref, digest=inventory[package_manifest_ref])
    runtime = json.loads(raw_package)
    if (runtime != evidence["package_manifest"]
            or sha256(raw_package).hexdigest() != evidence["package_manifest_sha256"]
            or runtime["project_id"] != receipt["project_id"]
            or runtime["canonical_sha256"] != receipt["canonical_sha256"]):
        raise ValueError("ROS export identity changed since native publication")
    selection = evidence["verified_cv_selection"]
    subject = selection["cv_code_subject_id"]
    if (subject not in runtime["subjects"] or subject != "run:" + selection["run_id"]
            or runtime["generation_id"] != selection["generation_id"]
            or runtime["default_subject_id"] != subject
            or subject not in receipt["selected_subject_ids"]):
        raise ValueError("ROS export no longer selects the verified saved run")
    package = selection["cv_package"]
    if not package.isidentifier():
        raise ValueError("Invalid CV package name")
    manifest_ref = f"{module}/cv_methods/{package}/manifest.json"
    if (selection["manifest_ref"] != manifest_ref
            or selection["entrypoint"] != f"cv_methods.{package}.pipeline:run"
            or runtime["subjects"][subject]["entrypoint"] != selection["entrypoint"]):
        raise ValueError("CV export has an unexpected package entrypoint")
    _, raw_manifest = _read_member(root, manifest_ref, digest=inventory[manifest_ref])
    manifest = json.loads(raw_manifest)
    source = manifest["input"]
    entity = "gui_elements:" + selection["subject_id"]
    if (manifest["draft"] is not False or manifest["package_name"] != package
            or manifest["subject_id"] != subject or source["run_id"] != selection["run_id"]
            or source["coordinate_space"] != "source_image_px" or source.get("presentation_id")
            or entity not in source["entity_refs"]
            or source["entity_identities"].get(entity) != selection["subject_uuid"]
            or manifest["entrypoint"] != {"module": "pipeline", "callable": "run"}
            or runtime["subjects"][subject]["input"] != source):
        raise ValueError("CV manifest is not the exact saved source-image run")
    files = [item for item in manifest["files"] if item["path"] == "pipeline.py"]
    source_ref = f"{module}/cv_methods/{package}/pipeline.py"
    if (selection["source_ref"] != source_ref or len(files) != 1
            or files[0]["sha256"] != inventory[source_ref]):
        raise ValueError("CV source manifest and ROS inventory disagree")
    path, raw = _read_member(root, source_ref, digest=files[0]["sha256"])
    if len(raw) != files[0]["size"]:
        raise ValueError("CV source size differs from its manifest")
    text = raw.decode("utf-8")
    functions = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "run"]
    if len(functions) != 1:
        raise ValueError("Exported CV source lacks its unique run entrypoint")
    run = functions[0]
    return ExportedSource(root, path, text, sha256(raw).hexdigest(), sha256(raw_manifest).hexdigest(),
                          selection["run_id"], subject, package, run.lineno, run.end_lineno)


def _ensure_workspace_unowned(root, windows):
    for window in windows:
        workspace = getattr(getattr(window, "codegen_widget", None), "_output_dir", None)
        if workspace is not None and Path(workspace).resolve() == root:
            raise RuntimeError("The exported workspace already has an unowned Screph Code window")


def _require_exact_document(editor, source):
    snapshot = editor.host.snapshot()
    if (snapshot is None or not editor.is_bound_to_path(source.path)
            or Path(snapshot.file_path or "").resolve() != source.path
            or snapshot.current_text != source.text or snapshot.saved_text != source.text
            or sha256(source.path.read_bytes()).hexdigest() != source.source_sha256):
        raise RuntimeError("Screph Code does not display the exact exported CV source")
    return snapshot


def inspection_anchor(source):
    """Address the actual generated operation call, excluding long metadata."""
    run = next(node for node in ast.parse(source.text).body
               if isinstance(node, ast.FunctionDef) and node.name == "run")
    calls = [node for node in ast.walk(run) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
             and node.func.value.id == "frame_operations"]
    if len(calls) != 1:
        raise ValueError("The film requires one generated frame operation to inspect")
    call = calls[0]
    if not source.start_line <= call.lineno <= source.end_line:
        raise ValueError("The operation call is outside the verified function")
    return dict(line=call.lineno, operation=call.func.attr)


def prepare_code_runtime(ex):
    """Warm the ordinary owned Code window before the first recorded scene."""
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from application_test_lab.journeys.base import PrerequisiteUnavailable

    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Screph Code requires ready QtWebEngine and Monaco")
    root = ex.output / "code-runtime-preflight"
    root.mkdir()
    source = root / "readiness.py"
    source.write_text("# Editor readiness only; no code or agent is executed.\n", encoding="utf-8")
    _ensure_workspace_unowned(root.resolve(), QApplication.topLevelWidgets())
    cleanup = OwnedCodeWindowCleanup()
    ex.ros_code_window_cleanup = cleanup
    try:
        window = open_codegen_workspace_file(root, source, settings_manager=ex.selector.settings_manager)
    except Exception:
        for candidate in QApplication.topLevelWidgets():
            workspace = getattr(getattr(candidate, "codegen_widget", None), "_output_dir", None)
            if workspace is not None and Path(workspace).resolve() == root.resolve():
                cleanup.bind(candidate)
        raise
    cleanup.bind(window)
    ex.set_host(window)
    editor = window.codegen_widget.editor_session_controller
    yield ex.wait(lambda: editor.host.bridge.is_ready and editor.host.bridge.applied_configuration
                  and editor.is_bound_to_path(source), "Редактор Code готов до начала записи", 45)
    ex.set_host(ex.selector)
    yield ex.wait(cleanup.poll, "Подготовительное окно Code завершило фоновые задачи", 45)
    ex.ros_code_window_cleanup = None
    ex.selector.showMaximized()
    ex.final_evidence["code_runtime_preflight"] = dict(ready=True, cleanup_complete=True,
        owner="open_codegen_workspace_file", model_requests=0, code_executed=False)


def show_exported_code(ex, export_evidence):
    """Leave the owned window open for narration; close_exported_code drains it."""
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.editor_host.configuration import MonacoEditorConfiguration
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from application_test_lab.journeys.base import PrerequisiteUnavailable

    source = verified_source(export_evidence, ex.output)
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Screph Code requires ready QtWebEngine and Monaco")
    if getattr(ex, "ros_code_window_cleanup", None) is not None:
        raise RuntimeError("The film has already opened its exported code workspace")
    _ensure_workspace_unowned(source.workspace, QApplication.topLevelWidgets())
    cleanup = OwnedCodeWindowCleanup()
    ex.ros_code_window_cleanup = cleanup

    def close_owned():
        ex.set_host(ex.selector)
        if not cleanup.poll():
            raise RuntimeError("Drain the owned Screph Code window before deferred film cleanup")

    ex.defer(close_owned)
    try:
        yield from ex.presentation.click(ex.selector.tools_panel.open_result_btn)
        candidates = [candidate for candidate in QApplication.topLevelWidgets()
            if getattr(getattr(candidate, "codegen_widget", None), "_output_dir", None) is not None
            and Path(candidate.codegen_widget._output_dir).resolve() == source.workspace]
        if len(candidates) != 1:
            raise RuntimeError("Open Result did not open the exact generated ROS workspace")
        opened_window = candidates[0]
        cleanup.bind(opened_window)
        window = open_codegen_workspace_file(source.workspace, source.path,
                                             settings_manager=ex.selector.settings_manager)
        if window is not opened_window:
            raise RuntimeError("Source inspection must reuse the native Open Result window")
    except Exception:
        # Preflight established that this workspace had no window. If opening
        # its document failed after window creation, its shutdown is still ours.
        for candidate in QApplication.topLevelWidgets():
            root = getattr(getattr(candidate, "codegen_widget", None), "_output_dir", None)
            if root is not None and Path(root).resolve() == source.workspace:
                cleanup.bind(candidate)
        raise
    cleanup.bind(window)
    window.showMaximized()
    window.raise_()
    window.activateWindow()
    ex.set_host(window)
    editor = window.codegen_widget.editor_session_controller
    yield ex.wait(lambda: window.isMaximized() and editor.host.bridge.is_ready
                  and editor.host.bridge.applied_configuration and editor.is_bound_to_path(source.path),
                  "Screph Code открыл исходник сохранённой обработки", 45)
    dock = window.runtime_console_dock
    if dock.isVisible():
        yield from ex.presentation.click(dock.close_button)
    yield ex.wait(lambda: not dock.isVisible() and editor.editor.widget().height() >= window.height() * .62,
                  "Редактор получил место для функции и параметров", 10)
    snapshot = _require_exact_document(editor, source)
    anchor = inspection_anchor(source)
    # This is a display setting for the owned window, never a source rewrite or
    # a persisted user preference. Wrapping keeps the real parameter row legible.
    applied = editor.host.bridge.applied_configuration
    configuration = MonacoEditorConfiguration(
        theme=applied["theme"], font_size=16, tab_size=applied["tabSize"],
        insert_spaces=applied["insertSpaces"], word_wrap="on", minimap_enabled=False,
        render_whitespace=applied["renderWhitespace"],
        bracket_pair_colorization=applied["bracketPairColorization"], read_only=True)
    editor.host.configure_editor(configuration)
    yield ex.wait(lambda: editor.host.bridge.applied_configuration == configuration.to_payload(),
                  "Редактор показал исходник в читаемом режиме просмотра", 15)
    # A configuration ACK precedes browser layout/word wrapping. Finish the
    # native pointer and layout gestures before the single source reveal.
    yield from ex.presentation.point(editor.editor.widget())
    yield ex.settle(.4)
    acknowledgements = []

    def revealed(event):
        if event.kind == "rangeRevealed":
            acknowledgements.append(dict(event.payload))

    editor.host.qt_bridge.event_received.connect(revealed)
    try:
        request_id = editor.host.reveal_range(snapshot.document_id, anchor["line"], 1,
            anchor["line"], 1, expected_version=snapshot.version)
        yield ex.wait(lambda: any(item.get("requestId") == request_id for item in acknowledgements),
                      "Monaco показал функцию обработки и её параметры", 15)
        acknowledgement = next(item for item in acknowledgements if item.get("requestId") == request_id)
        if (acknowledgement.get("success") is not True
                or acknowledgement.get("documentId") != snapshot.document_id
                or acknowledgement.get("version") != snapshot.version
                or acknowledgement.get("startLine") != anchor["line"]
                or acknowledgement.get("endLine") != anchor["line"]):
            raise RuntimeError("Monaco did not acknowledge the exact saved function range")
        inspection_timing = ex.presentation.timing.with_overrides(
            reason="Read the exact generated function after concurrent export narration", result_hold=2.5)
        yield ex.settle(inspection_timing.result_hold)
        _require_exact_document(editor, source)
        if verified_source(export_evidence, ex.output) != source:
            raise RuntimeError("Export identity changed while showing its source")
        return dict(workspace=str(source.workspace), source_path=str(source.path),
            source_sha256=source.source_sha256, manifest_sha256=source.manifest_sha256,
            run_id=source.run_id, cv_code_subject_id=source.subject_id,
            editor="Screph Code / Monaco", range_revealed=acknowledgement,
            operation_anchor=anchor, function_range=[source.start_line, source.end_line],
            output_dock_hidden=not dock.isVisible(),
            screenshot=ex.screenshot("ros-film-exported-cv-code"),
            opening_action="Selector.OpenResult", handoff_requested=False,
            model_requests=0, code_executed=False, displayed_source_verified=True)
    finally:
        if isValid(editor.host.qt_bridge):
            editor.host.qt_bridge.event_received.disconnect(revealed)


def close_exported_code(ex):
    """Cooperatively await the production editor/LSP/readiness shutdown owner."""
    cleanup = getattr(ex, "ros_code_window_cleanup", None)
    ex.set_host(ex.selector)
    if cleanup is not None:
        yield ex.wait(cleanup.poll, "Окно просмотра кода завершило фоновые задачи", 45)
    ex.selector.raise_()
    ex.selector.activateWindow()
