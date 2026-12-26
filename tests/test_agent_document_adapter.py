from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import (
    load_and_validate_delivery_bundle,
)
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.write_policy import (
    WritePolicyEvaluator,
    WritePolicyViolation,
)
from project_core.serialization import canonical_json_bytes
from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile,
    normalize_save_profile,
    save_profile_to_dict,
)
from screen_selector.selector.persistence.agent_document_adapter import (
    AgentDocumentAdapterError,
    build_agent_document_projection,
    ensure_agent_document_projection,
    load_agent_document_projection,
)
from screen_selector.selector.persistence.project_artifact_storage_preparer import (
    ProjectArtifactStoragePreparer,
)


def _profile(*, enabled: bool = True, use_for_handoff: bool = True):
    payload = save_profile_to_dict(get_default_save_profile())
    payload["result_project"]["agent_documents"] = {
        **payload["result_project"]["agent_documents"],
        "enabled": enabled,
        "use_for_agent_handoff": use_for_handoff,
        "detail_level": "balanced",
        "include_capture_context": False,
        "include_ui_state": False,
        "include_diagnostics": False,
        "pretty_print": False,
    }
    return normalize_save_profile(payload)


def _canonical_payload(profile=None) -> dict:
    profile = profile or _profile()
    project_id = str(uuid.uuid4())
    return {
        "$schema": ("https://screph.local/schemas/screph-project-0.3.0.schema.json"),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": project_id,
            "name": "adapter-demo",
            "version": "1.0.0",
            "annotation_timestamp": "2026-08-05T00:00:00Z",
        },
        "artifact_root": "adapter-demo_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "source_images": [
            {
                "id": "source-1",
                "role": "primary",
                "ref": "context/base.png",
                "artifact_ref": "context/base.png",
                "mime": "image/png",
                "sha256": "a" * 64,
                "size_px": {"w": 1920, "h": 1080},
                "path": "C:/private/absolute/base.png",
                "is_primary": True,
            }
        ],
        "capture_context": {
            "debug_note": "capture detail " * 200,
        },
        "gui_elements": [
            {
                "id": "element-1",
                "name": "Submit",
                "element_type": "generic",
                "description_human": "Нажать кнопку отправки",
                "bounding_box": {"x1": 10, "y1": 20, "width": 100, "height": 30},
                "geometry": {
                    "schema_version": "screph.geometry.v1",
                    "type": "rect",
                    "space": "screenshot_raw_px",
                    "origin": "top_left",
                    "units": "px",
                    "bbox": {"x": 10, "y": 20, "w": 100, "h": 30},
                    "closed": True,
                    "geometry_revision": 0,
                    "source": {"revision": "source-1"},
                },
                "image_series": [
                    {
                        "annotation": "button crop",
                        "assets": [
                            {
                                "artifact_ref": "elements/element-1/crop.png",
                                "sha256": "b" * 64,
                                "kind": "crop",
                            }
                        ],
                    }
                ],
            }
        ],
        "image_features": [],
        "markup_groups": [
            {
                "id": "group-1",
                "name": "Form controls",
                "group_kind": "semantic",
                "members": [
                    {
                        "target_kind": "element",
                        "target_ref": "element-1",
                        "role": "primary",
                    }
                ],
            }
        ],
        "feature_matches": [],
        "edges": [
            {
                "id": "edge-1",
                "source": {"kind": "element", "id": "element-1"},
                "target": {"kind": "element", "id": "element-1"},
                "edge_type": "association",
                "description": "belongs to the same control group",
            }
        ],
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": name, "visible": True, "opacity": 1.0}
                for name in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "save_profile": save_profile_to_dict(profile),
        "cv_result_manifest_path": (
            "adapter-demo_artifacts/results/result_manifest.json"
        ),
        "metadata": {
            "adapter_test_details": {
                "status": "verbose",
                "checked": [f"artifact-{index}" for index in range(300)],
            }
        },
    }


