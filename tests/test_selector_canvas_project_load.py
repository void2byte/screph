"""Canvas project-open outcome is independent of markup presence."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy

from screen_selector.cv.sequences.experiment_manifest import SequenceExperimentLibrary
from screen_selector.selector.application.canvas.workspace.layer_controller import (
    CanvasLayerController,
)
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    SEQUENCE_EXPERIMENT_PROJECT_FIELD,
    load_sequence_experiment_project_artifact,
)
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from tests.test_canvas_object_display_mode import canvas as canvas_fixture, _source
from tests.test_cv_sequence_experiment_persistence import _ready_manifest


@pytest.fixture
def saved_project(qtbot, monkeypatch, tmp_path):
    def make_canvas(name):
        state = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / name)
        controller = state.controller
        controller.canvas_layer_controller = CanvasLayerController(
            canvas_view=controller.view,
            canvas_controller=controller,
            parent=state.window,
        )
        return state

    writer = make_canvas("writer")
    controller = writer.controller
    controller.set_image_source(_source())
    expected_image = controller.view.base_pixmap.toImage().convertToFormat(
        QImage.Format.Format_RGBA8888
    )
    path = tmp_path / "projects" / "experiment" / "experiment.json"
    path.parent.mkdir(parents=True)
    library = SequenceExperimentLibrary(
        project_id=controller.data_manager.current_project_id
    ).with_manifest(_ready_manifest(project_ref=str(path)))
    controller.data_manager.set_current_sequence_experiment_library_state(
        payload=library.to_dict()
    )
    assert controller.save_project(str(path))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert all(
        not payload[key]
        for key in ("gui_elements", "edges", "image_features", "feature_matches")
    )
    verified = load_sequence_experiment_project_artifact(
        project_payload=payload,
        project_dir=str(path.parent),
        artifact_root_rel=payload["artifact_root"],
    )
    assert not verified.error and verified.library == library
    source_path = path.parent / payload["context"]["base_screenshot_path"]
    source_digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    assert source_digest == payload["capture_context"]["source_image_hash"]
    writer.window.close()
    reader_state = make_canvas("reader")
    reader = reader_state.controller
    assert reader.data_manager.current_project_id != library.project_id
    return SimpleNamespace(
        path=path,
        payload=payload,
        library=library,
        image=expected_image,
        source_digest=source_digest,
        reader=reader,
        reader_window=reader_state.window,
    )


def _assert_loaded_project(state, signals):
    controller = state.reader
    assert signals.count() == 1
    assert controller.current_project_file_path == str(state.path)
    assert controller.current_project_name == state.path.stem
    assert controller.data_manager.current_project_id == state.library.project_id
    assert not controller.elements_map and not controller.features_map
    assert not controller.edges_map
    loaded = controller.data_manager.get_current_sequence_experiment_library_state()
    assert not loaded["error"]
    assert SequenceExperimentLibrary.from_mapping(loaded["payload"]) == state.library
    assert controller.view.base_pixmap.toImage().convertToFormat(
        QImage.Format.Format_RGBA8888
    ) == state.image
    assert controller.data_manager.get_current_load_report()["errors"] == []


def test_projects_button_opens_zero_markup_project_via_canvas(saved_project, qtbot, tmp_path):
    state = saved_project
    signals = QSignalSpy(state.reader.project_data_loaded)
    dialog = ProjectManagerDialog(
        default_project_dir=str(tmp_path / "projects"),
        history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"),
    )
    qtbot.addWidget(dialog)
    dialog.set_operation_handlers(
        open_project=state.reader.load_project,
        save_project=state.reader.save_project,
    )
    dialog.show()
    assert dialog.projects_tree.model().rowCount() == 1
    assert dialog.open_btn.isEnabled()

    qtbot.mouseClick(dialog.open_btn, Qt.MouseButton.LeftButton)

    assert dialog.result() == dialog.DialogCode.Accepted
    _assert_loaded_project(state, signals)
    (tmp_path / "canvas-open-evidence.json").write_text(
        json.dumps(
            {
                "path": state.reader.current_project_file_path,
                "name": state.reader.current_project_name,
                "project_id": state.reader.data_manager.current_project_id,
                "library_digest": state.library.content_digest,
                "source_png_sha256": state.source_digest,
                "source_pixels_equal": True,
                "project_data_loaded_count": signals.count(),
                "load_report": state.reader.data_manager.get_current_load_report(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def test_load_annotations_returns_commit_and_payload_presence(saved_project):
    state = saved_project

    result = state.reader.data_manager.load_annotations(str(state.path))
    assert result.committed and not result.elements_loaded and not result.edges_loaded
    assert result.receipt is not None
    assert state.reader.data_manager.get_current_load_report()["status"] == "ok"
    loaded = state.reader.data_manager.get_current_sequence_experiment_library_state()
    assert SequenceExperimentLibrary.from_mapping(loaded["payload"]) == state.library


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        ("missing", "project_package_read_failed"),
        ("corrupt", "project_package_read_failed"),
        ("schema", "project_package_read_failed"),
        ("apply", "project_load_failed"),
    ],
)
def test_failed_open_after_success_does_not_publish_success(
    saved_project, monkeypatch, failure, expected_error
):
    state = saved_project
    controller = state.reader
    signals = QSignalSpy(controller.project_data_loaded)
    assert controller.load_project(str(state.path))
    _assert_loaded_project(state, signals)
    successful_report = controller.data_manager.get_current_load_report()
    failed_path = state.path.with_name("failed.json")
    if failure == "corrupt":
        failed_path.write_text('{"broken":', encoding="utf-8")
    elif failure != "missing":
        payload = dict(state.payload)
        if failure == "schema":
            payload["schema_version"] = "999.0.0"
        failed_path.write_text(json.dumps(payload), encoding="utf-8")

    if failure == "apply":
        def fail(*_args):
            raise ValueError("injected owner failure")
        monkeypatch.setattr(controller, "apply_prepared_project_load", fail)

    assert controller.load_project(str(failed_path)) is False
    assert signals.count() == 1
    assert controller.current_project_file_path == str(state.path)
    assert controller.current_project_name == state.path.stem
    report = controller.data_manager.get_current_load_report()
    assert report != successful_report
    assert report["errors"][0]["message"] == expected_error


def test_valid_load_with_library_warning_preserves_diagnostics(saved_project):
    state = saved_project
    state.payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD]["content_hash"] = "0" * 64
    state.path.write_text(json.dumps(state.payload), encoding="utf-8")
    signals = QSignalSpy(state.reader.project_data_loaded)

    assert state.reader.load_project(str(state.path)) is True

    assert signals.count() == 1
    assert state.reader.current_project_file_path == str(state.path)
    assert state.reader.current_project_name == state.path.stem
    assert state.reader.data_manager.current_project_id == state.library.project_id
    report = state.reader.data_manager.get_current_load_report()
    assert report["status"] == "partial" and report["errors"] == []
    assert any(
        item["message"] == "sequence_experiment_library_unavailable"
        for item in report["warnings"]
    )
    loaded = state.reader.data_manager.get_current_sequence_experiment_library_state()
    assert loaded["error"] and not loaded["payload"]
    assert state.reader.view.base_pixmap.toImage().convertToFormat(
        QImage.Format.Format_RGBA8888
    ) == state.image
