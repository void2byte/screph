"""Program ownership across preferences, Save As, export and Code intent."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest

from ros_integration.settings_schema import RosConfig
from ros_integration.project_input import (
    REF, read_project_binding, write_project_input, frozen_project_config,
    copy_project_binding, program_projection, _project_id,
)
from ros_integration.node_input import interface_input
from ros_integration.save_strategy import prepare_saved_ros_output, declared_saved_ros_files
from ros_integration.code_target import saved_ros_code_target, _prepare_intent
from tests.test_ros_save_strategy import ros_project
from tests.test_ros_integration_frames_export import applied_cv_project


def _publish_workspace(project, root):
    for row in declared_saved_ros_files(project):
        path = root / row.target_ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(row.source.read_bytes())


def test_outputs_are_project_owned_and_reach_both_export_paths(ros_project, tmp_path):
    from ros_integration.export import export_code_workspace
    paths, subject, _ = ros_project
    project = paths.source_project_path
    selected = RosConfig(domain_id=187, image_topic="/robot/masks", result_topic="/robot/geometry", output_qos="sensor_data")
    prepare_saved_ros_output(project, config=selected)
    frozen = frozen_project_config(project, RosConfig(domain_id=0, result_topic="/foreign"))
    assert frozen.domain_id == 187 and program_projection(frozen) == program_projection(selected)
    files = {row.target_ref: row.source.read_bytes() for row in declared_saved_ros_files(project)}
    manifest = json.loads(files["src/screph_cv_node/screph_cv_node/package_manifest.json"])
    params = json.loads(files["src/screph_cv_node/config/ros.yaml"])["/**"]["ros__parameters"]
    for key, value in program_projection(selected).items():
        assert manifest["ros"][key] == params[key] == value
    assert 'parameter("output_qos", defaults["output_qos"])' in files["src/screph_cv_node/screph_cv_node/node.py"].decode()
    destination = tmp_path / "code-materials"
    export_code_workspace(RosConfig(project_path=str(project), subject_id=subject), destination)
    profile = json.loads((destination / "ros_target.json").read_bytes())
    assert {key: profile[key] for key in program_projection(selected)} == program_projection(selected)
    binding = read_project_binding(project)
    assert not {"python_executable", "screph_executable", "input_topic", "qos"} & binding.keys()
    write_project_input(project, binding["input"], expected_project_id=_project_id(project), domain_id=187,
                        **{**binding["program"], "result_topic": "/changed"})
    with pytest.raises(ValueError, match="binding changed"):
        declared_saved_ros_files(project)


def test_save_as_preserves_all_program_fields_and_rejects_conflict(applied_cv_project, tmp_path):
    project, _ = applied_cv_project
    config = RosConfig(domain_id=41, image_topic="/cell/images", result_topic="/cell/ports", output_qos="sensor_data")
    frozen_project_config(project, config)
    destination = tmp_path / "copy" / "project.json"
    destination.parent.mkdir()
    value = json.loads(project.read_bytes()); value["project_info"]["project_id"] = "new-copy"
    destination.write_text(json.dumps(value))
    copied = copy_project_binding(project, destination)
    assert copied["project_id"] == "new-copy"
    assert copied["program"] == program_projection(config) and copied["domain_id"] == 41
    assert copied["binding_sha256"] != read_project_binding(project)["binding_sha256"]
    write_project_input(destination, interface_input(), expected_project_id=_project_id(destination), domain_id=41)
    with pytest.raises(ValueError, match="different ROS program"):
        copy_project_binding(project, destination)


def test_generic_agent_archive_includes_verified_program_projection(applied_cv_project):
    from screen_selector.selector.persistence.agent_documents.sources import _collect_source_documents
    project, _ = applied_cv_project
    payload = json.loads(project.read_bytes())
    # Generic parameter project still carries independent ROS program settings.
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    payload["cv_delivery"] = CVDeliveryProfile().to_dict()
    project.write_text(json.dumps(payload))
    frozen_project_config(project, RosConfig(result_topic="/generic/results"))
    sources, _ = _collect_source_documents(canonical_path=project, canonical_payload=payload,
        canonical_bytes=project.read_bytes(), artifact_root=project.parent / payload["artifact_root"],
        projection_root=project.parent / "projection", archive_referenced_json=False)
    binding = next(row for row in sources if "ros_node_input" in row.roles)
    assert binding.payload == read_project_binding(project)
    assert binding.payload["program"]["result_topic"] == "/generic/results"
    assert binding.sha256_bytes == "sha256:" + hashlib.sha256((project.parent / REF).read_bytes()).hexdigest()


def test_code_target_uses_exact_node_and_rejects_workspace_edit(ros_project, tmp_path, monkeypatch):
    from ros_integration.code_target import open_saved_ros_result_code
    paths, _, _ = ros_project
    prepare_saved_ros_output(paths.source_project_path)
    workspace = tmp_path / "workspace"
    _publish_workspace(paths.source_project_path, workspace)
    target = saved_ros_code_target(paths.source_project_path, workspace)
    assert target["readiness"] == "ready"
    assert target["primary_file"] == "src/screph_cv_node/screph_cv_node/node.py"
    calls = []
    monkeypatch.setattr("ide_interaction.codegen.workspace_entry.open_codegen_workspace_file",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or "window")
    assert open_saved_ros_result_code(paths.source_project_path, workspace) == "window"
    assert calls[0][0][1] == workspace / target["primary_file"]
    (workspace / target["primary_file"]).write_bytes(b"# user edit")
    assert saved_ros_code_target(paths.source_project_path, workspace)["primary_file"] == target["primary_file"]
    with pytest.raises(ValueError, match="differs"):
        open_saved_ros_result_code(paths.source_project_path, workspace)


def test_annotation_handoff_is_truthful_intent_and_corrupt_delivery_is_not_absence(tmp_path):
    from ros_integration.qualification.fixture import create_saved_project
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    from ros_integration.code_target import open_saved_ros_result_code
    project = create_saved_project(tmp_path / "annotations")
    payload = json.loads(project.read_bytes())
    payload["gui_elements"][0]["properties"] = {}
    payload["cv_delivery"] = CVDeliveryProfile("code").to_dict()
    project.write_text(json.dumps(payload))
    delivery = build_cv_project_delivery(project)
    assert not delivery.index["subjects"]
    _prepare_intent(project, RosConfig(result_topic="/planned/results"))
    workspace = tmp_path / "intent"
    _publish_workspace(project, workspace)
    target = saved_ros_code_target(project, workspace)
    assert target["readiness"] == "intent" and not (workspace / target["primary_file"]).exists()
    assert "ROS_PACKAGE.json" not in target["files"]
    assert target["program_config"]["result_topic"] == "/planned/results"
    with pytest.raises(ValueError, match="ещё не создан"):
        open_saved_ros_result_code(project, workspace)
    delivery.index_path.write_bytes(b"{}")
    with pytest.raises(ValueError):
        _prepare_intent(project, RosConfig())


def test_pending_draft_is_bound_to_canvas_epoch_and_first_generic_save(applied_cv_project):
    from types import SimpleNamespace
    from ros_integration.project_draft import stage_program_draft, consume_program_draft, pending_program_config
    project, _ = applied_cv_project
    project_id = json.loads(project.read_bytes())["project_info"]["project_id"]
    class Owner:
        _project_generation = 2
        data_manager = SimpleNamespace(current_project_id=project_id)
    owner = Owner()
    config = RosConfig(domain_id=35, result_topic="/pending/result", output_qos="sensor_data")
    stage_program_draft(owner, config)
    assert pending_program_config(owner).result_topic == "/pending/result"
    assert consume_program_draft(owner, project)
    assert read_project_binding(project)["program"] == program_projection(config)
    assert not consume_program_draft(owner, project)
    stage_program_draft(owner, RosConfig(result_topic="/discarded"))
    owner._project_generation += 1
    assert not consume_program_draft(owner, project)
    assert read_project_binding(project)["program"]["result_topic"] == "/pending/result"
    stage_program_draft(owner, RosConfig(result_topic="/foreign"))
    owner.data_manager = SimpleNamespace(current_project_id="another-loaded-project")
    assert pending_program_config(owner) is None
    assert not consume_program_draft(owner, project)


def test_project_dialog_stages_without_changing_global_target_and_rejects_new_project(qtbot, applied_cv_project):
    from types import SimpleNamespace
    from tests.test_ros_integration_ui import make_dialog, click_and_wait
    from ros_integration.project_draft import pending_program_config
    project, _ = applied_cv_project
    class Owner:
        _project_generation = 0
        current_project_file_path = ""
        data_manager = SimpleNamespace(current_project_id=json.loads(project.read_bytes())["project_info"]["project_id"])
    owner = Owner()
    dialog, _ = make_dialog(qtbot, RosConfig(project_path=str(project)), project_owner=owner)
    assert not dialog.project_path.text()  # old global target must not leak into this unsaved project
    dialog.result_topic.setText("/draft/new")
    click_and_wait(qtbot, dialog, dialog.node_input_apply)
    assert pending_program_config(owner).result_topic == "/draft/new"
    assert read_project_binding(project) is None
    owner._project_generation += 1
    dialog.result_topic.setText("/never/staged")
    click_and_wait(qtbot, dialog, dialog.node_input_apply)
    assert pending_program_config(owner) is None
    assert "Проект изменился" in dialog._status_detail


def test_project_launcher_reuses_scope_and_drains_before_modal_parent_destruction(qtbot, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from tests.test_ros_integration_ui import FakeService, drain_test_dialog
    from ros_integration.ui.launcher import open_project_dialog
    monkeypatch.setattr("ros_integration.service.RosIntegrationService", lambda settings: FakeService())
    class Owner:
        _project_generation = 1
        current_project_file_path = ""
        data_manager = SimpleNamespace(current_project_id="unsaved")
    main = QDialog(); main.canvas_controller = Owner(); main.settings_manager = None
    qtbot.addWidget(main)
    parent = QDialog(main); qtbot.addWidget(parent); parent.show()
    dialog = open_project_dialog(main, parent=parent)
    qtbot.addWidget(dialog, before_close_func=lambda item: drain_test_dialog(qtbot, item))
    assert dialog.windowModality() == Qt.WindowModality.WindowModal
    assert open_project_dialog(main, parent=parent) is dialog
    parent.accept()
    assert dialog.parent() is main
    qtbot.waitUntil(lambda: dialog.cleanup_complete)
