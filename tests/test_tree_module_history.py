from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.tree_module_service import TreeModuleService
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.persistence.tree_module_files import TreeModuleFiles
from tests.test_tree_module_export import _definition, _element, _payload


@pytest.fixture
def module(tmp_path):
    project = tmp_path / "project.json"
    project.write_text(json.dumps(_payload()), encoding="utf-8")
    directory = tmp_path / "project_artifacts" / "modules" / "sample"
    directory.mkdir(parents=True)
    class Canvas:
        def tree_modules_for_project(self):
            return list(self.tree_modules_registry)

        def set_tree_modules_for_project(self, entries):
            self.tree_modules_registry = list(entries)

    canvas = Canvas()
    canvas.hidden_element_ids = set()
    canvas.current_project_file_path = str(project)
    canvas.elements_map = {"root": _element("root", name="Root")}
    canvas.features_map = {}
    canvas.feature_matches_map = {}
    entry = dict(
        module_id="module_root", root_element_id="root", module_slug="sample",
        module_dir="project_artifacts/modules/sample",
        module_json_ref="project_artifacts/modules/sample/module.json",
    )
    canvas.tree_modules_registry = [dict(entry)]
    manager = SimpleNamespace(
        get_current_capture_context=lambda: {},
        build_coordinate_contract=lambda _: dict(
            space="screenshot_raw_px", units="px", origin="top_left",
        ),
    )
    history = ProjectUndoService(project_generation=3)
    service = TreeModuleService(
        main_window=SimpleNamespace(project_undo_service=history),
        canvas_controller=canvas,
        data_manager=manager,
    )
    return SimpleNamespace(
        service=service, manager=manager, project=project, directory=directory,
        entry=entry, canvas=canvas, history=history,
    )


def test_failed_unbind_preserves_external_project_files_and_canvas_edits(module):
    sibling = module.directory.parent / "other"
    sibling.mkdir()
    existing, added = sibling / "existing.txt", sibling / "new.txt"
    existing.write_bytes(b"before")

    def fail(*args, **kwargs):
        existing.write_bytes(b"external edit")
        added.write_bytes(b"new file")
        module.project.write_bytes(b"external project")
        module.canvas.hidden_element_ids.add("independent")
        return False

    module.manager.save_annotations = fail
    result = module.service.remove_binding("root")
    assert result.error == "registry_save_failed"
    assert existing.read_bytes() == b"external edit"
    assert added.read_bytes() == b"new file"
    assert module.project.read_bytes() == b"external project"
    assert module.canvas.hidden_element_ids == {"independent"}
    assert module.canvas.tree_modules_registry == [module.entry]
    assert not module.history.can_undo


def test_export_rollback_only_reverts_its_own_unchanged_outputs(module):
    readme = module.directory / "README.md"
    data = module.directory / "module.json"
    note = module.directory / "personal.txt"
    readme.write_bytes(b"old readme")
    data.write_bytes(b"old data")

    def fail(*args, **kwargs):
        assert data.read_bytes() != b"old data"
        readme.write_bytes(b"external edit")
        note.write_bytes(b"new file")
        return False

    module.manager.save_annotations = fail
    result = module.service.create_or_update_module(
        root_element_id="root", name="Sample", class_name="SampleModule"
    )
    assert result.error == "registry_save_failed"
    assert readme.read_bytes() == b"external edit"
    assert note.read_bytes() == b"new file"
    assert data.read_bytes() == b"old data"
    assert not (module.directory / "SampleModule.py").exists()
    assert module.canvas.tree_modules_registry == [module.entry]
    assert result.details["rollback_conflicts"] == [str(readme)]
    assert not module.history.can_undo


def _publish(path, project_name, *, canonical_save):
    target = Path(path)
    canonical_save.capture_before(target)
    canonical_save.published = b'{"saved":true}'
    canonical_save.package_committed = True
    target.write_bytes(canonical_save.published)
    return True


@pytest.mark.parametrize("operation", ["unbind", "task", "export"])
def test_undo_redo_keeps_unrelated_files_and_canvas_state(module, operation):
    original = module.project.read_bytes()
    external = module.directory / "other.txt"
    external.write_bytes(b"previous")
    module.manager.save_annotations = _publish
    if operation == "unbind":
        result = module.service.remove_binding("root")
        targets = []
    elif operation == "task":
        result = module.service.create_agent_task("root")
        targets = [module.directory / "agent_task.md"]
    else:
        result = module.service.create_or_update_module(
            root_element_id="root", name="Sample", class_name="SampleModule",
        )
        targets = [module.directory / name for name in ("module.json", "README.md", "SampleModule.py")]
    assert result.ok, result
    generated = {path: path.read_bytes() for path in targets}
    updated = module.canvas.tree_modules_registry
    assert updated != [module.entry]
    external.write_bytes(b"external")
    module.canvas.hidden_element_ids.add("independent")
    assert module.history.undo().ok
    assert module.project.read_bytes() == original
    assert module.canvas.tree_modules_registry == [module.entry]
    assert not any(path.exists() for path in targets)
    assert module.history.redo().ok
    assert module.project.read_bytes() == b'{"saved":true}'
    assert module.canvas.tree_modules_registry == updated
    assert {path: path.read_bytes() for path in targets} == generated
    assert external.read_bytes() == b"external"
    assert module.canvas.hidden_element_ids == {"independent"}


