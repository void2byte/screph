"""Normal Save/Code ROS output: exact identity, managed edits and external SDK."""
import hashlib
import json
from pathlib import Path
import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ros_integration import save_strategy as ros
from screen_selector.selector.application import project_save_flow_service as flow
from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile, save_profile_to_dict, get_save_strategy_for_profile,
    iter_save_target_descriptors, build_save_profile_preview,
)
from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
from screen_selector.selector.persistence.result_project_adapter import (
    paths_for_result_project, prepare_source_project, declared_result_source_files,
    rebuild_result_project,
)
from tests.test_ros_integration_frames_export import applied_cv_project


@pytest.fixture
def ros_project(applied_cv_project, tmp_path):
    original, subject = applied_cv_project
    paths = paths_for_result_project(tmp_path / "result", original.stem)
    prepare_source_project(paths, language_code="ru_RU")
    shutil.copytree(original.parent, paths.source_root, dirs_exist_ok=True)
    delivery = build_cv_project_delivery(paths.source_project_path)
    return paths, subject, delivery


@pytest.mark.parametrize("mode,offered", [
    ("general", True), ("industrial", True), ("uav", True),
    ("gui_automation", False), ("ground_robotics", False),
])
def test_ros_target_uses_mode_policy_and_keeps_editor_independent(mode, offered):
    ids = {item.id for item in iter_save_target_descriptors(mode)}
    assert ("ros2" in ids) is offered
    profile = save_profile_to_dict(get_default_save_profile())
    profile["project_target_by_mode"][mode] = "ros2"
    if not offered:
        with pytest.raises(ValueError):
            get_save_strategy_for_profile(profile, program_mode=mode)
        return
    assert isinstance(get_save_strategy_for_profile(profile, program_mode=mode), ros.Ros2SaveStrategy)
    preview = build_save_profile_preview(profile, program_mode=mode)
    assert "ROS_PACKAGE.json" in preview["files"]
    assert not any(".venv" in path for path in preview["files"])
    assert profile["code_tool_mode"] == get_default_save_profile().code_tool_mode


def test_ros_target_widget_explains_external_environment_and_restores_controls(qtbot):
    from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog

    dialog = SaveSettingsDialog(program_mode="general")
    qtbot.addWidget(dialog)
    assert dialog.python_environment_enabled_checkbox.isChecked()
    dialog.target_combo.setCurrentIndex(dialog.target_combo.findData("ros2"))
    assert not dialog.python_environment_enabled_checkbox.isEnabled()
    assert not dialog.python_environment_manager_combo.isEnabled()
    assert "внешняя среда ROS 2" in dialog.preview_label.text()
    dialog.target_combo.setCurrentIndex(dialog.target_combo.findData("screph_cv"))
    assert dialog.python_environment_enabled_checkbox.isEnabled()
    assert dialog.python_environment_enabled_checkbox.isChecked()
    assert dialog.python_environment_manager_combo.isEnabled()


def test_multiple_saved_runs_require_explicit_native_choice(qtbot):
    from PySide6.QtWidgets import QDialogButtonBox
    from ros_integration.ui.save_subject import RosSaveSubjectDialog

    dialog = RosSaveSubjectDialog((("run:first", "Пластина · Contours · run:first"),
                                   ("run:second", "Пластина · Contours · run:second")))
    qtbot.addWidget(dialog)
    assert dialog.objectName() == "rosSaveSubjectDialog"
    assert dialog.subject_combo.objectName() == "rosSaveSubjectId"
    assert dialog.selected_subject_id == ""
    assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()
    dialog.subject_combo.setCurrentIndex(dialog.subject_combo.findData("run:second"))
    assert dialog.selected_subject_id == "run:second"
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()
    assert dialog.result() != dialog.DialogCode.Accepted


def test_ros_save_does_not_dispatch_model_even_when_editor_auto_open_is_enabled(monkeypatch):
    from screen_selector.selector.application import code_tool_service as code

    calls = []
    monkeypatch.setattr(code, "send_code_context", lambda *a, **k: pytest.fail("unexpected model request"))
    monkeypatch.setattr(code, "_publish_dispatch_result", lambda *a: None)
    monkeypatch.setattr(code, "launch_code_tool", lambda *a, **k: calls.append(k))
    result = ros.open_saved_ros_code(
        SimpleNamespace(), "workspace", workspace_root="workspace", canonical_path="project.json",
        profile=replace(get_default_save_profile(), code_tool_mode="codex_vscode", open_code_tool_after_save=True),
    )
    assert result.code == "ros_editor_requested"
    assert calls == [{"workspace_dir": "workspace", "for_generation": False}]


