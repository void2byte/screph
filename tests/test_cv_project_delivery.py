"""Cross-owner regressions for selected CV delivery and project publication."""
from __future__ import annotations

from ui_common import notifications

import ast
import json
from pathlib import Path
import runpy
from types import SimpleNamespace, ModuleType

import numpy as np
import pytest

from screen_selector.cv.delivery_contracts import CVDeliveryProfile, project_cv_delivery_profile
from screen_selector.selector.persistence.cv_code_delivery import (
    CVProjectDeliveryError, build_cv_project_delivery, load_cv_project_delivery,
    update_project_cv_delivery_profile,
)
from screen_selector.selector.persistence.result_project_adapter import (
    declared_result_source_files, migrate_existing_project, paths_for_result_project,
    rebuild_result_project,
)


@pytest.fixture
def delivered(tmp_path, monkeypatch):
    # Exercise emitter/producer/result boundaries; the CV owner's test exercises
    # capture of a real applied manifest separately.
    from tests.test_cv_code_document_delivery import _project

    paths = paths_for_result_project(tmp_path / "project", "project")
    migrate_existing_project(paths, language_code="en_US")
    source, delivery = _project(paths.source_root, monkeypatch)
    assert source == paths.source_project_path
    return paths, delivery


def _rebuild(paths):
    return rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="en_US")


def test_profile_save_load_save_as_and_frozen_autosave(qapp, tmp_path):
    from PySide6.QtGui import QImage
    from screen_selector.selector.persistence.data_manager import DataManager
    from tests.selector_project_load_support import ProjectLoadTestHost

    def empty_canvas():
        class Canvas(ProjectLoadTestHost, SimpleNamespace):
            pass

        canvas = Canvas(
            elements_map={}, graph_manager=SimpleNamespace(elements={}, edge_objects={}),
            canvas_view=SimpleNamespace(base_pixmap=QImage(), screen=lambda: None),
            main_window_logic=SimpleNamespace(settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None: default)),
            tree_modules_for_project=lambda: [], feature_operation_history_for_project=lambda: [],
            project_canvas_object_state=lambda: {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
            project_canvas_layer_state=lambda: {"layers": [
                {"id": name, "visible": True, "opacity": 1.0}
                for name in ("base", "cv", "annotations", "features", "agent", "measurements")]},
            restore_project_canvas_object_state=lambda payload: None,
            restore_project_canvas_layer_state=lambda payload: None,
            clear_all_data=lambda: None, set_base_image=lambda image: None,
        )
        canvas.initialize_project_load_host()
        return canvas

    canvas = empty_canvas()
    manager = DataManager(canvas)
    manager.cv_delivery_state.set_mode("code")
    frozen = manager.capture_auto_save_snapshot()
    manager.cv_delivery_state.set_mode("parameters")
    auto_path = tmp_path / "auto.json"
    assert manager.save_annotations_from_snapshot(frozen, str(auto_path))
    assert json.loads(auto_path.read_bytes())["cv_delivery"] == CVDeliveryProfile("code", 1).to_dict()
    restored = DataManager(empty_canvas())
    restored.load_annotations(str(auto_path))
    assert restored.cv_delivery_state.profile == CVDeliveryProfile("code", 1)
    moved = tmp_path / "renamed.json"
    assert restored.save_annotations(str(moved), project_name="Renamed")
    assert project_cv_delivery_profile(json.loads(moved.read_bytes())).mode == "code"
    restored._reset_current_manifest_state()
    assert restored.cv_delivery_state.profile == CVDeliveryProfile()
    with pytest.raises(ValueError):
        restored.set_current_cv_delivery_profile({**CVDeliveryProfile().to_dict(), "mode": "guess"})