def test_partial_writer_failure_restores_asset_json_and_helper(tmp_path, monkeypatch):
    from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
    from screen_selector.selector.persistence.tree_module_writer import TreeModuleWriter

    project = tmp_path / "project.json"
    project.write_text(json.dumps(_payload()), encoding="utf-8")
    directory = tmp_path / "project_artifacts" / "modules" / "sample"
    directory.mkdir(parents=True)
    (directory / "module.json").write_bytes(b"previous")
    (directory / "personal.txt").write_bytes(b"independent")
    (tmp_path / "project_artifacts" / "image.png").write_bytes(b"asset")
    source = _payload()
    source["gui_elements"][0]["image_series"] = [
        {"annotation": "0", "assets": [{"kind": "image", "artifact_ref": "project_artifacts/image.png"}]}
    ]
    payload = TreeModuleBuilder().build_from_project_payload(
        payload=source, definition=replace(_definition(), asset_mode="self_contained"),
        project_json_path=str(project), artifact_root_ref="project_artifacts",
    ).payload
    write = TreeModuleFiles.write

    def fail_last(files, path, data):
        if path.name == "README.md":
            assert list((directory / "assets").iterdir())
            assert (directory / "RootModule.py").exists()
            raise OSError("readme refused")
        write(files, path, data)

    monkeypatch.setattr(TreeModuleFiles, "write", fail_last)
    result = TreeModuleWriter(
        project_json_path=str(project), artifact_root_ref="project_artifacts"
    ).write(module_slug="sample", payload=payload)
    assert result.error == "readme refused"
    assert {p.name: p.read_bytes() for p in directory.rglob("*") if p.is_file()} == {
        "module.json": b"previous", "personal.txt": b"independent",
    }


@pytest.mark.parametrize("publish", [True, False])
def test_task_save_exception_honours_publication_boundary(module, publish):
    task = module.directory / "agent_task.md"
    task.write_bytes(b"original")

    def fail(*args, **kwargs):
        if publish:
            _publish(*args, **kwargs)
        raise OSError("save failed")

    module.manager.save_annotations = fail
    result = module.service.create_agent_task("root")
    assert result.error == "registry_save_failed"
    assert result.details["canonical_written"] is publish
    assert module.history.can_undo is publish
    if publish:
        assert module.project.read_bytes() == b'{"saved":true}'
        assert task.read_bytes() != b"original"
        assert module.canvas.tree_modules_registry[0]["agent_task_ref"].endswith("agent_task.md")
        assert module.history.undo().ok
    assert task.read_bytes() == b"original"
    assert module.canvas.tree_modules_registry == [module.entry]


def test_external_edit_after_commit_rejects_history_without_reverting_save(module):
    def save(*args, **kwargs):
        _publish(*args, **kwargs)
        module.project.write_bytes(b"external")
        return True

    module.manager.save_annotations = save
    result = module.service.create_agent_task("root")
    assert result.error == "registry_history_failed"
    assert result.details["canonical_written"]
    assert module.project.read_bytes() == b"external"
    assert (module.directory / "agent_task.md").is_file()
    assert "agent_task_ref" in module.canvas.tree_modules_registry[0]
    assert not module.history.can_undo


@pytest.mark.parametrize("success", [True, False])
def test_bulk_export_saves_only_successful_modules_once(module, success):
    registry = []
    for name in ["first", "bad", "last"]:
        module.canvas.elements_map[name] = _element(name, name=name)
        registry.append(dict(
            root_element_id=name, module_id="module_" + name, module_slug=name,
            asset_mode="invalid" if name == "bad" else "refs_only",
            module_json_ref=f"project_artifacts/modules/{name}/module.json", freshness="stale",
        ))
    module.canvas.tree_modules_registry = registry
    calls = []

    def save(*args, **kwargs):
        calls.append(1)
        return success and _publish(*args, **kwargs)

    module.manager.save_annotations = save
    result = module.service.update_stale_modules()
    assert len(calls) == 1
    assert [item.ok for item in result.results] == [success, False, success]
    assert result.updated_count == (2 if success else 0)
    assert result.failed_count == (1 if success else 3)
    assert not (module.directory.parent / "bad" / "module.json").exists()
    if success:
        assert module.history.stack.count() == 1
        assert module.history.undo().ok
    assert module.canvas.tree_modules_registry == registry
    assert not list(module.directory.parent.rglob("module.json"))


def test_task_does_not_write_above_modules(module):
    module.canvas.tree_modules_registry[0]["module_json_ref"] = "project_artifacts/modules/../../module.json"
    module.manager.save_annotations = _publish
    result = module.service.create_agent_task("root")
    assert not result.ok
    assert not (module.project.parent / "agent_task.md").exists()
    assert not module.history.can_undo


