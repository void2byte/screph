from __future__ import annotations

import hashlib
import json
from pathlib import Path
import uuid

import pytest
from jsonschema import Draft202012Validator

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.adapters.profiles import production_profiles
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from screen_selector.cv.delivery_contracts import CVDeliveryProfile
from screen_selector.selector.persistence.agent_document_adapter import (
    ensure_agent_document_projection, load_agent_document_projection,
)
from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery


def _bridge_result(bundle, workspace):
    from test_handoff_readable_consumers import _node, BRIDGE

    transport = bundle.transport
    request = workspace / "codex_artifacts/requests/cv-probe.json"
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text("{}", encoding="utf-8")
    metadata = {key: transport[key] for key in (
        "delivery_id", "task_id", "task_sha256_bytes", "generation_id", "manifest_sha256_bytes",
    )}
    metadata.update(
        workspace=str(workspace), request_path=str(request), bundle_path=str(bundle.transport_path),
        adapter_profile_id=transport["adapter_profile"]["id"],
        adapter_profile_version=transport["adapter_profile"]["version"],
        maximum_state=transport["adapter_profile"]["maximum_state"],
        projection_strategy_id=transport["projection_strategy"]["id"],
        projection_strategy_version=transport["projection_strategy"]["version"], attachments=[],
    )
    for ref in transport["startup_attachment_refs"]:
        path = bundle.root / ref
        raw = path.read_bytes()
        metadata["attachments"].append(dict(path=str(path), resource_id=ref, size_bytes=len(raw),
                                            sha256=hashlib.sha256(raw).hexdigest()))
    return _node("""
const fs = require('fs'); const p = JSON.parse(fs.readFileSync(0, 'utf8'));
const Module = require('module'); const original = Module._load;
Module._load = function(id, ...args) {
  if (id === 'vscode') return { window: {createOutputChannel: () => ({appendLine(){}})}, workspace: {workspaceFolders: [{uri: {fsPath: p.handoff.workspace}}]} };
  return original.call(this, id, ...args);
};
require(p.module).validateAgentHandoffV2Bundle(p.handoff).then(
  () => console.log(JSON.stringify({valid: true})),
  (error) => console.log(JSON.stringify({valid: false, message: String(error)})),
);
""", {"module": str(BRIDGE / "extension.js"), "handoff": metadata})


def _project(tmp_path, monkeypatch, *, archive_json=False):
    from screen_selector.cv.code_export import capture_subject

    subject = capture_subject(
        "method:camera", {"run_kind": "single_method", "method_key": "AdaptiveThreshold",
                          "single_method_params": {"block_size": 9, "c_value": 0}},
        source_binding={"source_ref": "camera.png", "source_revision": 1,
                        "context_revision": 1, "shape": [48, 64, 3], "dtype": "uint8",
                        "color_order": "BGR", "roi": [0, 0, 64, 48]},
    )
    # Subject capture is independently exercised by the CV owner's tests. This
    # boundary still uses the real source emitter, immutable producer and loader.
    monkeypatch.setattr(
        "screen_selector.cv.code_export.project_subjects.capture_project_subjects",
        lambda *args, **kwargs: (subject,),
    )
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "cv-handoff",
                         "version": "1.0.0", "annotation_timestamp": "2026-09-08T00:00:00Z"},
        "artifact_root": "cv-handoff_artifacts",
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left"},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []},
                                "locked_objects": []},
        "canvas_layer_state": {"layers": [
            {"id": layer, "visible": True, "opacity": 1.0}
            for layer in ("base", "cv", "annotations", "features", "agent", "measurements")
        ]},
        "gui_elements": [], "image_features": [], "markup_groups": [], "edges": [],
        "cv_delivery": CVDeliveryProfile("code").to_dict(),
        "save_profile": {"result_project": {"agent_documents": {
            "enabled": False, "use_for_agent_handoff": True,
            "archive_referenced_json": archive_json,
        }}},
    }
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path, build_cv_project_delivery(path)


