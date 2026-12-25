from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from screen_selector.cv.sequences.experiment_manifest import (
    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
    SequenceExperimentLibrary,
)
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.result_project_adapter import (
    paths_for_result_project,
    prepare_source_project,
    rebuild_result_project,
)
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    SEQUENCE_EXPERIMENT_PROJECT_FIELD,
)
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from screen_selector.selector.project_io.models import PROJECT_STATUS_READY
from screen_selector.selector.project_io.scanner import ProjectScanner
from screen_selector.selector.project_io.table_model import ENTRY_ROLE
from tests.test_cv_sequence_experiment_persistence import _ready_manifest
from tests.test_selector_cv_metadata_persistence import _DummyCanvasController
from tests.test_selector_project_io import _project_payload


pytestmark = pytest.mark.usefixtures("qapp")


def _save_project(path: Path, *, with_experiment: bool = True):
    path.parent.mkdir(parents=True, exist_ok=True)
    manager = DataManager(_DummyCanvasController())
    library = SequenceExperimentLibrary(project_id=manager.current_project_id)
    if with_experiment:
        library = library.with_manifest(_ready_manifest(project_ref=str(path)))
    manager.set_current_sequence_experiment_library_state(payload=library.to_dict())
    assert manager.save_annotations(str(path), project_name="Sequence experiments")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert all(
        not payload[key]
        for key in ("gui_elements", "edges", "image_features", "feature_matches")
    )
    return library, payload


def test_saved_experiment_only_project_opens_from_projects(tmp_path, qtbot):
    root = tmp_path / "projects"
    project_path = root / "experiments" / "experiments.json"
    library, _payload = _save_project(project_path)
    loaded_manager = DataManager(_DummyCanvasController())
    opened_paths = []

    def open_project(path):
        opened_paths.append(path)
        loaded_manager.load_annotations(path)
        return True

    dialog = ProjectManagerDialog(
        default_project_dir=str(root),
        history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"),
    )
    qtbot.addWidget(dialog)
    dialog.set_operation_handlers(
        open_project=open_project,
        save_project=lambda _path: False,
    )
    dialog.show()

    model = dialog.projects_tree.model()
    assert model.rowCount() == 1
    entry = model.index(0, 0).data(ENTRY_ROLE)
    assert entry.path == str(project_path)
    assert entry.status == PROJECT_STATUS_READY
    assert entry.domain_item_count == 0
    assert entry.sequence_experiments_count == 1
    assert not entry.is_problem
    assert dialog.open_btn.isEnabled()
    assert "Эксперименты последовательностей: 1" in dialog._details_text(entry)
    assert "sequence_experiments=1" in ProjectScanner(root).build_project_map(
        entry, (entry,)
    ).detail

    qtbot.mouseClick(dialog.open_btn, Qt.MouseButton.LeftButton)

    assert opened_paths == [str(project_path)]
    assert dialog.result() == dialog.DialogCode.Accepted
    state = loaded_manager.get_current_sequence_experiment_library_state()
    assert state["error"] == ""
    assert SequenceExperimentLibrary.from_mapping(state["payload"]) == library
    (tmp_path / "project-open-evidence.json").write_text(
        json.dumps(
            {
                "saved_project": str(project_path),
                "opened_paths": opened_paths,
                "markup_count": entry.domain_item_count,
                "verified_experiment_count": entry.sequence_experiments_count,
                "loaded_library_digest": library.content_digest,
                "dialog_accepted": True,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "invalid_case",
    [
        "missing",
        "tampered",
        "count_only",
        "count_mismatch",
        "revision_mismatch",
        "identity_mismatch",
        "digest_mismatch",
        "schema_mismatch",
        "empty",
    ],
)
def test_unverified_or_empty_library_does_not_admit_project(tmp_path, invalid_case):
    project_path = tmp_path / "project.json"
    _library, payload = _save_project(
        project_path, with_experiment=invalid_case != "empty"
    )
    artifact_path = (
        tmp_path / payload["artifact_root"] / SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
    )
    reference = payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD]
    if invalid_case == "missing":
        artifact_path.unlink()
    elif invalid_case == "tampered":
        artifact_path.write_bytes(artifact_path.read_bytes() + b"\n")
    elif invalid_case == "count_only":
        payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD] = {"experiment_count": 1}
    elif invalid_case == "count_mismatch":
        reference["experiment_count"] = 2
    elif invalid_case == "revision_mismatch":
        reference["revision"] += 1
    elif invalid_case == "identity_mismatch":
        payload["project_info"]["project_id"] = "00000000-0000-0000-0000-000000000051"
    elif invalid_case == "digest_mismatch":
        reference["content_digest"] = "0" * 64
    elif invalid_case == "schema_mismatch":
        reference["schema_version"] = "999.0.0"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    entry = ProjectScanner(tmp_path).entry_from_path(project_path)

    assert entry.domain_item_count == 0
    assert entry.sequence_experiments_count == 0
    assert not entry.can_open
    assert entry.open_path == ""
    assert entry.is_problem
    assert entry.diagnostics
    if invalid_case == "empty":
        assert entry.issue == "empty_project_domain"


def test_broken_library_preserves_markup_project_admission(tmp_path):
    project_path = tmp_path / "project.json"
    _library, payload = _save_project(project_path)
    payload["gui_elements"] = _project_payload("markup")["gui_elements"]
    payload[SEQUENCE_EXPERIMENT_PROJECT_FIELD]["content_hash"] = "0" * 64
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    entry = ProjectScanner(tmp_path).entry_from_path(project_path)

    assert entry.domain_item_count == 1
    assert entry.sequence_experiments_count == 0
    assert entry.can_open
    assert entry.open_path == str(project_path)
    assert entry.issue == "sequence_experiment_library_unavailable"


def test_result_descriptor_uses_verified_canonical_artifact_root(tmp_path):
    paths = paths_for_result_project(tmp_path / "result", "result")
    prepare_source_project(paths, language_code="en_US")
    _save_project(paths.source_project_path)
    rebuild_result_project(paths, source_files=[], language_code="en_US")

    entry = ProjectScanner(tmp_path).entry_from_path(paths.result_project_path)

    assert entry.domain_item_count == 0
    assert entry.sequence_experiments_count == 1
    assert entry.status == PROJECT_STATUS_READY
    assert entry.can_open
    assert entry.open_path == str(paths.result_project_path)
