from __future__ import annotations

import copy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from project_core.storage import ArtifactStore
from screen_selector.cv.variant_lab.contracts import CVVariantStudy
from screen_selector.cv.variant_lab.execution import execute_case
from screen_selector.cv.variant_lab.persistence import build_library
from screen_selector.selector.persistence.agent_document_adapter import load_agent_document_projection
from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
from screen_selector.selector.persistence.cv_variant_artifacts import (
    load_cv_variant_project_artifact, write_cv_variant_project_artifact,
)
from screen_selector.selector.persistence.project_location import resolve_project_location
from screen_selector.selector.persistence.result_project_adapter import (
    paths_for_result_project, prepare_source_project,
)
from screen_selector.selector.project_io import file_ops
from screen_selector.selector.project_io.scanner import ProjectScanner


def _workspace(tmp_path, monkeypatch, mode="code", *, nested=True):
    from test_cv_code_document_delivery import _project
    from test_cv_variant_lab import _case, _input

    paths = paths_for_result_project(tmp_path / "o", "project")
    if nested:
        prepare_source_project(paths, language_code="ru_RU")
    else:
        paths = replace(paths, source_root=paths.result_root, source_project_path=paths.result_project_path)
        paths.result_root.mkdir()
    canonical, _delivery = _project(paths.source_root, monkeypatch, archive_json=True)
    payload = json.loads(canonical.read_bytes())
    payload["cv_delivery"]["mode"] = mode
    payload["save_profile"]["result_project"]["agent_documents"]["enabled"] = True
    case, value = _case(), _input()
    study = CVVariantStudy(project_id=payload["project_info"]["project_id"]).with_case(case).with_input(value)
    run = execute_case(case, value)
    assert run.state == "completed", run.error
    payload["cv_variant_library"] = write_cv_variant_project_artifact(
        artifact_store=ArtifactStore(paths.source_root / payload["artifact_root"]),
        library_payload=build_library(study, [run]), project_id=study.project_id,
    )
    canonical.write_text(json.dumps(payload), encoding="utf-8")
    file_ops._refresh_cv_relocation(canonical, result_root=paths.result_root if nested else None)
    return paths


def _library(canonical):
    payload = json.loads(canonical.read_bytes())
    loaded = load_cv_variant_project_artifact(
        project_payload=payload, project_dir=str(canonical.parent),
        artifact_root_rel=payload["artifact_root"],
    )
    assert not loaded.error, loaded.error
    return loaded.payload


def _files(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and not path.name.endswith(".lock")}


def _assert_current_delivery(entry, mode):
    location = resolve_project_location(entry)
    payload = json.loads(location.canonical_path.read_bytes())
    delivery = load_cv_project_delivery(location.canonical_path)
    assert delivery.index["mode"] == mode
    assert delivery.index["project_id"] == payload["project_info"]["project_id"]
    assert (location.workspace_root / "cv_delivery.json").read_bytes() == delivery.index_path.read_bytes()
    if location.source_root != location.workspace_root:
        for source in delivery.files:
            assert (location.workspace_root / source.target_ref).read_bytes() == source.source.read_bytes()
    projection = load_agent_document_projection(location.canonical_path)
    assert projection is not None
    assert projection.context["project"]["name"] == payload["project_info"]["name"]
    assert bool(delivery.files) == (mode == "code")
    return location.canonical_path


@pytest.mark.parametrize("mode", ["parameters", "code"])
def test_cv_rename_and_duplicate_rebind_identity_preserving_frozen_results(tmp_path, monkeypatch, mode):
    paths = _workspace(tmp_path, monkeypatch, mode)
    old_library = _library(paths.source_project_path)
    old_delivery = load_cv_project_delivery(paths.source_project_path)
    immutable_before = {source.source_ref: source.source.read_bytes() for source in old_delivery.files}
    scanner = ProjectScanner(tmp_path)
    renamed = Path(file_ops.rename_project(scanner.entry_from_path(paths.result_project_path), "renamed"))
    canonical = _assert_current_delivery(renamed, mode)
    assert _library(canonical) == old_library
    for ref, content in immutable_before.items():
        assert (canonical.parent / ref).read_bytes() == content
    source_before_copy = _files(renamed.parent)
    duplicated = Path(file_ops.duplicate_project(scanner.entry_from_path(renamed), "copy"))
    copied_canonical = _assert_current_delivery(duplicated, mode)
    copied_library = _library(copied_canonical)
    assert copied_library["project_id"] != old_library["project_id"]
    assert copied_library["revision"] == old_library["revision"] + 1
    expected = copy.deepcopy(old_library)
    expected["project_id"] = copied_library["project_id"]
    expected["revision"] += 1
    for study in expected["studies"]:
        study["project_id"] = copied_library["project_id"]
    assert copied_library == expected  # Includes pixels, provenance, run outputs and traces.
    assert _files(renamed.parent) == source_before_copy
    assert not list(tmp_path.glob(".p[cr]-*"))