def test_code_archive_is_mandatory_typed_and_preserves_exact_source_bytes(tmp_path, monkeypatch):
    project, delivery = _project(tmp_path, monkeypatch)
    loaded = ensure_agent_document_projection(project)
    assert loaded is not None and loaded.profile["enabled"] is False
    assert loaded.context["cv_delivery"]["mode"] == "code"
    assert loaded.manifest["archive_policy"]["cv_code_exact_bytes"] is True
    assert loaded.manifest["archive_policy"]["referenced_json_exact_bytes"] is False
    sources = [item for item in loaded.archived_sources if item.required_for_cv_code]
    by_original_ref = {ref: item for item in sources for ref in item.original_refs}
    assert len(by_original_ref) == len(delivery.files) + 1
    for source in delivery.files:
        archived = by_original_ref[source.source_ref]
        assert archived.data == source.source.read_bytes()
        assert archived.media_type == source.media_type
        assert archived.sha256_bytes == "sha256:" + source.sha256
        if source.media_type == "text/x-python":
            assert archived.path.suffix == ".py"
            assert archived.data.startswith(source.source.read_bytes()[:40])
    for kind, value in (("archive", loaded.manifest), ("projection", loaded.context)):
        schema = json.loads(Path(f"schemas/screph-agent-document-{kind}-2.0.0.schema.json").read_text())
        Draft202012Validator(schema).validate(value)
    preparation = prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="generic_manual_bundle", objective="Use supplied code",
        control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    assert preparation.projection_strategy_id == "indexed_bundle"
    assert not preparation.bundle.resource_paths("agent_document_projection")
    python_source = next(item for item in sources if item.media_type == "text/x-python")
    python_source.path.write_bytes(python_source.data + b"# changed\n")
    with pytest.raises(ValueError, match="size|digest"):
        load_agent_document_projection(project)


@pytest.mark.parametrize("strategy", ["indexed_bundle", "minimal_contract", "contextual_resources", "simplified_documents"])
def test_every_strategy_delivers_required_sources_on_demand_with_direct_navigation(tmp_path, monkeypatch, strategy):
    project, delivery = _project(tmp_path, monkeypatch)
    preparation = prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge", projection_strategy_id=strategy,
        objective="Integrate the configured CV method", control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    bundle = preparation.bundle
    code_entries = [item for item in bundle.transport["resources"] if item["semantic_role"] == "cv_method_code"]
    assert len(code_entries) == sum(item.media_type == "text/x-python" for item in delivery.files)
    assert all(item["necessity"] == "required" and item["availability"] == "on_demand" for item in code_entries)
    assert all(Path(item["path_ref"]).suffix == ".py" for item in code_entries)
    assert len(bundle.resource_paths("cv_code_delivery_index")) == 1
    assert bundle.resource_paths("cv_code_delivery_index")[0] in bundle.attachment_paths
    assert "не восстанавливай" in preparation.composer_message
    navigation = bundle.resource_paths("project_navigation")[0].read_text(encoding="utf-8")
    for source in delivery.files:
        assert source.target_ref in navigation
    original_digests = {item.sha256 for item in delivery.files if item.media_type == "text/x-python"}
    assert {hashlib.sha256(path.read_bytes()).hexdigest() for path in bundle.resource_paths("cv_method_code")} == original_digests
    result = _bridge_result(bundle, tmp_path)
    assert result["valid"], result
    # Even a well-formed transport with the complete Python source inventory
    # deliberately removed must fail; optional source summaries cannot repair it.
    transport = bundle.transport
    transport["resources"] = [item for item in transport["resources"] if item not in code_entries]
    bundle.transport_path.write_text(json.dumps(transport), encoding="utf-8")
    with pytest.raises(InvalidContractError, match="every frozen source"):
        load_and_validate_delivery_bundle(transport_path=bundle.transport_path, workspace=tmp_path)
    result = _bridge_result(bundle, tmp_path)
    assert not result["valid"] and "CV delivery" in result["message"], result