def _write_project(tmp_path: Path, *, profile=None) -> tuple[Path, bytes, bytes]:
    payload = _canonical_payload(profile)
    artifact_root = tmp_path / payload["artifact_root"]
    manifest_path = artifact_root / "results" / "result_manifest.json"
    manifest_path.parent.mkdir(parents=True)
    # A handoff captures the whole saved run, so its files and digests are real.
    run_files = {
        "cv/run-1/config_snapshot.json": canonical_json_bytes(
            {"json_role": "cv_config_snapshot", "method_key": "template_match"}
        ),
        "cv/run-1/metrics.json": canonical_json_bytes(
            {"json_role": "cv_run_metrics"}
        ),
        "cv/run-1/mask.png": b"\x89PNG\r\n\x1a\nmask",
    }
    for artifact_ref, data in run_files.items():
        path = artifact_root / artifact_ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    manifest_payload = {
        "json_role": "cv_result_manifest",
        "schema_version_semver": "0.1.0",
        "schema_version": 3,
        "artifact_root": payload["artifact_root"],
        "selections": [
            {"selection_id": "selection-1", "source_kind": "element_region"}
        ],
        "cv_runs": [
            {
                "run_id": "run-1",
                "selection_id": "selection-1",
                "run_kind": "single_method",
                "method_key": "template_match",
                "status": "completed",
                "config_snapshot_ref": "cv/run-1/config_snapshot.json",
                "metrics_ref": "cv/run-1/metrics.json",
                "outputs": {
                    "assets": [
                        {
                            "artifact_ref": "cv/run-1/mask.png",
                            "sha256": hashlib.sha256(
                                run_files["cv/run-1/mask.png"]
                            ).hexdigest(),
                            "kind": "mask",
                        }
                    ]
                },
            }
        ],
        "metadata": {"producer": "test"},
    }
    manifest_bytes = canonical_json_bytes(manifest_payload)
    manifest_path.write_bytes(manifest_bytes)
    project = tmp_path / "project.json"
    canonical_bytes = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
    project.write_bytes(canonical_bytes)
    return project, canonical_bytes, manifest_bytes


def test_projection_tracks_sidecar_revision_and_preserves_pointer_on_failure(
    tmp_path, monkeypatch
):
    from screen_selector.selector.persistence.agent_documents import builder as adapter

    project, _, _ = _write_project(tmp_path)
    first = ensure_agent_document_projection(project)
    sidecar = tmp_path / "adapter-demo_artifacts/results/result_manifest.json"
    payload = json.loads(sidecar.read_bytes())
    payload["metadata"]["revision"] = 2
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    second = ensure_agent_document_projection(project)
    assert first.context["projection_id"] != second.context["projection_id"]
    assert any(item.data == sidecar.read_bytes() for item in second.archived_sources)
    pointer = second.manifest_path.parent.parent.parent / "current.json"
    previous = pointer.read_bytes()
    payload["metadata"]["revision"] = 3
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    original = adapter._atomic_write

    def fail_pointer(path, data):
        if path == pointer:
            raise PermissionError("publication interrupted")
        return original(path, data)

    with monkeypatch.context() as patcher:
        patcher.setattr(adapter, "_atomic_write", fail_pointer)
        with pytest.raises(PermissionError):
            ensure_agent_document_projection(project)
    assert pointer.read_bytes() == previous
    third = ensure_agent_document_projection(project)
    assert third.context["projection_id"] != second.context["projection_id"]
    assert (
        ensure_agent_document_projection(project).context_bytes == third.context_bytes
    )


def test_generation_directory_publication_retries_transient_windows_denial(
    tmp_path, monkeypatch
):
    from screen_selector.selector.persistence.agent_documents import builder as adapter

    project, _, _ = _write_project(tmp_path)
    pointer = tmp_path / "adapter-demo_artifacts/agent_documents/v2/current.json"
    rename = adapter.os.rename
    attempts = 0

    def deny_twice(source, destination):
        nonlocal attempts
        if not Path(source).name.startswith(".g-"):
            return rename(source, destination)
        attempts += 1
        if attempts <= 2:
            assert not pointer.exists()
            error = PermissionError("temporary directory is busy")
            error.winerror = 5
            raise error
        return rename(source, destination)

    monkeypatch.setattr(adapter.os, "rename", deny_twice)
    monkeypatch.setattr(adapter.time, "sleep", lambda _: None)
    result = build_agent_document_projection(project, _profile().result_project.agent_documents)

    assert attempts == 3
    assert pointer.exists()
    assert result.context_path is not None
    assert load_agent_document_projection(project).context_bytes == result.context_path.read_bytes()


