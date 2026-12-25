"""External document admission uses actual Canvas pixels and persistence."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json

import pytest
from PySide6.QtGui import QImage

from screen_selector.selector.application.document_access import DocumentAccess, read_document_file
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from tests.test_canvas_object_display_mode import canvas  # noqa: F401


@pytest.fixture
def document(canvas):
    window = canvas.owner
    canvas.controller.canvas_layer_controller = CanvasLayerController(
        canvas_view=canvas.controller.view, canvas_controller=canvas.controller,
        parent=canvas.window)
    window.project_undo_service = ProjectUndoService(project_generation=0, parent=canvas.controller)
    window.unsaved_changes = False
    window.mark_dirty = window.project_undo_service.mark_external_dirty
    return DocumentAccess(window)


def open_file(document, path, kind, revision, digest):
    """The steps of the external agent's route: refusal, reading in a worker, opening."""
    refusal = document.open_refusal(str(path), kind, revision, digest)
    if refusal is not None:
        return refusal
    with ThreadPoolExecutor(max_workers=1) as pool:
        file = pool.submit(read_document_file, str(path), kind, digest).result(timeout=60)
    return document.open(file, revision)


def screenshot(tmp_path):
    path = tmp_path / "game.png"
    image = QImage(81, 55, QImage.Format.Format_RGBA8888)
    image.fill(0xFF123456)
    assert image.save(str(path))
    return path, hashlib.sha256(path.read_bytes()).hexdigest(), image


def test_saved_image_publishes_exact_pixels_without_screen_authority(document, tmp_path):
    path, digest, image = screenshot(tmp_path)
    before = document.inspect()
    result = open_file(document, path, "image", before["revision"], digest)
    assert result["status"] == "applied" and result["committed"]
    assert document.canvas.image_source.image == image
    assert result["document"]["source"]["width"] == 81
    assert result["document"]["dirty"]
    context = document.canvas.image_context
    assert context.metadata["source_mode"] == "image_file"
    assert context.metadata["import_file_sha256"] == digest
    assert not context.logical_window_rect and context.capture_origin == {"x": 0, "y": 0}
    assert context.metadata["capture_provenance"]["live"] is False


@pytest.mark.parametrize("during_reading", [False, True])
@pytest.mark.parametrize("blocker", ["stale", "dirty"])
def test_replacement_requires_a_fresh_clean_document(document, tmp_path, blocker, during_reading):
    path, digest, _ = screenshot(tmp_path)
    revision = "0" * 64 if blocker == "stale" else document.inspect()["revision"]
    file = read_document_file(str(path), "image", digest)
    if blocker == "dirty":
        document.window.mark_dirty()
    source = document.canvas.image_source
    result = (document.open(file, revision) if during_reading else
              document.open_refusal(str(path), "image", revision, digest))
    assert result["status"] == "blocked" and not result["committed"]
    assert document.canvas.image_source is source


def test_reading_refuses_a_file_with_other_bytes(tmp_path):
    path, _digest, _ = screenshot(tmp_path)
    with pytest.raises(ValueError, match="document.content_changed"):
        read_document_file(str(path), "image", "0" * 64)


def test_image_can_be_saved_and_reopened_as_editable_project(document, tmp_path):
    path, digest, image = screenshot(tmp_path)
    assert open_file(document, path, "image", document.inspect()["revision"], digest)["committed"]
    project = tmp_path / "project" / "project.json"
    project.parent.mkdir()
    assert document.canvas.save_project(str(project))
    document.window.project_undo_service.mark_saved()
    digest = hashlib.sha256(project.read_bytes()).hexdigest()
    result = open_file(document, project, "project", document.inspect()["revision"], digest)
    assert result["status"] == "applied", result
    assert document.canvas.image_source.image == image
    assert result["document"]["project_path"] == str(project)


def test_active_capture_blocks_source_replacement(document, tmp_path):
    path, digest, _ = screenshot(tmp_path)
    document.window.recording_state = lambda: "recording"
    previous = document.canvas.image_source
    result = open_file(document, path, "image", document.inspect()["revision"], digest)
    assert result["status"] == "blocked"
    assert result["error_code"] == "project_load_recording_busy"
    assert document.canvas.image_source is previous


def test_project_changed_between_broker_read_and_owner_read_is_rejected(document, tmp_path, monkeypatch):
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    path, digest, _ = screenshot(tmp_path)
    assert open_file(document, path, "image", document.inspect()["revision"], digest)["committed"]
    project = tmp_path / "project.json"
    assert document.canvas.save_project(str(project))
    document.window.project_undo_service.mark_saved()
    digest = hashlib.sha256(project.read_bytes()).hexdigest()
    before = document.inspect()
    original = ProjectPackageReader.read

    def changed(owner, filepath, **kwargs):
        data = json.loads(project.read_text(encoding="utf-8"))
        data["project_info"]["name"] = "Changed after admission"
        project.write_text(json.dumps(data), encoding="utf-8")
        return original(owner, filepath, **kwargs)

    monkeypatch.setattr(ProjectPackageReader, "read", changed)
    result = open_file(document, project, "project", before["revision"], digest)
    assert result["status"] == "failed" and not result["committed"]
    assert document.inspect()["revision"] == before["revision"]