@pytest.mark.parametrize("profile_id", [item.profile_id for item in production_profiles()])
def test_every_production_adapter_keeps_the_cv_source_inventory(tmp_path, monkeypatch, profile_id):
    project, delivery = _project(tmp_path, monkeypatch)
    preparation = prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id=profile_id, projection_strategy_id="indexed_bundle",
        required_to_prepare=(),  # Trae supplies a validated path, with no attachment claim.
        objective="Use supplied CV code", control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    assert preparation.bundle.resource_paths("cv_method_code")
    assert preparation.bundle.resource_paths("cv_code_manifest")
    assert preparation.bundle.resource_paths("cv_code_resource")
    assert len([item for item in preparation.published.manifest.resources
                if item.source_ref["entity_kind"] == "cv_code_file"]) == len(delivery.files)


def test_missing_cv_source_blocks_preparation_without_a_parameter_fallback(tmp_path, monkeypatch):
    project, delivery = _project(tmp_path, monkeypatch)
    delivery.files[0].source.unlink()
    with pytest.raises(ValueError, match="unavailable"):
        prepare_agent_handoff(
            workspace=tmp_path, canonical_project_path=project,
            adapter_profile_id="generic_manual_bundle", objective="Use supplied CV code",
            control_store=ControlStore(tmp_path / "handoff.sqlite3"),
        )


def test_variant_library_is_declared_json_and_code_mode_switch_prunes_only_old_archive_objects(tmp_path, monkeypatch):
    from screen_selector.selector.persistence.cv_variant_artifacts import (
        CV_VARIANT_LIBRARY_ARTIFACT_REF, CV_VARIANT_LIBRARY_PROJECT_FIELD,
    )
    from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator, WritePolicyViolation

    project, delivery = _project(tmp_path, monkeypatch, archive_json=True)
    payload = json.loads(project.read_bytes())
    library_path = project.parent / payload["artifact_root"] / CV_VARIANT_LIBRARY_ARTIFACT_REF
    library_path.parent.mkdir(parents=True, exist_ok=True)
    library_bytes = b'{"studies": [], "assets": {}}\n'
    library_path.write_bytes(library_bytes)
    payload[CV_VARIANT_LIBRARY_PROJECT_FIELD] = {
        "artifact_ref": CV_VARIANT_LIBRARY_ARTIFACT_REF,
        "content_hash": hashlib.sha256(library_bytes).hexdigest(),
    }
    payload["save_profile"]["result_project"]["agent_documents"]["enabled"] = True
    project.write_text(json.dumps(payload), encoding="utf-8")
    delivery = build_cv_project_delivery(project)
    archived = ensure_agent_document_projection(project)
    assert any("cv_variant_library" in source.roles and source.data == library_bytes
               for source in archived.archived_sources)
    old_code_paths = [source.path for source in archived.archived_sources if source.media_type == "text/x-python"]
    policy = WritePolicyEvaluator.from_payload(
        workspace_root=tmp_path,
        write_policy={"roots": ["workspace://"], "allow": ["**/*"], "deny": []},
    )
    for source in delivery.files:
        with pytest.raises(WritePolicyViolation, match="denied"):
            policy.assert_write_allowed(raw_path=source.source_ref, resolved_path=source.source)
    payload["cv_delivery"] = CVDeliveryProfile("parameters").to_dict()
    project.write_text(json.dumps(payload), encoding="utf-8")
    build_cv_project_delivery(project)
    current = ensure_agent_document_projection(project)
    assert not any(source.required_for_cv_code for source in current.archived_sources)
    assert all(not path.exists() for path in old_code_paths)
    assert all(source.source.exists() for source in delivery.files)
    library_path.write_bytes(library_bytes + b" ")
    with pytest.raises(ValueError, match="CV variant library digest"):
        load_agent_document_projection(project)