def test_flat_cv_copy_and_autosave_restore_rebuild_documents_and_rebind_library(tmp_path, monkeypatch):
    paths = _workspace(tmp_path, monkeypatch, nested=False)
    original_library = _library(paths.source_project_path)
    original_files = _files(paths.result_root)
    scanner = ProjectScanner(tmp_path)
    duplicated = Path(file_ops.duplicate_project(scanner.entry_from_path(paths.source_project_path), "copy"))
    restored = Path(file_ops.restore_autosave(scanner.entry_from_path(duplicated), "restored", tmp_path / "recovered"))
    project_ids = {original_library["project_id"]}
    for entry, revisions in ((duplicated, 1), (restored, 2)):
        canonical = _assert_current_delivery(entry, "code")
        library = _library(canonical)
        assert library["project_id"] not in project_ids
        project_ids.add(library["project_id"])
        expected = copy.deepcopy(original_library)
        expected["project_id"] = library["project_id"]
        expected["revision"] += revisions
        for study in expected["studies"]:
            study["project_id"] = library["project_id"]
        assert library == expected
    assert _files(paths.result_root) == original_files
    assert not list(tmp_path.rglob(".p[cr]-*"))


@pytest.mark.parametrize("copy_project,external_edit", [(False, False), (True, False), (False, True)])
def test_cv_relocation_late_failure_keeps_original_workspace(tmp_path, monkeypatch, copy_project, external_edit):
    paths = _workspace(tmp_path, monkeypatch)
    before = _files(paths.result_root)
    refresh = file_ops._refresh_cv_relocation

    def fail_after_complete_preparation(*args, **kwargs):
        if external_edit:
            (paths.result_root / "CV_METHODS.md").write_bytes(b"external editor CV notes")
        refresh(*args, **kwargs)
        raise RuntimeError("late relocation failure")

    monkeypatch.setattr(file_ops, "_refresh_cv_relocation", fail_after_complete_preparation)
    message = "Relocation rollback conflict" if external_edit else "late relocation failure"
    with pytest.raises(RuntimeError, match=message):
        file_ops._relocate_result_project(paths.result_project_path, "failed", copy=copy_project)
    assert paths.result_root.is_dir()
    assert not (tmp_path / "failed").exists()
    if external_edit:
        assert (paths.result_root / "CV_METHODS.md").read_bytes() == b"external editor CV notes"
        backups = list(tmp_path.glob(".pr-*"))
        assert len(backups) == 1
        state = json.loads((backups[0] / "state.json").read_bytes())
        assert (backups[0] / state["files"]["CV_METHODS.md"]).read_bytes() == before[Path("CV_METHODS.md")]
        return
    for ref, content in before.items():
        # Immutable history may gain a new generation; existing references retain exact bytes.
        assert (paths.result_root / ref).read_bytes() == content, ref
    _assert_current_delivery(paths.result_project_path, "code")
    assert not list(tmp_path.glob(".p[cr]-*"))


def test_cv_duplicate_rejects_corrupt_variant_asset_before_publication(tmp_path, monkeypatch):
    paths = _workspace(tmp_path, monkeypatch)
    payload = json.loads(paths.source_project_path.read_bytes())
    blob = next((paths.source_root / payload["artifact_root"] / "cv/variants/assets").glob("*.bin"))
    blob.write_bytes(b"corrupt")
    before = _files(paths.result_root)
    with pytest.raises(file_ops.ProjectFileOperationError, match="Variant asset"):
        file_ops._relocate_result_project(paths.result_project_path, "failed", copy=True)
    assert not (tmp_path / "failed").exists()
    assert _files(paths.result_root) == before
    assert not list(tmp_path.glob(".p[cr]-*"))


def test_cv_rename_dirty_document_refusal_leaves_no_backup(tmp_path, monkeypatch):
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_documents.write_guards import EditorFileOperationError

    paths = _workspace(tmp_path, monkeypatch)
    before = _files(paths.result_root)
    store = DocumentStore()
    document = paths.result_root / "CV_METHODS.md"
    store.open_document(document.read_text(encoding="utf-8"), file_path=document)
    store.update_active_text("unsaved CV notes")
    try:
        with pytest.raises(EditorFileOperationError) as error:
            file_ops._relocate_result_project(paths.result_project_path, "failed", copy=False)
        assert error.value.code == "dirty_buffer"
        assert _files(paths.result_root) == before
        assert not list(tmp_path.glob(".p[cr]-*"))
        assert not (tmp_path / "failed").exists()
    finally:
        store.mark_active_clean()
