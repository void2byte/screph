from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.ros_film.code_inspection import (
    _ensure_workspace_unowned, _require_exact_document, verified_source, inspection_anchor,
)


@pytest.fixture
def export(tmp_path):
    root = tmp_path / "ros-export"
    module = "src/screph_cv_node/screph_cv_node"
    package = root / module / "cv_methods" / "cv_test"
    package.mkdir(parents=True)
    code = "# Exact generated source\ndef run(image):\n    return image\n"
    (package / "pipeline.py").write_bytes(code.encode())
    selection = dict(cv_code_subject_id="run:run-A", run_id="run-A", subject_id="A",
        subject_uuid="uuid-A", generation_id="generation-A", cv_package="cv_test",
        manifest_ref=f"{module}/cv_methods/cv_test/manifest.json",
        source_ref=f"{module}/cv_methods/cv_test/pipeline.py", entrypoint="cv_methods.cv_test.pipeline:run")
    manifest = dict(draft=False, package_name="cv_test", subject_id="run:run-A",
        entrypoint=dict(module="pipeline", callable="run"), input=dict(run_id="run-A",
        coordinate_space="source_image_px", presentation_id="", entity_refs=["gui_elements:A"],
        entity_identities={"gui_elements:A": "uuid-A"}),
        files=[dict(path="pipeline.py", sha256=sha256(code.encode()).hexdigest(), size=len(code.encode()))])
    runtime = dict(project_id="project-A", canonical_sha256="project-sha", generation_id="generation-A",
        default_subject_id="run:run-A", subjects={"run:run-A": dict(
            entrypoint=selection["entrypoint"], input=deepcopy(manifest["input"]))})
    receipt = dict(package_name="screph_cv_node", project_id="project-A", canonical_sha256="project-sha",
                   selected_subject_ids=["run:run-A"])
    evidence = dict(workspace=str(root), package_receipt=receipt, package_manifest=runtime,
                    verified_cv_selection=selection)

    def publish():
        for relative, value in ((f"{module}/package_manifest.json", runtime),
                                (selection["manifest_ref"], manifest)):
            (root / relative).write_text(json.dumps(value), encoding="utf-8")
        inventory = {path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
                     for path in root.rglob("*") if path.is_file() and path.name != "ROS_PACKAGE.json"}
        receipt["files"] = inventory
        (root / "ROS_PACKAGE.json").write_text(json.dumps(receipt), encoding="utf-8")
        evidence["package_receipt_sha256"] = sha256((root / "ROS_PACKAGE.json").read_bytes()).hexdigest()
        evidence["package_manifest_sha256"] = inventory[f"{module}/package_manifest.json"]
        evidence["files_verified"] = len(inventory)

    publish()
    return SimpleNamespace(root=tmp_path, evidence=evidence, manifest=manifest, receipt=runtime,
                           publish=publish, code=code, source=package / "pipeline.py")


def test_exact_saved_source_resolves_without_importing_or_executing_it(export):
    source = verified_source(export.evidence, export.root)
    assert source.path == export.source
    assert source.text == export.code
    assert source.source_sha256 == sha256(export.source.read_bytes()).hexdigest()
    assert source.manifest_sha256 == sha256((export.source.parent / "manifest.json").read_bytes()).hexdigest()
    assert (source.run_id, source.start_line, source.end_line) == ("run-A", 2, 3)


@pytest.mark.parametrize("changed", ["draft", "run", "entity", "prepared_raster", "entrypoint", "default"])
def test_refuses_other_identity_even_when_export_files_are_internally_hashed(export, changed):
    if changed == "draft":
        export.manifest["draft"] = True
    elif changed == "run":
        export.manifest["input"]["run_id"] = "run-B"
    elif changed == "entity":
        export.manifest["input"]["entity_identities"]["gui_elements:A"] = "uuid-B"
    elif changed == "prepared_raster":
        export.manifest["input"]["presentation_id"] = "derived-preview"
    elif changed == "entrypoint":
        export.receipt["subjects"]["run:run-A"]["entrypoint"] = "other.pipeline:run"
    elif changed == "default":
        export.receipt["default_subject_id"] = "run:run-B"
    export.publish()
    with pytest.raises(ValueError):
        verified_source(export.evidence, export.root)