def test_nested_delivery_consumed_by_generated_script_and_environment(delivered, monkeypatch):
    from screen_selector.selector.application.project_script_service import generate_project_main_py
    from screen_selector.selector.persistence import project_python_environment_adapter as env

    paths, delivery = delivered
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: [])))
    generate_project_main_py(handler, str(paths.source_root), "project", "en_US")
    assert not _rebuild(paths).conflicts
    for item in delivery.files:
        assert (paths.result_root / item.target_ref).read_bytes() == item.source.read_bytes()
    script = paths.result_root / "main.py"
    ast.parse(script.read_text(encoding="utf-8"))
    runtime = ModuleType("automation_runtime")
    runtime.click_in_area = lambda *_args: pytest.fail("Publication must not trigger input actions")
    runtime.load_project_elements = lambda *_args: []
    runtime.open_project_window_binding = lambda *_args: pytest.fail("Publication must not select a window")
    monkeypatch.setitem(__import__("sys").modules, "automation_runtime", runtime)
    monkeypatch.syspath_prepend(str(paths.result_root))
    namespace = runpy.run_path(str(script))
    assert namespace["CV_DELIVERY_MODE"] == "code"
    result = namespace["run_cv"]("method:camera", np.zeros((48, 64, 3), dtype=np.uint8))
    assert isinstance(result, dict) and result
    baseline = env._project_requirements(paths.result_root, "internal", env._normalize_profile({
        "include_target_dependencies": False, "include_ml_dependencies": False}))
    assert set(baseline) == set(delivery.index["requirements"])
    cv_baseline = env._project_requirements(paths.result_root, "screph_cv", env._normalize_profile({}))
    assert len([item for item in cv_baseline if item.startswith("opencv-")]) == 1
    assert "cv_methods/" in (paths.result_root / "CV_METHODS.md").read_text(encoding="utf-8")


def test_switch_to_parameters_retires_owned_code_and_preserves_user_edits(delivered):
    paths, delivery = delivered
    _rebuild(paths)
    edited = next(item for item in delivery.files if item.target_ref.endswith("pipeline.py"))
    target = paths.result_root / edited.target_ref
    target.write_bytes(target.read_bytes() + b"\n# user change\n")
    update_project_cv_delivery_profile(paths.source_project_path, CVDeliveryProfile("parameters", 1).to_dict())
    parameters = build_cv_project_delivery(paths.source_project_path)
    receipt = _rebuild(paths)
    assert parameters.mode == "parameters" and parameters.files == ()
    assert target.read_bytes().endswith(b"# user change\n")
    assert any(item.path == edited.target_ref for item in receipt.conflicts)
    assert not (paths.result_root / "cv_methods/__init__.py").exists()
    assert json.loads((paths.result_root / "cv_delivery.json").read_bytes())["mode"] == "parameters"


def test_stale_and_corrupt_sources_block_consumers(delivered):
    paths, delivery = delivered
    frozen_sources = declared_result_source_files(paths)
    source = delivery.files[0].source
    before = source.read_bytes()
    source.write_bytes(before + b"tampered")
    with pytest.raises(CVProjectDeliveryError):
        declared_result_source_files(paths)
    with pytest.raises((CVProjectDeliveryError, ValueError)):
        rebuild_result_project(paths, source_files=frozen_sources, language_code="en_US")
    source.write_bytes(before)
    project = json.loads(paths.source_project_path.read_bytes())
    project["project_info"]["name"] = "changed"
    paths.source_project_path.write_text(json.dumps(project), encoding="utf-8")
    with pytest.raises(CVProjectDeliveryError, match="stale"):
        load_cv_project_delivery(paths.source_project_path)