@pytest.mark.parametrize("changed_path", ["source", "destination"])
def test_generation_directory_retry_rejects_changed_path_and_preserves_pointer(
    tmp_path, monkeypatch, changed_path
):
    from project_core.safe_fs import PinnedDirectoryError
    from screen_selector.selector.persistence.agent_documents import builder as adapter

    project, _, _ = _write_project(tmp_path)
    profile = _profile().result_project.agent_documents
    build_agent_document_projection(project, profile)
    pointer = tmp_path / "adapter-demo_artifacts/agent_documents/v2/current.json"
    previous = pointer.read_bytes()
    sidecar = tmp_path / "adapter-demo_artifacts/results/result_manifest.json"
    payload = json.loads(sidecar.read_bytes())
    payload["metadata"]["revision"] = 2
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    rename = adapter.os.rename
    destination_path = None

    def change_path(source, destination):
        nonlocal destination_path
        if not Path(source).name.startswith(".g-"):
            return rename(source, destination)
        destination_path = Path(destination)
        if changed_path == "source":
            moved = Path(source).with_name(".foreign-generation")
            rename(source, moved)
            Path(source).mkdir()
        else:
            Path(destination).mkdir()
            (Path(destination) / "foreign.txt").write_text("foreign", encoding="utf-8")
        error = PermissionError("temporary directory is busy")
        error.winerror = 32
        raise error

    monkeypatch.setattr(adapter.os, "rename", change_path)
    monkeypatch.setattr(adapter.time, "sleep", lambda _: None)
    with pytest.raises(PinnedDirectoryError, match="changed while waiting"):
        build_agent_document_projection(project, profile)

    assert pointer.read_bytes() == previous
    if changed_path == "destination":
        assert destination_path is not None
        assert (destination_path / "foreign.txt").read_text(encoding="utf-8") == "foreign"


