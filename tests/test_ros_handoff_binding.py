"""ROS settings are required snapshot inputs, independent of optional archives."""
from dataclasses import replace
import json

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
from ros_integration.handoff import PROGRAM_CONTRACT_ROLE
from ros_integration.node_input import topic_input
from ros_integration.project_input import read_project_binding, write_project_input, _project_id
from ros_integration.save_strategy import prepare_saved_ros_output
from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile, save_profile_to_dict,
)
from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
from tests.test_agent_handoff_v2 import _canonical_payload, _write_project
from tests.test_ros_integration_frames_export import applied_cv_project
from tests.test_ros_save_strategy import ros_project


def _set_target(project, target):
    payload = json.loads(project.read_bytes())
    profile = get_default_save_profile()
    profile = replace(profile, project_target_by_mode={
        **profile.project_target_by_mode, "general": target,
    })
    payload["save_profile"] = {**save_profile_to_dict(profile), "target_id": target}
    project.write_text(json.dumps(payload), encoding="utf-8")
    assert not profile.result_project.agent_documents.enabled


def _binding(project):
    write_project_input(project, topic_input("/cell/camera", "reliable"), expected_project_id=_project_id(project), domain_id=187,
                        image_topic="/cell/masks", result_topic="/cell/geometry",
                        output_qos="sensor_data")
    return read_project_binding(project)


def _publish_result_manifest_binding(project):
    # The standalone CV fixture has no Selector persistence step. Publish that
    # owner's artifact-root binding before asking the full Handoff to consume it.
    from project_core.storage import ArtifactStore
    from screen_selector.cv.result_store.contracts import ResultManifest
    payload = json.loads(project.read_bytes())
    path = project.parent / payload["cv_result_manifest_path"]
    store = ArtifactStore(project.parent / payload["artifact_root"])
    manifest = ResultManifest.from_dict(json.loads(path.read_bytes()))
    manifest.metadata["artifact_root"] = payload["artifact_root"]
    store.write_manifest(path.name, manifest.to_dict(),
                         expected_current_digest=store.current_digest(path.relative_to(store.root_dir).as_posix()))


def _assert_delivery(project, workspace, binding, projection, store):
    preparation = prepare_agent_handoff(
        workspace=workspace, canonical_project_path=project,
        adapter_profile_id="codex_cli_managed", objective="Implement the saved project",
        projection_strategy_id=projection, control_store=store,
    )
    transport, _, startup = load_and_validate_delivery_bundle(
        transport_path=preparation.bundle.transport_path, workspace=workspace,
    )
    rows = [row for row in transport["resources"] if row["semantic_role"] == PROGRAM_CONTRACT_ROLE]
    assert len(rows) == 1
    row = rows[0]
    frozen = preparation.bundle.root / row["path_ref"]
    assert row["necessity"] == "required" and row["availability"] == "startup"
    assert frozen in startup
    assert json.loads(frozen.read_bytes()) == binding
    assert set(binding) == {"schema", "project_id", "input", "input_sha256", "domain_id", "program", "binding_sha256"}
    from ide_interaction.codex_context import build_codex_file_context
    context = build_codex_file_context(preparation, workspace)
    assert frozen.relative_to(workspace).as_posix() in context.initial_file_refs
    assert PROGRAM_CONTRACT_ROLE in context.prompt
    return preparation


@pytest.mark.parametrize("projection", ["indexed_bundle", "minimal_contract", "contextual_resources"])
def test_generic_default_archive_disabled_still_delivers_full_ros_binding(tmp_path, projection):
    project = _write_project(tmp_path, _canonical_payload())
    _set_target(project, "internal")
    preparation = _assert_delivery(project, tmp_path, _binding(project), projection,
                                   ControlStore(tmp_path / "control.sqlite3"))
    assert not preparation.bundle.resource_paths("agent_document_projection")
    assert not preparation.bundle.resource_paths("agent_document_source_archive")
    assert preparation.intent.task.target["target_id"] == "generic"


@pytest.mark.parametrize("projection", ["indexed_bundle", "minimal_contract", "contextual_resources", "simplified_documents"])
def test_ros_target_delivers_binding_even_when_optional_archive_is_disabled(ros_project, tmp_path, projection):
    paths, _, _ = ros_project
    project = paths.source_project_path
    _publish_result_manifest_binding(project)
    _set_target(project, "ros2")
    binding = _binding(project)
    build_cv_project_delivery(project)
    prepare_saved_ros_output(project)
    preparation = _assert_delivery(project, paths.result_root, binding, projection,
                                   ControlStore(tmp_path / "control.sqlite3"))
    assert preparation.intent.task.target["target_id"] == "ros2"


def test_snapshot_accepts_first_save_and_second_save_before_ros_output_rebuild(ros_project):
    paths, _, _ = ros_project
    project = paths.source_project_path
    _publish_result_manifest_binding(project)
    _set_target(project, "ros2")
    binding = _binding(project)
    build_cv_project_delivery(project)
    first = ensure_current_generation(project)
    prepare_saved_ros_output(project)
    # A new canonical save precedes rebuilding the derived ROS output. The old
    # inventory is necessarily stale at this intermediate publication boundary.
    payload = json.loads(project.read_bytes())
    payload["project_info"]["name"] = "second-save"
    project.write_text(json.dumps(payload), encoding="utf-8")
    build_cv_project_delivery(project)
    second = ensure_current_generation(project)
    assert second.manifest_sha256_bytes != first.manifest_sha256_bytes
    resource = next(row for row in second.manifest.resources if row.semantic_role == PROGRAM_CONTRACT_ROLE)
    assert json.loads((second.root / resource.object_ref).read_bytes()) == binding
    prepare_saved_ros_output(project)
    assert ensure_current_generation(project).manifest_sha256_bytes == second.manifest_sha256_bytes
