"""A project named in any language keeps its images in a folder with a Latin name."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest

from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from ide_interaction.agent_handoff_v2.snapshot.cv_result_resources import capture_cv_result_resources
from ide_interaction.agent_handoff_v2.snapshot.publisher import generation_root_for_project
from project_core import ProjectSnapshotContext
from project_core.paths import (
    ArtifactRefError,
    project_artifact_dir,
    project_artifact_dir_name,
    validate_artifact_ref,
    validate_project_artifact_root,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.frozen_snapshot import freeze_selector_markup
from screen_selector.selector.persistence.project_merge.contracts import MergeInput
from screen_selector.selector.persistence.project_merge.service import (
    plan_project_merge,
    publish_project_merge,
)
from screen_selector.selector.persistence.result_project_adapter import (
    migrate_existing_project,
    paths_for_result_project,
)
from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
from screen_selector.selector.persistence.tree_module_models import TreeModuleDefinition
from screen_selector.selector.persistence.tree_module_writer import TreeModuleWriter
from tests.test_selector_project_merge import _StorageHost, source_project

NAMES = ["Заказы смены (копия)", "订单", "Orders 14"]


def test_a_latin_name_keeps_the_plain_folder_name():
    assert project_artifact_dir_name("C:/projects/Orders_14.json") == "Orders_14_artifacts"


@pytest.mark.parametrize("name", NAMES)
def test_any_other_name_gets_a_portable_folder(name):
    folder = project_artifact_dir_name(f"{name}.json")

    assert validate_artifact_ref(folder) == folder
    assert folder.endswith("_artifacts")
    # Windows opens the same file whatever the case of the typed path.
    assert project_artifact_dir_name(f"{name.upper()}.json") == folder


def test_projects_of_one_directory_never_share_a_folder():
    names = ["Заказы", "Склад", "Заказы 1", "Заказы 2", "订单", "订单 1", "a b", "a_b", "a.b", "é",
             "Straße 1", "Strasse 1"]

    assert len({project_artifact_dir_name(f"{name}.json") for name in names}) == len(names)


def test_only_the_folder_itself_may_have_a_name_in_any_language():
    assert validate_project_artifact_root("Orders_14_artifacts") == "Orders_14_artifacts"
    assert validate_project_artifact_root("Заказы_artifacts") == "Заказы_artifacts"
    for value in (
        "../Заказы_artifacts", "Склад/Заказы_artifacts", "Заказы_artifacts/images",
        "C:\\Заказы_artifacts", "C:Заказы_artifacts", ".screph-Заказы_artifacts", "Заказы", "", None,
    ):
        with pytest.raises(ArtifactRefError):
            validate_project_artifact_root(value)


def _open(path: Path) -> _StorageHost:
    host = _StorageHost()
    host.data_manager = DataManager(host)
    result = host.data_manager.load_annotations(str(path))
    assert result.committed, host.data_manager.get_current_load_report()
    host.current_project_file_path = str(path)
    return host


def _save(host: _StorageHost, path: Path) -> dict:
    """Save, then prove that the document names files that are there."""
    manager = host.data_manager
    assert manager.save_annotations(str(path), project_name=path.stem), manager.current_save_diagnostics
    document = json.loads(path.read_text(encoding="utf-8"))
    root = path.parent / document["artifact_root"]
    assert validate_artifact_ref(document["artifact_root"]) == project_artifact_dir_name(path)
    assert document["project_info"]["name"] == path.stem
    assert document["source_images"]
    assets = [asset for feature in document["image_features"] for asset in feature["assets"]]
    for row in (*document["source_images"], *assets):
        assert row["path"] == f"{document['artifact_root']}/{row['artifact_ref']}"
        assert hashlib.sha256((root / row["artifact_ref"]).read_bytes()).hexdigest() == row["sha256"]
    return document


def _folders(path: Path) -> list[str]:
    return sorted(item.name for item in path.parent.iterdir() if "_artifacts" in item.name)


@pytest.mark.parametrize("name", NAMES)
def test_a_project_in_any_language_keeps_its_images(tmp_path, qapp, name):
    host = _open(source_project(tmp_path, "src", "red", with_feature=True))
    path = tmp_path / "saved" / f"{name}.json"
    path.parent.mkdir()

    _save(host, path)
    reopened = _open(path)

    assert reopened.image_source is not None
    assert list(reopened.features_map) == ["feat_pattern"]
    _save(reopened, path)
    assert _folders(path) == [project_artifact_dir_name(path)]


def test_a_project_with_an_earlier_folder_name_opens_and_saves(tmp_path, qapp):
    path = source_project(tmp_path, "Заказы", "red", with_feature=True)
    earlier = path.parent / "Заказы_artifacts"
    for kept in ("modules/m1/module.json", "cv_code/generations/g1/method.py"):
        (earlier / kept).parent.mkdir(parents=True)
        (earlier / kept).write_text("kept", encoding="utf-8")
    before = {item: item.read_bytes() for item in earlier.rglob("*") if item.is_file()}
    assert project_artifact_dir(path) == earlier

    host = _open(path)
    assert host.image_source is not None
    assert list(host.features_map) == ["feat_pattern"]
    _save(host, path)

    current = path.parent / project_artifact_dir_name(path)
    assert project_artifact_dir(path) == current
    assert (current / "modules/m1/module.json").is_file()
    assert (current / "cv_code/generations/g1/method.py").is_file()
    # Nothing of the user is removed: the earlier folder is left as it was.
    assert {item: item.read_bytes() for item in earlier.rglob("*") if item.is_file()} == before
    _save(host, path)
    assert _open(path).image_source is not None


def _export_module(path: Path, artifact_root: str) -> dict:
    """Export the first element as a module, as the window does; return its registry entry."""
    document = json.loads(path.read_text(encoding="utf-8"))
    built = TreeModuleBuilder().build_from_project_payload(
        payload=document,
        definition=TreeModuleDefinition(
            module_id="m1", module_slug="first", name="First", class_name="First",
            root_element_id=document["gui_elements"][0]["id"],
        ),
        project_json_path=str(path),
        artifact_root_ref=artifact_root,
    )
    written = TreeModuleWriter(project_json_path=str(path), artifact_root_ref=artifact_root).write(
        module_slug="first", payload=built.payload,
    )
    assert written.ok, written.error
    return written.registry_entry


def test_modules_follow_an_earlier_project_to_its_latin_folder(tmp_path, qapp):
    path = source_project(tmp_path, "Заказы", "red", with_feature=True)
    earlier = path.parent / "Заказы_artifacts"
    current = project_artifact_dir_name(path)
    host = _open(path)
    host.tree_modules_registry = [_export_module(path, earlier.name)]

    for _ in range(2):
        entry, = _save(host, path)["tree_modules"]
        assert entry["module_dir"] == f"{current}/modules/first"
        assert entry["module_json_ref"] == f"{current}/modules/first/module.json"
        assert entry["class_file_ref"] == f"{current}/modules/first/First.py"
    module = json.loads((path.parent / entry["module_json_ref"]).read_text(encoding="utf-8"))
    assert module["project_documents"]["artifact_root"] == current
    assert module["project_documents"]["module_json_ref"] == entry["module_json_ref"]

    # The earlier folder looks unused now, and the module no longer needs it.
    shutil.rmtree(earlier)
    assert _open(path).tree_modules_registry[0]["freshness"] != "missing_file"


def test_a_copy_with_portable_references_asks_to_save_an_earlier_project_once(tmp_path, qapp):
    path = source_project(tmp_path, "Заказы", "red")
    document = json.loads(path.read_text(encoding="utf-8"))

    def freeze(folder: str):
        (tmp_path / folder).mkdir()
        return freeze_selector_markup(path, ProjectSnapshotContext(
            snapshot_id="snapshot:test", project_id=document["project_info"]["project_id"],
            created_at="2026-12-24T00:00:00Z", artifacts=ArtifactStore(tmp_path / folder),
        ))

    with pytest.raises(ArtifactRefError, match="save the project once"):
        freeze("before")
    with pytest.raises(InvalidContractError, match="save the project once"):
        capture_cv_result_resources(
            {**document, "cv_result_manifest_path": "Заказы_artifacts/manifests/results.json"},
            path.parent, byte_limit=1024,
        )
    _save(_open(path), path)
    assert freeze("after").module_id == "selector.markup"


def test_projects_merge_into_a_project_in_any_language(tmp_path, qapp):
    sources = [
        source_project(tmp_path, "Заказы", "red", with_feature=True),
        source_project(tmp_path, "second", "blue"),
    ]
    destination = tmp_path / "merged" / "Сборка цеха.json"
    plan = plan_project_merge(
        [MergeInput(sources[0], "A"), MergeInput(sources[1], "B")],
        destination,
        project_name="Сборка цеха",
    )

    assert publish_project_merge(plan)["canonical_written"]
    assert _open(destination).image_source is not None


def test_a_plain_project_in_any_language_moves_with_its_materials(tmp_path):
    paths = paths_for_result_project(tmp_path, "Заказы")
    paths.result_project_path.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    folder = project_artifact_dir_name(paths.result_project_path)
    (tmp_path / folder).mkdir()
    (tmp_path / folder / "image.png").write_bytes(b"image")

    migrate_existing_project(paths, language_code="ru_RU")

    assert paths.source_project_path.is_file()
    assert (paths.source_root / folder / "image.png").read_bytes() == b"image"
    assert not (tmp_path / folder).exists()


def test_deliveries_of_a_plain_project_stay_inside_its_materials(tmp_path):
    path = tmp_path / "Заказы.json"
    path.write_text('{"json_role": "canonical_project"}', encoding="utf-8")

    root = generation_root_for_project(path)

    assert root.relative_to(tmp_path).parts == (project_artifact_dir_name(path), "agent_handoff", "v2")