def test_post_save_adapter_archives_exact_sources_and_builds_compact_projection(
    tmp_path,
):
    profile = _profile()
    project, canonical_bytes, manifest_bytes = _write_project(
        tmp_path,
        profile=profile,
    )

    result = build_agent_document_projection(
        project,
        profile.result_project.agent_documents,
    )
    loaded = load_agent_document_projection(project)

    projection_schema = json.loads(
        Path("schemas/screph-agent-document-projection-2.0.0.schema.json").read_text(
            encoding="utf-8"
        )
    )
    archive_schema = json.loads(
        Path("schemas/screph-agent-document-archive-2.0.0.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(
        projection_schema,
        format_checker=FormatChecker(),
    ).validate(loaded.context)
    Draft202012Validator(
        archive_schema,
        format_checker=FormatChecker(),
    ).validate(loaded.manifest)

    assert project.read_bytes() == canonical_bytes
    assert result.enabled is True
    assert result.source_document_count == 2
    assert result.context_size_bytes < len(canonical_bytes)
    assert loaded.manifest["metrics"]["canonical_size_bytes"] == len(canonical_bytes)
    assert loaded.manifest["metrics"]["agent_context_size_bytes"] == len(
        loaded.context_bytes
    )
    assert loaded.manifest["metrics"]["canonical_reduction_bytes"] > 0
    assert loaded.context["json_role"] == "agent_document_projection"
    assert "capture" not in loaded.context
    assert "editor_state" not in loaded.context
    assert "diagnostics" not in loaded.context
    assert loaded.context["entities"]["elements"][0]["description_human"] == (
        "Нажать кнопку отправки"
    )
    assert loaded.context["entities"]["groups"][0]["group_kind"] == "semantic"
    assert loaded.context["entities"]["groups"][0]["members"][0] == {
        "role": "primary",
        "target_kind": "element",
        "target_ref": "element-1",
    }
    assert loaded.context["entities"]["relations"][0]["edge_type"] == ("association")
    assert len(loaded.context["resources"]) == 3
    serialized_context = loaded.context_bytes.decode("utf-8")
    assert "C:/private/absolute/base.png" not in serialized_context

    sources = loaded.manifest["source_documents"]
    archived = {
        tuple(item["roles"]): (tmp_path / item["archive_ref"]).read_bytes()
        for item in sources
    }
    assert archived[("canonical_project",)] == canonical_bytes
    assert archived[("cv_result_manifest",)] == manifest_bytes
    for item in sources:
        data = (tmp_path / item["archive_ref"]).read_bytes()
        assert item["sha256_bytes"] == ("sha256:" + hashlib.sha256(data).hexdigest())


def test_dataset_relation_remains_a_logical_endpoint_in_compact_projection(tmp_path, monkeypatch):
    from copy import deepcopy
    from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT, DATASET_MODEL_RELATION_FORMAT

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    profile = _profile()
    project, _canonical, _manifest = _write_project(tmp_path, profile=profile)
    payload = json.loads(project.read_bytes())
    second = deepcopy(payload["gui_elements"][0])
    second["id"] = "element-2"
    second["uuid_val"] = str(uuid.uuid4())
    payload["gui_elements"].append(second)
    binding = {"format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:demo",
        "task_ref": "classification.single_label.v1", "name": "Demo"}
    second["properties"] = {"learning_dataset": binding}
    relation = payload["edges"][0]
    relation["edge_type"] = "dataset_model"
    relation["target"] = {"kind": "dataset_model", "id": binding["dataset_id"]}
    relation["properties"] = {"dataset_model": {
        "format": DATASET_MODEL_RELATION_FORMAT, "model_selection": "active_for_dataset",
        "endpoints": {"target": binding},
        "canvas_anchors": {"target": {"kind": "element", "id": "element-2"}},
    }}
    project.write_text(json.dumps(payload), encoding="utf-8")
    build_agent_document_projection(project, profile.result_project.agent_documents)
    projected = load_agent_document_projection(project).context["entities"]["relations"][0]
    assert projected["target"] == {"kind": "dataset_model", "id": "dataset:demo", "dataset_id": "dataset:demo",
        "task_ref": "classification.single_label.v1", "name": "Demo", "model_selection": "active_for_dataset"}
    assert projected["canvas_anchors"]["target"] == {"kind": "element", "id": "element-2"}
    prepared = prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge", objective="Use the future model of the linked dataset.",
        control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    paths = prepared.bundle.resource_paths("dataset_model_relation_index")
    assert len(paths) == 1 and paths[0] in prepared.bundle.attachment_paths
    assert json.loads(paths[0].read_bytes())["relations"][0]["target"]["resolution"] == {"status": "awaiting_training"}
    load_and_validate_delivery_bundle(transport_path=prepared.bundle.transport_path,
        workspace=tmp_path, expected_task=prepared.intent.task)


def test_enabled_projection_is_used_as_small_startup_handoff(tmp_path):
    profile = _profile(use_for_handoff=True)
    project, _, manifest_bytes = _write_project(tmp_path, profile=profile)
    build_agent_document_projection(project, profile.result_project.agent_documents)

    preparation = prepare_agent_handoff(
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Build the automation.",
        control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )

    assert preparation.projection_strategy_id == "simplified_documents"
    attachment_names = {path.name for path in preparation.bundle.attachment_paths}
    assert {"task.json", "transport.json"}.issubset(attachment_names)
    assert "canonical.json" not in attachment_names
    assert "agent_index.json" not in attachment_names
    assert "generation_manifest.json" not in attachment_names
    projections = preparation.bundle.resource_paths("agent_document_projection")
    assert len(projections) == 1
    assert projections[0] in preparation.bundle.attachment_paths
    archived_sources = preparation.bundle.resource_paths(
        "agent_document_source_archive"
    )
    assert len(archived_sources) == 1
    # The archive ref resolves to the original file, which the CV delivery attaches
    # under its own ref: the archive itself stays on demand.
    archive_entries = [
        item
        for item in preparation.bundle.transport["resources"]
        if item["semantic_role"] == "agent_document_source_archive"
    ]
    assert [item["availability"] for item in archive_entries] == ["on_demand"]
    assert archive_entries[0]["path_ref"] not in (
        preparation.bundle.transport["startup_attachment_refs"]
    )
    assert archived_sources[0].read_bytes() == manifest_bytes
    assert preparation.bundle.resource_paths("agent_document_archive_manifest")
    assert preparation.bundle.canonical_path.exists()
    assert preparation.bundle.agent_index_path.exists()
    transport, task, startup = load_and_validate_delivery_bundle(
        transport_path=preparation.bundle.transport_path,
        workspace=tmp_path,
        expected_task=preparation.intent.task,
    )
    assert task == preparation.intent.task
    assert tuple(startup) == preparation.bundle.attachment_paths
    assert transport["projection_strategy"]["id"] == "simplified_documents"
    policy = WritePolicyEvaluator.from_payload(
        workspace_root=tmp_path,
        write_policy=task.write_policy,
    )
    document = tmp_path / "adapter-demo_artifacts" / "agent_documents" / "note.md"
    with pytest.raises(WritePolicyViolation, match="protected by the host"):
        policy.assert_write_allowed(
            raw_path=document.relative_to(tmp_path).as_posix(),
            resolved_path=document,
        )


def test_corrupted_current_projection_is_not_silently_rebuilt(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)
    result = build_agent_document_projection(
        project, profile.result_project.agent_documents
    )
    assert result.context_path is not None
    result.context_path.write_text("{}", encoding="utf-8")

    with pytest.raises(AgentDocumentAdapterError, match="size changed"):
        ensure_agent_document_projection(project)


def test_missing_projection_is_built_on_first_handoff_boundary(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)

    loaded = ensure_agent_document_projection(project)

    assert loaded is not None
    assert loaded.context_path.exists()
    assert loaded.manifest_path.exists()


def test_missing_archived_source_is_not_silently_rebuilt(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)
    build_agent_document_projection(project, profile.result_project.agent_documents)
    loaded = load_agent_document_projection(project)
    archived_source = loaded.archived_sources[-1].path
    archived_source.unlink()

    with pytest.raises(AgentDocumentAdapterError, match="archive"):
        ensure_agent_document_projection(project)

    assert not archived_source.exists()


def test_projection_can_be_built_without_overriding_normal_handoff(tmp_path):
    profile = _profile(use_for_handoff=False)
    project, _, _ = _write_project(tmp_path, profile=profile)
    build_agent_document_projection(project, profile.result_project.agent_documents)

    preparation = prepare_agent_handoff(
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Build the automation.",
        control_store=ControlStore(tmp_path / "normal-handoff.sqlite3"),
    )

    assert preparation.projection_strategy_id == "indexed_bundle"
    assert not preparation.bundle.resource_paths("agent_document_projection")
    assert preparation.bundle.canonical_path in preparation.bundle.attachment_paths


def test_rebuild_prunes_unreferenced_content_addressed_objects(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)
    result = build_agent_document_projection(
        project, profile.result_project.agent_documents
    )
    assert result.projection_root is not None
    stale_digest = "f" * 64
    stale = (
        result.projection_root / "archive" / "sha256" / "ff" / f"{stale_digest}.json"
    )
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("{}", encoding="utf-8")

    build_agent_document_projection(project, profile.result_project.agent_documents)

    assert not stale.exists()


def test_disabled_profile_removes_current_projection_but_keeps_archive(tmp_path):
    enabled = _profile()
    project, _, _ = _write_project(tmp_path, profile=enabled)
    result = build_agent_document_projection(
        project,
        enabled.result_project.agent_documents,
    )
    assert result.context_path is not None and result.context_path.exists()
    archive = result.projection_root / "archive"
    assert archive.exists()

    disabled = _profile(enabled=False)
    project.write_text(
        json.dumps(
            _canonical_payload(disabled),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    disabled_result = build_agent_document_projection(
        project,
        disabled.result_project.agent_documents,
    )

    assert disabled_result.enabled is False
    assert not (result.projection_root / "current.json").exists()
    assert archive.exists()


def test_agent_document_profile_rejects_ambiguous_scalar_types():
    payload = save_profile_to_dict(get_default_save_profile())
    payload["result_project"]["agent_documents"]["enabled"] = "false"
    with pytest.raises(ValueError, match="enabled must be a boolean"):
        normalize_save_profile(payload)

    payload = save_profile_to_dict(get_default_save_profile())
    payload["result_project"]["agent_documents"]["max_text_chars"] = "4000"
    with pytest.raises(ValueError, match="max_text_chars must be an integer"):
        normalize_save_profile(payload)


def test_selected_capture_fields_keep_paths_and_resource_catalog_stays_in_project(tmp_path):
    settings = save_profile_to_dict(_profile())
    settings["result_project"]["agent_documents"]["include_capture_context"] = True
    profile = normalize_save_profile(settings)
    project, _, _ = _write_project(tmp_path / "project", profile=profile)
    payload = json.loads(project.read_text(encoding="utf-8"))
    fields = {"path": str(tmp_path / "not-a-resource.png"), "profile": "/work/example",
              "direction": "C:/labels/direction", "directory": "/examples/one"}
    payload["capture_context"] = {"fields": [fields, {"path": str(project.parent / "local.png")}]}
    project.write_text(json.dumps(payload), encoding="utf-8")

    build_agent_document_projection(project, profile.result_project.agent_documents)
    loaded = load_agent_document_projection(project)
    assert loaded.context["capture"]["capture_context"] == payload["capture_context"]
    assert loaded.context["coverage"]["removed_absolute_paths"] == 0
    refs = {item["ref"] for item in loaded.context["resources"]}
    assert "local.png" in refs
    assert "not-a-resource.png" not in json.dumps(loaded.context["resources"])
    assert not (tmp_path / "not-a-resource.png").exists()


def test_source_image_refs_reject_absolute_and_parent_paths(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["source_images"][0]["artifact_ref"] = "C:/private/secret.png"
    payload["source_images"][0]["ref"] = "../outside.png"
    project.write_text(json.dumps(payload), encoding="utf-8")

    build_agent_document_projection(project, profile.result_project.agent_documents)
    loaded = load_agent_document_projection(project)

    source_image = loaded.context["source_images"][0]
    assert "artifact_ref" not in source_image
    assert "ref" not in source_image
    assert loaded.context["coverage"]["removed_absolute_paths"] >= 2


def test_unavailable_declared_json_fails_projection(tmp_path):
    profile = _profile()
    project, _, _ = _write_project(tmp_path, profile=profile)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["cv_result_manifest_path"] = "adapter-demo_artifacts/results/missing.json"
    project.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    with pytest.raises(
        AgentDocumentAdapterError,
        match="declared project document is unavailable",
    ):
        build_agent_document_projection(
            project,
            profile.result_project.agent_documents,
        )


def test_save_staging_preserves_archive_but_not_stale_current(tmp_path):
    project = tmp_path / "demo.json"
    project.write_text("{}", encoding="utf-8")
    active = tmp_path / "demo_artifacts"
    archive_object = (
        active
        / "agent_documents"
        / "v2"
        / "archive"
        / "sha256"
        / "aa"
        / ("a" * 64 + ".json")
    )
    archive_object.parent.mkdir(parents=True)
    archive_object.write_text("{}", encoding="utf-8")
    current = active / "agent_documents" / "v2" / "current"
    current.mkdir(parents=True)
    (current / "manifest.json").write_text("{}", encoding="utf-8")
    (active / "agent_documents" / "v2" / "current.json").write_text(
        "{}", encoding="utf-8"
    )

    storage = ProjectArtifactStoragePreparer.prepare_for_save(str(project))
    staging = Path(storage.staging_dir_path)
    try:
        assert (
            staging
            / "agent_documents"
            / "v2"
            / "archive"
            / "sha256"
            / "aa"
            / ("a" * 64 + ".json")
        ).read_text(encoding="utf-8") == "{}"
        assert not (staging / "agent_documents" / "v2" / "current").exists()
        assert not (staging / "agent_documents" / "v2" / "current.json").exists()
    finally:
        ProjectArtifactStoragePreparer.discard_prepared_storage(storage)