def test_refuses_modified_code_and_foreign_workspace(export):
    export.source.write_text("raise AssertionError('never execute this')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        verified_source(export.evidence, export.root)
    with pytest.raises(ValueError, match="managed film"):
        verified_source(export.evidence, export.source.parent)


def test_rejects_substituted_monaco_buffer_or_path(export):
    source = verified_source(export.evidence, export.root)
    snapshot = SimpleNamespace(file_path=str(source.path), current_text=source.text, saved_text=source.text)
    editor = SimpleNamespace(host=SimpleNamespace(snapshot=lambda: snapshot), is_bound_to_path=lambda path: True)
    assert _require_exact_document(editor, source) is snapshot
    snapshot.current_text += "# unsaved edit"
    with pytest.raises(RuntimeError, match="exact exported"):
        _require_exact_document(editor, source)
    snapshot.current_text = source.text
    snapshot.file_path = str(source.path.parent / "another.py")
    with pytest.raises(RuntimeError, match="exact exported"):
        _require_exact_document(editor, source)


def test_does_not_reuse_existing_user_window_for_same_workspace(export):
    root = Path(export.evidence["workspace"]).resolve()
    other = SimpleNamespace(codegen_widget=SimpleNamespace(_output_dir=export.root / "user-project"))
    _ensure_workspace_unowned(root, [other])
    with pytest.raises(RuntimeError, match="unowned"):
        _ensure_workspace_unowned(root, [other, SimpleNamespace(
            codegen_widget=SimpleNamespace(_output_dir=root))])


def test_real_monaco_operation_anchor_is_visible_after_wrapped_metadata():
    import os
    import subprocess
    import sys
    completed = subprocess.run([sys.executable, "-c",
        "from tests.test_ros_film_code_inspection import _monaco_probe; _monaco_probe()"],
        cwd=Path(__file__).resolve().parents[1], env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
        "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"}, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=55)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "visible_function_and_parameters" in completed.stdout


def _monaco_probe(source_path=None):
    import ast
    import time
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
    from ide_interaction.codegen.editor_host.configuration import MonacoEditorConfiguration
    app = QApplication([])
    monaco_host.build_python_lsp_provider = lambda: None
    editor = MonacoEditorWidget()
    # Conservative logical-pixel budget of the film's 125%-scaled Code pane
    # after closing Output; do not qualify only an oversized isolated editor.
    editor.view.resize(830, 620)
    editor.view.show()
    store = DocumentStore()
    host = monaco_host.MonacoEditorHost(editor=editor, document_store=store)
    events, errors = [], []
    host.qt_bridge.event_received.connect(events.append)
    host.qt_bridge.event_error.connect(errors.append)
    def wait(predicate):
        deadline = time.monotonic() + 12
        while not predicate():
            app.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(str(errors))
            time.sleep(.01)
    def settle():
        deadline = time.monotonic() + .5
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
    text = ("# Exact exported source\nfrom .algorithms import frame_operations\n\n\nSOURCE = "
            + repr({"source_ref": "private-frame-" * 250, "roi": [166, 150, 1380, 658]})
            + "\nOUTPUTS = {}\n\ndef run(image):\n    image = validate_input(image, SOURCE)\n"
            "    image = crop_input(image, SOURCE['roi'])\n    _base = {'image': image}\n"
            "    _values = {}\n    _frame = dict(_base)\n    # method: contours_detect\n"
            "    _result = frame_operations.detect_contours(image, {'contour_area_min': 40000.0, "
            "'contour_area_max': 90000.0, 'threshold1': 20, 'threshold2': 60, 'blur': 5}, ui=True)\n"
            "    _values['result:contours'] = _result.get('contours')\n    return output_bundle(_values, OUTPUTS, SOURCE)\n")
    if source_path is not None:
        text = Path(source_path).read_text(encoding="utf-8")
    run = next(node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "run")
    source = SimpleNamespace(text=text, start_line=run.lineno, end_line=run.end_lineno)
    anchor = inspection_anchor(source)
    assert anchor["operation"] == "detect_contours"
    if source_path is None:
        assert anchor["line"] == 15
    try:
        host.initialize()
        wait(lambda: host.bridge.is_ready)
        snapshot = host.set_text(text, file_path="pipeline.py", clean=True)
        config = MonacoEditorConfiguration(font_size=16, word_wrap="on", minimap_enabled=False, read_only=True)
        host.configure_editor(config)
        wait(lambda: host.bridge.applied_configuration == config.to_payload())
        settle()
        request = host.reveal_range(snapshot.document_id, anchor["line"], 1, anchor["line"], 1,
                                    expected_version=snapshot.version)
        wait(lambda: any(event.kind == "rangeRevealed" and event.payload.get("requestId") == request
                        and event.payload.get("success") for event in events))
        settle()
        # Only rendered viewport DOM text is observed, never hidden editor/model state.
        visible = []
        editor.view.page().runJavaScript("Array.from(document.querySelectorAll('.view-line')).filter(e => {"
            "const r=e.getBoundingClientRect(); return r.top>=0 && r.bottom<=innerHeight;"
            "}).map(e=>e.textContent).join('\\n')", 0, visible.append)
        wait(lambda: bool(visible))
        shown = visible[0].replace('\u00a0', ' ')
        assert 'def run(image)' in shown and 'detect_contours' in shown and '40000.0' in shown, shown
        assert store.document_snapshot(snapshot.document_id).current_text == text
        destination = Path('.tmp/ros-code-inspection-review')
        destination.mkdir(parents=True, exist_ok=True)
        assert editor.view.grab().save(str(destination / 'function-and-parameters.png'))
        print('visible_function_and_parameters')
    finally:
        host.close_language_services()
        editor.close()
        editor.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
