from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.codex_context import build_codex_file_context, code_project_overrides
from tests.test_agent_handoff_v2 import _write_project


@pytest.fixture
def preparation(tmp_path):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("GUIDE_BODY_SENTINEL " * 8000, encoding="utf-8")
    extra = DeliveryResource.from_bytes(
        data=b"SELECTED_DOCUMENT_BODY", semantic_role="selected_document",
        media_type="text/markdown", entity_kind="project", entity_id="test",
        original_name="selected.md", availability="startup", necessity="required")
    deferred = DeliveryResource.from_bytes(
        data=b"DEFERRED_SOURCE_BODY", semantic_role="project_source",
        media_type="text/plain", entity_kind="project", entity_id="test",
        original_name="source.py", availability="on_demand", necessity="required")
    return prepare_agent_handoff(workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="codex_cli_managed", objective="Implement the marked behavior.",
        guide_paths=(guide,), delivery_resources=(extra, deferred),
        control_store=ControlStore(tmp_path / "control.sqlite3"))


def test_prompt_contains_selected_file_references_without_loading_file_bodies(preparation, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Prompt rendering must not read file bodies")
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    context = build_codex_file_context(preparation, tmp_path)
    expected = (*preparation.bundle.authoring_guide_paths, preparation.bundle.canonical_path,
                *preparation.bundle.resource_paths("selected_document"))
    for path in expected:
        assert path.relative_to(tmp_path).as_posix() in context.initial_file_refs
    assert not any(name in context.prompt for name in (
        "GUIDE_BODY_SENTINEL", "SELECTED_DOCUMENT_BODY", "DEFERRED_SOURCE_BODY",
        "gui_elements", "generation_manifest.json", "agent_index.json"))
    for path in preparation.bundle.resource_paths("project_source"):
        assert path.relative_to(tmp_path).as_posix() not in context.initial_file_refs
    assert len(context.prompt.encode("utf-8")) < 6000
    assert context.evidence()["project_content_embedded"] is False
    assert "Workspace write policy:" in context.prompt


def test_selected_projection_replaces_initial_canonical_and_preserves_staged_selection(preparation, tmp_path):
    projection = preparation.bundle.root / "resources/projection.json"
    transport = {**preparation.bundle.transport, "resources": [
        *preparation.bundle.transport["resources"],
        {"path_ref": "resources/projection.json", "semantic_role": "agent_document_projection",
         "availability": "startup"},
    ]}
    bundle = replace(preparation.bundle, transport=transport)
    task = replace(preparation.intent.task, task_context={"description": "STAGED_BODY_SENTINEL"})
    selected = replace(preparation, projection_strategy_id="simplified_documents", bundle=bundle,
                       intent=SimpleNamespace(task=task))
    context = build_codex_file_context(selected, tmp_path)
    assert projection.relative_to(tmp_path).as_posix() in context.initial_file_refs
    assert preparation.bundle.canonical_path.relative_to(tmp_path).as_posix() not in context.initial_file_refs
    assert "staged selection/editor context" in context.prompt
    assert "STAGED_BODY_SENTINEL" not in context.prompt


def test_missing_selected_projection_does_not_fall_back_to_full_canonical(preparation, tmp_path):
    selected = replace(preparation, projection_strategy_id="simplified_documents")
    with pytest.raises(ValueError, match="Selected document projection is missing"):
        build_codex_file_context(selected, tmp_path)


def test_file_context_cannot_reference_another_workspace(preparation, tmp_path):
    with pytest.raises(ValueError):
        build_codex_file_context(preparation, tmp_path / "another-project")


def test_generated_project_boundary_is_scoped_to_its_own_marker(tmp_path):
    (tmp_path / ".screph-result.json").write_text("{}", encoding="utf-8")
    child = tmp_path / "ordinary-child"
    child.mkdir()
    assert code_project_overrides(tmp_path) == {"project_root_markers": [".screph-result.json", ".git"]}
    assert code_project_overrides(child) == {}