def test_ros_environment_never_probes_installs_or_rewrites_existing_venv(tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as env

    (tmp_path / "pyproject.toml").write_bytes(b"user-owned")
    (tmp_path / ".venv").mkdir()
    monkeypatch.setattr(env, "_normalize_profile", lambda *_: pytest.fail("ROS entered normal environment preparation"))
    result = env.prepare_project_python_environment(
        project_dir=tmp_path, workspace_root=tmp_path, project_name="demo",
        project_target="ros2", profile=object(), language_code="ru_RU",
    )
    assert result.status == "external" and not result.ready
    assert result.local_environment_path is None and result.contract_path is None
    assert sorted(path.name for path in tmp_path.iterdir()) == [".venv", "pyproject.toml"]
    assert (tmp_path / "pyproject.toml").read_bytes() == b"user-owned"


def test_ros_settings_snapshot_does_not_read_global_project_or_subject():
    read = []
    def get_setting(name, default):
        read.append(name)
        return 23 if name == "ros_integration.domain_id" else default
    config = ros._profile(SimpleNamespace(get_setting=get_setting))
    assert config.domain_id == 23
    assert config.project_path == config.subject_id == config.code_subject_id == ""
    assert set(read) == {f"ros_integration.{name}" for name in (
        "domain_id", "input_topic", "image_topic", "result_topic", "qos", "output_qos", "node_input",
    )}


def test_switching_to_ros_disables_old_environment_contract_without_touching_it(tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as env

    contract = tmp_path / env.PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH
    (tmp_path / ".venv").mkdir()
    sentinel = tmp_path / ".venv/user-file"
    sentinel.write_bytes(b"preserve")
    previous = env._build_contract_payload(
        status="ready", requested_manager="venv", effective_manager="venv", manager_version="",
        project_root=tmp_path, workspace=tmp_path, target="screph_cv",
        local_environment=tmp_path / ".venv", shared_cache=tmp_path / "cache",
        python_probe=None, dependencies=(), project_dependencies=(),
        requirements_managed=False, storage_mode="venv", environment_managed=True,
        shared_profile=None, diagnostics=(),
    )
    env._write_contract(contract, previous)
    monkeypatch.setattr(env, "_probe_python", lambda *a, **k: pytest.fail("old environment probed"))
    env.prepare_project_python_environment(
        project_dir=tmp_path, workspace_root=tmp_path, project_name="demo",
        project_target="ros2", profile=object(), language_code="ru_RU",
    )
    loaded = env.load_project_python_environment(tmp_path)
    assert not loaded.ready and loaded.payload["status"] == "disabled"
    assert loaded.payload["environment"] == previous["environment"]
    assert sentinel.read_bytes() == b"preserve"
    with pytest.raises(env.ProjectPythonEnvironmentError, match="disabled"):
        env.project_python_command_for_path(tmp_path / "main.py")


def test_exact_saved_run_reaches_result_workspace_without_regeneration(ros_project, monkeypatch):
    paths, subject, delivery = ros_project
    before = paths.source_project_path.read_bytes()
    monkeypatch.setattr(
        "screen_selector.selector.persistence.cv_code_delivery.build_cv_project_delivery",
        lambda *_: pytest.fail("export regenerated CV"),
    )
    inventory = ros.prepare_saved_ros_output(paths.source_project_path)
    assert inventory["subjects"] == [subject]
    assert inventory["canonical_sha256"] == hashlib.sha256(before).hexdigest()
    assert paths.source_project_path.read_bytes() == before
    receipt = rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    assert not receipt.conflicts
    for item in ros.declared_saved_ros_files(paths.source_project_path):
        assert (paths.result_root / item.target_ref).read_bytes() == item.source.read_bytes()
    manifest = json.loads((paths.result_root / "src/screph_cv_node/screph_cv_node/package_manifest.json").read_bytes())
    assert manifest["default_subject_id"] == subject
    assert manifest["canonical_sha256"] == delivery.index["canonical_sha256"]


def test_native_code_opens_exact_published_node_without_generation(ros_project, monkeypatch):
    from ide_interaction.codegen import workspace_entry
    from screen_selector.selector.application import code_tool_service as code

    paths, _, _ = ros_project
    ros.prepare_saved_ros_output(paths.source_project_path)
    rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    calls = []
    monkeypatch.setattr(workspace_entry, "open_codegen_workspace_file", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(code, "_publish_dispatch_result", lambda *a: None)
    monkeypatch.setattr(code, "send_code_context", lambda *a, **k: pytest.fail("model request"))
    window = SimpleNamespace(settings_manager=object())
    result = ros.open_saved_ros_code(
        SimpleNamespace(main_window_ref=window), paths.result_root,
        workspace_root=paths.result_root, canonical_path=paths.source_project_path,
        profile=get_default_save_profile(),
    )
    assert result.code == "ros_code_opened"
    assert calls[0][0] == (paths.result_root, paths.result_root / "src/screph_cv_node/screph_cv_node/node.py")
    assert calls[0][1]["project_json"] == paths.source_project_path


def test_selection_is_bound_to_the_delivery_presented_to_user(ros_project):
    paths, subject, _ = ros_project
    options, previous, digest = ros.saved_ros_subject_options(paths.source_project_path)
    assert [identity for identity, _ in options] == [subject]
    assert previous == "" and "canny" in options[0][1].lower()
    with pytest.raises(ValueError, match="changed while selecting"):
        ros.prepare_saved_ros_output(paths.source_project_path, default_subject_id=subject,
                                     expected_delivery_sha256="0" * 64)
    assert not (paths.source_root / ros.INVENTORY_REF).exists()
    ros.prepare_saved_ros_output(paths.source_project_path, default_subject_id=subject,
                                 expected_delivery_sha256=digest)
    assert ros.saved_ros_subject_options(paths.source_project_path)[1] == subject


def test_manual_package_edit_is_preserved_and_blocks_code_handoff(ros_project, monkeypatch):
    paths, _, _ = ros_project
    ros.prepare_saved_ros_output(paths.source_project_path)
    rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    node = paths.result_root / "src/screph_cv_node/screph_cv_node/node.py"
    edited = node.read_bytes() + b"\n# user edit\n"
    node.write_bytes(edited)
    ros.prepare_saved_ros_output(paths.source_project_path)
    monkeypatch.setattr("screen_selector.selector.application.project_job_runner.run_project_job", lambda work, **_: work())
    handler = SimpleNamespace()
    with pytest.raises(ValueError, match="node.py"):
        flow._rebuild_result_after_save(handler, paths, "ru_RU")
    assert node.read_bytes() == edited


def test_modified_generated_source_and_stale_canonical_are_rejected(ros_project):
    paths, _, _ = ros_project
    ros.prepare_saved_ros_output(paths.source_project_path)
    (first, *_) = ros.declared_saved_ros_files(paths.source_project_path)
    before = first.source.read_bytes()
    first.source.write_bytes(before + b"bad")
    with pytest.raises(ValueError, match="verified inventory"):
        ros.declared_saved_ros_files(paths.source_project_path)
    first.source.write_bytes(before)
    paths.source_project_path.write_bytes(paths.source_project_path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="stale"):
        ros.declared_saved_ros_files(paths.source_project_path)


def test_switching_consumer_retires_only_ros_pointer_and_keeps_source_history(ros_project):
    paths, _, _ = ros_project
    ros.prepare_saved_ros_output(paths.source_project_path)
    before = ros.declared_saved_ros_files(paths.source_project_path)
    ros.clear_saved_ros_output(paths.source_project_path)
    assert ros.declared_saved_ros_files(paths.source_project_path) == ()
    assert all(item.source.is_file() for item in before)
    assert paths.source_project_path.is_file()


def test_parameters_only_ros_save_is_blocked_before_destination_creation():
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    manager = SimpleNamespace(get_current_cv_delivery_profile=lambda: CVDeliveryProfile().to_dict())
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(canvas_controller=SimpleNamespace(data_manager=manager)))
    with pytest.raises(ValueError, match="Код"):
        flow._require_ros_code_mode(handler, "ros2")
    flow._require_ros_code_mode(handler, "screph_cv")
