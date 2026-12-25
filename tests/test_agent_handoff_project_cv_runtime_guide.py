from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
"""Public CV guidance reaches Code as an exact, publisher-owned resource."""

import ast
from dataclasses import fields
from hashlib import sha256
import inspect
import json
from pathlib import Path

import pytest

from automation_runtime import ProjectCVObservation, evaluate_project_cv
from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError, ResourceHashMismatchError
from ide_interaction.agent_handoff_v2 import project_cv_runtime_guide as guide
from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation, validate_published_generation


def _prepare(tmp_path, *, strategy="indexed_bundle", binding=True):
    from tests.test_automation_project_cv import _project
    project = _project(tmp_path, binding=binding)
    if strategy == "simplified_documents":
        payload = json.loads(project.read_bytes())
        payload["save_profile"] = {"result_project": {"agent_documents": {
            "enabled": True, "use_for_agent_handoff": True,
        }}}
        project.write_text(json.dumps(payload), encoding="utf-8")
    return prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="screph_code", projection_strategy_id=strategy,
        objective="Use the saved CV binding", control_store=ControlStore(tmp_path / "handoff.sqlite3"))


def _validate(preparation, workspace):
    return load_and_validate_delivery_bundle(transport_path=preparation.bundle.transport_path, workspace=workspace)


def _entry(bundle):
    return next(row for row in bundle.transport["resources"] if row["semantic_role"] == guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)


def test_delivered_signature_and_result_fields_follow_public_owner_contract():
    text = guide.render_project_cv_runtime_guide().decode("utf-8")
    signature = inspect.signature(evaluate_project_cv)
    block = text.split("```python\n", 1)[1].split("```", 1)[0]
    declaration = next(node for node in ast.parse(block).body if isinstance(node, ast.FunctionDef))
    args = [*declaration.args.args, *declaration.args.kwonlyargs]
    assert [arg.arg for arg in args] == list(signature.parameters)
    assert declaration.returns.id == "ProjectCVObservation"
    for arg, default in zip(declaration.args.kwonlyargs, declaration.args.kw_defaults):
        assert ast.literal_eval(default) == signature.parameters[arg.arg].default
    for field in fields(ProjectCVObservation):
        assert field.name in text
    from screen_selector.cv.methods.core.types import CVResultStatus
    assert all("`" + status.value + "`" in text for status in CVResultStatus)
    assert "observation.to_dict()" in text and "а не dict" in text
    assert "BGR" in text and "grayscale" in text and "image-file path" in text
    assert "CV child не обязан импортировать" in text
    assert "automation_runtime из PyPI" in text and "не придумывай exact numpy/opencv pins" in text
    assert "source_regions" in text and "cv_output_payload" in text and "screenshot_raw_px" in text
    assert "origin=ocr_line" in text and "origin=ocr_word" in text
    assert "score=confidence/100" in text and "page_num/block_num/par_num/line_num" in text
    assert "python_executable" in text and "allow_custom_execution=True" in text
    assert "observation.code_failures" in text and "step_id" in text
    assert "opencv_error_code" in text and "<cv-code>" in text
    assert "observation.values_present" in text and "observation.values" in text
    assert "values_projection.truncated" in text and "CVValuePayload.value" in text
    assert "NumPy arrays" in text and "null-placeholder" in text
    assert len(guide.render_project_cv_runtime_guide()) < 24_000


@pytest.mark.parametrize("strategy", ["indexed_bundle", "minimal_contract", "contextual_resources", "simplified_documents"])
def test_code_receives_exact_frozen_runtime_guide_and_navigation(tmp_path, strategy):
    preparation = _prepare(tmp_path, strategy=strategy)
    bundle = preparation.bundle
    paths = bundle.resource_paths(guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)
    assert len(paths) == 1 and paths[0] in bundle.attachment_paths
    assert paths[0].is_relative_to(tmp_path)
    raw = paths[0].read_bytes()
    assert raw == guide.render_project_cv_runtime_guide()
    descriptor = next(row for row in preparation.published.manifest.resources
                      if row.semantic_role == guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)
    entry = _entry(bundle)
    assert entry["resource_id"] == descriptor.resource_id
    assert entry["sha256_bytes"] == descriptor.sha256_bytes == "sha256:" + sha256(raw).hexdigest()
    assert entry["size_bytes"] == descriptor.size_bytes == len(raw)
    assert entry["media_type"] == "text/markdown"
    assert entry["availability"] == "startup" and entry["necessity"] == "required"
    assert (preparation.published.root / descriptor.object_ref).read_bytes() == raw
    navigation = bundle.resource_paths("project_navigation")[0].read_text(encoding="utf-8")
    assert "../" + entry["path_ref"] in navigation and entry["sha256_bytes"] in navigation
    assert guide.PROJECT_CV_RUNTIME_GUIDE_ROLE in preparation.composer_message
    assert "Host program" in preparation.composer_message
    _transport, _task, attachments = _validate(preparation, tmp_path)
    assert paths[0] in attachments