def test_task_undo_does_not_overwrite_an_unchanged_output(module):
    module.manager.save_annotations = _publish
    result = module.service.create_agent_task("root")
    assert result.ok
    task = Path(result.agent_task_path)
    module.canvas.tree_modules_registry = [module.entry]
    result = module.service.create_agent_task("root")
    assert result.ok
    task.write_bytes(b"user edit")
    assert module.history.undo().ok
    assert task.read_bytes() == b"user edit"


@pytest.mark.parametrize("failure", [None, "preparation", "publication", "cleanup", "external"])
def test_real_module_export_and_save_failure(tmp_path, monkeypatch, qapp, failure):
    from screen_selector.capture.domain.project_timeline_state import ProjectTimelineStateError
    from screen_selector.selector.persistence import data_manager as owner
    from tests.test_selector_save_profile import _DummyCanvasController, _build_element

    class Canvas(_DummyCanvasController):
        def tree_modules_for_project(self):
            return list(self.tree_modules_registry)

        def set_tree_modules_for_project(self, entries):
            self.tree_modules_registry = list(entries)

    canvas = Canvas({"1": _build_element()})
    canvas.tree_modules_registry = []
    manager = owner.DataManager(canvas)
    canvas.data_manager = manager
    project = tmp_path / "real.json"
    canvas.current_project_file_path = str(project)
    assert manager.save_annotations(str(project), "Original")
    original = project.read_bytes()
    history = ProjectUndoService(project_generation=1)
    service = TreeModuleService(
        main_window=SimpleNamespace(project_undo_service=history),
        canvas_controller=canvas, data_manager=manager,
    )

    def fail(*args, **kwargs):
        raise ProjectTimelineStateError("timeline failed")

    if failure == "cleanup":
        def fail_cleanup(storage):
            previous = Path(owner.ProjectArtifactStoragePreparer.previous_artifact_storage_path(
                storage.artifact_dir_path,
            ))
            assert previous.exists()
            raise OSError("interrupted artifact cleanup")

        monkeypatch.setattr(owner.ProjectArtifactStoragePreparer, "commit_published_storage", fail_cleanup)
    elif failure == "external":
        write = TreeModuleFiles.write

        def update_project(files, path, data):
            write(files, path, data)
            if path.name == "README.md":
                project.write_bytes(b'{"external":true}')

        monkeypatch.setattr(TreeModuleFiles, "write", update_project)
    elif failure:
        name = "prepare_project_timeline_state" if failure == "preparation" else "write_project_timeline_state"
        monkeypatch.setattr(owner, name, fail)
    result = service.create_or_update_module(root_element_id="1", name="Test", class_name="TestModule")
    assert result.ok is (failure is None), (result, manager.get_current_save_diagnostics())
    module_json = Path(result.module_json_path)
    if failure == "cleanup":
        assert result.details == {"canonical_written": True, "package_committed": False}
        assert not history.can_undo
        assert module_json.is_file()
        assert project.read_bytes() != original
        assert owner.ProjectArtifactStoragePreparer.publication_marker_path(
            str(tmp_path / "real_artifacts"),
        ).exists()
        return
    if failure == "external":
        assert result.details["rollback_conflicts"] == [str(project)]
        assert project.read_bytes() == b'{"external":true}'
        assert not history.can_undo
        assert not module_json.exists()
        assert canvas.tree_modules_for_project() == []
        return
    if failure == "preparation":
        assert result.details["canonical_written"] is False
        assert not module_json.exists()
        assert not history.can_undo
    else:
        if failure:
            assert result.details["canonical_written"] is True
        assert json.loads(project.read_bytes())["tree_modules"][0]["module_id"] == result.module_id
        assert module_json.is_file()
        assert history.undo().ok
    assert project.read_bytes() == original
    assert canvas.tree_modules_for_project() == []
    assert not module_json.exists()
    if failure != "preparation":
        assert history.redo().ok
        assert module_json.is_file()
        assert canvas.tree_modules_for_project()[0]["module_id"] == result.module_id


@pytest.mark.parametrize("duplicate_id", [False, True])
def test_bulk_export_cannot_overwrite_another_root(module, duplicate_id):
    module.canvas.elements_map["other"] = _element("other", name="Other")
    registry = [
        dict(module_id="same" if duplicate_id else name, root_element_id=name,
             name="Shared Name", freshness="stale",
             module_json_ref=f"project_artifacts/modules/{name}/module.json")
        for name in ("root", "other")
    ]
    module.canvas.tree_modules_registry = registry
    module.manager.save_annotations = _publish
    result = module.service.update_stale_modules()
    assert not result.ok
    if duplicate_id:
        assert [r.error for r in result.results] == ["module_binding_conflict"] * 2
        assert not module.history.can_undo
    else:
        assert result.results[0].ok
        assert result.results[1].error == "module_slug_collision"
        assert len(module.canvas.tree_modules_registry) == 2
        assert module.history.undo().ok
    assert module.canvas.tree_modules_registry == registry
    assert not list(module.directory.parent.rglob("module.json"))