def test_script_export_from_result_descriptor_carries_actual_cv_files(delivered, monkeypatch, tmp_path):
    from screen_selector.selector.application import project_script_service as scripts
    from tests.test_project_script_coordinates import _handler

    paths, delivery = delivered
    _rebuild(paths)
    handler = _handler()
    handler.main_window_ref.canvas_controller = SimpleNamespace(
        current_project_file_path=str(paths.result_project_path),
        data_manager=SimpleNamespace(
            current_project_id=delivery.index["project_id"],
            cv_delivery_state=SimpleNamespace(profile=CVDeliveryProfile("code")),
        ),
    )
    handler.main_window_ref.translation_manager = SimpleNamespace(get_current_language=lambda: "en_US")
    handler.main_window_ref.update_status_bar = lambda message: None
    script = tmp_path / "export.py"
    monkeypatch.setattr(scripts.QFileDialog, "getSaveFileName", lambda *args: (str(script), ""))
    monkeypatch.setattr(notifications, "information", lambda *args: None)
    monkeypatch.setattr(notifications, "critical", lambda *args: pytest.fail(str(args[-1])))
    scripts.export_to_script(handler, str(tmp_path))
    text = script.read_text(encoding="utf-8")
    ast.parse(text)
    assert "from cv_methods import CV_METHODS" in text
    assert "with_name('export_cv')" in text
    for item in delivery.files:
        assert (tmp_path / "export_cv" / item.target_ref).read_bytes() == item.source.read_bytes()
    old_script = script.read_bytes()
    old_assets = {item.target_ref: item.source.read_bytes() for item in delivery.files}
    profile = CVDeliveryProfile("parameters", 1)
    update_project_cv_delivery_profile(paths.source_project_path, profile.to_dict())
    build_cv_project_delivery(paths.source_project_path)
    handler.main_window_ref.canvas_controller.data_manager.cv_delivery_state.profile = profile
    errors = []
    monkeypatch.setattr(notifications, "critical", lambda *args: errors.append(str(args[-1])))
    import os
    original_replace = os.replace

    def locked_script(path, destination):
        if Path(destination) == script:
            raise PermissionError("script is locked")
        return original_replace(path, destination)

    with monkeypatch.context() as patcher:
        patcher.setattr(os, "replace", locked_script)
        scripts.export_to_script(handler, str(tmp_path))
    assert errors and script.read_bytes() == old_script
    for name, data in old_assets.items():
        assert (tmp_path / "export_cv" / name).read_bytes() == data
    scripts.export_to_script(handler, str(tmp_path))
    assert "CV_DELIVERY_MODE = 'parameters'" in script.read_text(encoding="utf-8")
    assert not (tmp_path / "export_cv/cv_methods/__init__.py").exists()


def test_nested_publication_rolls_back_every_original_byte(delivered, monkeypatch):
    paths, _delivery = delivered
    _rebuild(paths)
    original = {p.relative_to(paths.result_root).as_posix(): p.read_bytes()
                for p in paths.result_root.rglob("*") if p.is_file()
                and not p.is_relative_to(paths.source_root) and not p.name.endswith(".lock")}
    update_project_cv_delivery_profile(paths.source_project_path, CVDeliveryProfile("code", 1).to_dict())
    build_cv_project_delivery(paths.source_project_path)
    replace = Path.replace
    raised = False

    def fail_once(path, destination):
        nonlocal raised
        if not raised and "staged" in path.parts and path.name == "cv_delivery.json":
            raised = True
            raise PermissionError("publication interrupted")
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_once)
    with pytest.raises(PermissionError):
        _rebuild(paths)
    assert raised
    for name, data in original.items():
        assert (paths.result_root / name).read_bytes() == data
    assert not list(paths.result_root.glob(".screph-result-txn-*"))


def test_dirty_editor_prevents_partial_result_publication(delivered):
    from ide_interaction.codegen.editor_documents.write_guards import publishes_editor_state, EditorFileOperationError

    paths, _delivery = delivered
    _rebuild(paths)
    index = paths.result_root / "cv_delivery.json"
    before = index.read_bytes()

    class Editor:
        def snapshots(self):
            return [SimpleNamespace(file_path=index, dirty=True)]

        @publishes_editor_state
        def change(self):
            pass

    editor = Editor()
    editor.change()
    update_project_cv_delivery_profile(paths.source_project_path, CVDeliveryProfile("code", 1).to_dict())
    build_cv_project_delivery(paths.source_project_path)
    with pytest.raises(EditorFileOperationError, match="modified document"):
        _rebuild(paths)
    assert index.read_bytes() == before
    assert not list(paths.result_root.glob(".screph-result-txn-*"))


@pytest.mark.parametrize("name", ["cv_methods/../notes.py", "cv_methods/CON.py", "cv_methods/helper.py:stream", "cv_methods/helper.py."])
def test_nested_result_paths_cannot_escape_or_alias(delivered, name):
    from screen_selector.selector.persistence.result_project_adapter import ResultSourceFile

    paths, delivery = delivered
    with pytest.raises(ValueError):
        rebuild_result_project(paths, source_files=[ResultSourceFile(delivery.files[0].source, name)], language_code="en_US")