def test_guide_uses_canonical_binding_without_cv_code_delivery_mode(tmp_path):
    preparation = _prepare(tmp_path)
    assert not preparation.bundle.resource_paths("cv_code_delivery_index")
    assert preparation.bundle.resource_paths(guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)


def test_runtime_contract_is_delivered_alongside_exact_cv_code_inventory(tmp_path, monkeypatch):
    from tests.test_cv_code_document_delivery import _project as cv_code_project
    from tests.test_automation_project_cv import _project as bound_project
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    project, _delivery = cv_code_project(tmp_path, monkeypatch)
    fixture_root = tmp_path / "binding"
    fixture_root.mkdir()
    elements = json.loads(bound_project(fixture_root).read_bytes())["gui_elements"]
    payload = json.loads(project.read_bytes())
    payload["gui_elements"] = elements
    project.write_text(json.dumps(payload), encoding="utf-8")
    delivery = build_cv_project_delivery(project)
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Use saved CV",
        control_store=ControlStore(tmp_path / "handoff.sqlite3"))
    bundle = preparation.bundle
    assert bundle.resource_paths(guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)[0] in bundle.attachment_paths
    assert bundle.resource_paths("cv_code_delivery_index")[0] in bundle.attachment_paths
    assert bundle.resource_paths("cv_code_manifest") and bundle.resource_paths("cv_method_code")
    expected_sources = {item.sha256 for item in delivery.files if item.media_type == "text/x-python"}
    assert {sha256(path.read_bytes()).hexdigest() for path in bundle.resource_paths("cv_method_code")} == expected_sources
    _validate(preparation, tmp_path)


def test_nonbinding_project_does_not_gain_single_frame_guide(tmp_path):
    preparation = _prepare(tmp_path, binding=False)
    assert not preparation.bundle.resource_paths(guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)
    assert guide.PROJECT_CV_RUNTIME_GUIDE_ROLE not in preparation.composer_message
    _validate(preparation, tmp_path)


@pytest.mark.parametrize("fault", ["bytes", "bytes_and_transport", "omitted", "role", "resource_id", "media_type", "necessity", "availability"])
def test_consumers_reject_guide_tamper_or_descriptor_forgery(tmp_path, fault):
    preparation = _prepare(tmp_path)
    bundle, transport = preparation.bundle, preparation.bundle.transport
    entry = _entry(bundle)
    path = bundle.root / entry["path_ref"]
    if fault in {"bytes", "bytes_and_transport"}:
        raw = path.read_bytes().replace(b"BGR", b"RGB")
        path.write_bytes(raw)
        if fault == "bytes_and_transport":
            entry.update(sha256_bytes="sha256:" + sha256(raw).hexdigest(), size_bytes=len(raw))
    elif fault == "omitted":
        transport["resources"].remove(entry)
        transport["startup_attachment_refs"].remove(entry["path_ref"])
    elif fault == "role":
        entry["semantic_role"] = "project_note"
    elif fault == "resource_id":
        entry["resource_id"] = "res_" + "a" * 24
    elif fault == "media_type":
        entry["media_type"] = "text/plain"
    elif fault == "necessity":
        entry["necessity"] = "optional"
    else:
        entry["availability"] = "on_demand"
        transport["startup_attachment_refs"].remove(entry["path_ref"])
    bundle.transport_path.write_text(json.dumps(transport), encoding="utf-8")
    with pytest.raises((InvalidContractError, ResourceHashMismatchError)):
        _validate(preparation, tmp_path)


def test_new_guide_version_refreshes_generation_without_rewriting_old_bundle(tmp_path, monkeypatch):
    preparation = _prepare(tmp_path)
    old_path = preparation.bundle.resource_paths(guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)[0]
    old_bytes = old_path.read_bytes()
    monkeypatch.setattr(guide, "render_project_cv_runtime_guide", lambda: old_bytes + "\nНовая редакция контракта.\n".encode())
    current = ensure_current_generation(tmp_path / "project.json")
    assert current.manifest.generation_id != preparation.published.manifest.generation_id
    new_descriptor = next(row for row in current.manifest.resources if row.semantic_role == guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)
    assert new_descriptor.sha256_bytes != _entry(preparation.bundle)["sha256_bytes"]
    assert old_path.read_bytes() == old_bytes
    validate_published_generation(preparation.published)
    _validate(preparation, tmp_path)


def test_generation_cas_mutation_cannot_be_delivered_as_public_guide(tmp_path):
    preparation = _prepare(tmp_path)
    descriptor = next(row for row in preparation.published.manifest.resources
                      if row.semantic_role == guide.PROJECT_CV_RUNTIME_GUIDE_ROLE)
    path = preparation.published.root / descriptor.object_ref
    path.write_bytes(path.read_bytes().replace(b"BGR", b"RGB"))
    with pytest.raises(ResourceHashMismatchError):
        validate_published_generation(preparation.published)


def test_generated_guide_uses_existing_resource_size_limit(tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2.snapshot import publisher
    monkeypatch.setattr(publisher, "MAX_RESOURCE_BYTES", 10)
    with pytest.raises(InvalidContractError, match="generated resource exceeds"):
        _prepare(tmp_path)
