from __future__ import annotations

from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy

import copy
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.service import (
    reconcile_incomplete_materializations,
)
from ide_interaction.agent_handoff_v2.adapters import (
    DeliveryResource,
    load_and_validate_delivery_bundle,
)
from ide_interaction.agent_handoff_v2.contracts import AgentTask, SelectionContext
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import (
    DuplicateSubmissionRiskError,
    InvalidContractError,
    ResourceHashMismatchError,
)
from ide_interaction.agent_handoff_v2.receipts import export_delivery_receipt
from ide_interaction.agent_handoff_v2.retention import (
    AgentHandoffRetentionManager,
    RetentionPolicy,
    retention_policy_from_settings,
)
from ide_interaction.agent_handoff_v2.targets import (
    generation_target_ids,
    selection_target_ids,
)
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator, WritePolicyViolation
from ide_interaction.agent_handoff_v2.snapshot import (
    ensure_current_generation,
    load_current_generation,
    publish_generation,
    validate_published_generation,
)


def _canonical_payload() -> dict:
    return {
        "$schema": ("https://screph.local/schemas/screph-project-0.3.0.schema.json"),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": "handoff-v2",
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
        },
        "artifact_root": "handoff-v2_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": [],
            },
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": "base", "visible": True, "opacity": 1.0},
                {"id": "cv", "visible": True, "opacity": 1.0},
                {
                    "id": "annotations",
                    "visible": True,
                    "opacity": 1.0,
                },
                {"id": "features", "visible": True, "opacity": 1.0},
                {"id": "agent", "visible": True, "opacity": 1.0},
                {
                    "id": "measurements",
                    "visible": True,
                    "opacity": 1.0,
                },
            ]
        },
        "gui_elements": [],
        "image_features": [],
        "markup_groups": [],
        "edges": [],
    }


def _write_project(tmp_path: Path, payload: dict | None = None) -> Path:
    project = tmp_path / "project.json"
    project.write_text(
        json.dumps(payload or _canonical_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    return project


def _schema(name: str) -> dict:
    return json.loads((Path("schemas") / name).read_text(encoding="utf-8"))


def _selection_context_payload() -> dict:
    return {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-agent-selection-context-3.0.0.schema.json"
        ),
        "json_role": "agent_selection_context",
        "schema_version": "3.0.0",
        "selection_id": "0" * 26,
        "project_id": str(uuid.uuid4()),
        "project_epoch": 1,
        "base_generation": {
            "generation_id": "1" * 26,
            "manifest_sha256_bytes": "sha256:" + "a" * 64,
        },
        "staged_not_canonical": True,
        "coordinate_contract": {
            "space": "canvas_px",
            "units": "px",
            "origin": "top_left",
        },
        "element": {
            "id": "element-1",
            "uuid": "",
            "name": "Button",
            "element_type": "button",
            "description_human": "Submit",
            "geometry": {
                "schema_version": "screph.geometry.v1", "type": "rect", "space": "canvas_px",
                "units": "px", "origin": "top_left", "closed": True,
                "bbox": {"x": 1.0, "y": 2.0, "w": 10.0, "h": 10.0},
                "geometry_revision": 0, "source": {"revision": ""},
            },
            "parent_id": "",
            "children_ids": [],
        },
        "visual_evidence": {
            "policy": "inspect_when_needed",
            "availability": "not_available",
            "resource_id": None,
            "sha256_bytes": None,
            "size_bytes": None,
            "reason": "", "source": {"source_ref": "", "frame_ref": "", "source_sha256": "", "pixel_input": {}},
            "roi_window_px": None, "mask_encoding": "alpha_geometry_v1",
        },
        "created_at": "2026-07-26T00:00:00Z",
    }


def test_readable_document_omits_nested_empty_values_without_losing_false_or_zero():
    from ide_interaction.agent_handoff_v2.readable_documents import render_json_markdown

    payload = {
        "null_field": None,
        "blank_field": " \n\t",
        "empty_array": [],
        "empty_object": {},
        "empty_branch": {"inner": [None, {}, ""]},
        "measurements": {"zero": 0, "disabled": False, "label": "Кнопка"},
        "items": [None, {"name": "Run", "unused": None}, [], False, 0],
        "annotation": "# Heading\n<script>alert(1)</script>\n[link](https://example.test)",
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    rendered = render_json_markdown(
        data,
        source_ref="canonical.json",
        title_key="canonical.json",
        max_bytes=16 * 1024 * 1024,
    )
    text = rendered.decode("utf-8")
    for omitted in (
        "null_field",
        "blank_field",
        "empty_array",
        "empty_object",
        "empty_branch",
        "unused",
    ):
        assert omitted not in text
    assert "**zero**: 0" in text
    assert "**disabled**: false" in text
    assert "**[1]**" in text and "**[3]**: false" in text and "**[4]**: 0" in text
    assert "Кнопка" in text
    assert "<script>" not in text and "\n# Heading" not in text
    assert "[canonical\\.json](../canonical.json)" in text
    assert hashlib.sha256(data).hexdigest() in text
    assert (
        render_json_markdown(
            data,
            source_ref="canonical.json",
            title_key="canonical.json",
            max_bytes=len(rendered),
        )
        == rendered
    )
    with pytest.raises(InvalidContractError, match="byte limit"):
        render_json_markdown(
            data,
            source_ref="canonical.json",
            title_key="canonical.json",
            max_bytes=len(rendered) - 1,
        )


@pytest.mark.parametrize("strategy", ["indexed_bundle", "simplified_documents"])
def test_readable_documents_follow_json_startup_policy_and_are_immutable(
    tmp_path,
    strategy,
):
    payload = _canonical_payload()
    if strategy == "simplified_documents":
        payload["save_profile"] = {
            "result_project": {
                "agent_documents": {
                    "enabled": True,
                    "use_for_agent_handoff": True,
                }
            },
        }
    project = _write_project(tmp_path, payload)
    source_bytes = project.read_bytes()
    resource = DeliveryResource.from_bytes(
        data=b'{"label":"source","empty":null,"items":[],"enabled":false}',
        semantic_role="project_notes",
        media_type="application/json",
        entity_kind="document",
        entity_id="notes",
        original_name="notes.json",
    )
    arguments = dict(
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="generic_manual_bundle",
        objective="Read the project",
        control_store=ControlStore(tmp_path / "readable.sqlite3"),
        delivery_resources=(resource,),
    )
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **arguments)
    bundle = preparation.bundle
    assert preparation.projection_strategy_id == strategy
    readable = bundle.resource_paths("human_readable_document")
    copies_by_digest = {
        next(
            line.split("`")[1]
            for line in path.read_text("utf-8").splitlines()
            if line.startswith("SHA-256")
        ): path
        for path in readable
    }
    canonical_copy = copies_by_digest[hashlib.sha256(source_bytes).hexdigest()]
    task_copy = copies_by_digest[
        hashlib.sha256(bundle.task_path.read_bytes()).hexdigest()
    ]
    assert task_copy not in bundle.attachment_paths
    assert bundle.resource_paths("project_navigation")[0] in bundle.attachment_paths
    assert canonical_copy not in bundle.attachment_paths
    for entry in bundle.transport["resources"]:
        if entry["media_type"] != "application/json":
            continue
        source = bundle.root / entry["path_ref"]
        markdown = copies_by_digest[hashlib.sha256(source.read_bytes()).hexdigest()]
        assert markdown not in bundle.attachment_paths
        assert hashlib.sha256(source.read_bytes()).hexdigest() in markdown.read_text(
            "utf-8"
        )
    assert project.read_bytes() == bundle.canonical_path.read_bytes() == source_bytes
    repeated = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **arguments)
    assert repeated.bundle.root == bundle.root
    assert repeated.bundle.transport == bundle.transport
    original_copy = canonical_copy.read_bytes()
    canonical_copy.write_bytes(b"X" + original_copy[1:])
    with pytest.raises(ResourceHashMismatchError):
        load_and_validate_delivery_bundle(
            transport_path=bundle.transport_path,
            workspace=tmp_path,
        )
    tampered = json.loads(bundle.transport_path.read_text("utf-8"))
    descriptor = next(
        entry
        for entry in tampered["resources"]
        if bundle.root / entry["path_ref"] == canonical_copy
    )
    descriptor["sha256_bytes"] = (
        "sha256:" + hashlib.sha256(canonical_copy.read_bytes()).hexdigest()
    )
    descriptor["size_bytes"] = canonical_copy.stat().st_size
    bundle.transport_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(InvalidContractError, match="differs from its JSON source"):
        load_and_validate_delivery_bundle(
            transport_path=bundle.transport_path,
            workspace=tmp_path,
        )


def test_selection_context_standalone_and_embedded_schema_do_not_drift():
    standalone = _schema("screph-agent-selection-context-3.0.0.schema.json")
    embedded = _schema("screph-agent-task-3.0.0.schema.json")["properties"][
        "task_context"
    ]["oneOf"][1]

    assert embedded == {
        key: standalone[key]
        for key in ("type", "additionalProperties", "required", "properties")
    }


def test_selection_context_enforces_utf8_and_collection_bounds():
    payload = _selection_context_payload()
    assert SelectionContext.from_dict(payload).element["id"] == "element-1"

    oversized_description = copy.deepcopy(payload)
    oversized_description["element"]["description_human"] = "я" * 8193
    with pytest.raises(InvalidContractError, match="description_human"):
        SelectionContext.from_dict(oversized_description)

    too_many_children = copy.deepcopy(payload)
    too_many_children["element"]["children_ids"] = [
        f"child-{index}" for index in range(257)
    ]
    with pytest.raises(InvalidContractError, match="bounded and unique"):
        SelectionContext.from_dict(too_many_children)


def test_projection_strategies_render_materially_distinct_agent_instructions(
    tmp_path,
):
    project = _write_project(tmp_path)
    published = ensure_current_generation(project)
    context_payload = _selection_context_payload()
    context_payload["project_id"] = published.manifest.project_id
    context_payload["base_generation"] = {
        "generation_id": published.manifest.generation_id,
        "manifest_sha256_bytes": published.manifest_sha256_bytes,
    }
    task_context = SelectionContext.from_dict(context_payload).to_dict()
    store = ControlStore(tmp_path / "strategy-prompts.sqlite3")
    preparations = {
        strategy_id: prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
            workspace=tmp_path,
            canonical_project_path=project,
            adapter_profile_id="codex_vscode_manual_bridge",
            objective="Implement the selected control.",
            control_store=store,
            projection_strategy_id=strategy_id,
            task_context=task_context,
        )
        for strategy_id in (
            "minimal_contract",
            "indexed_bundle",
            "contextual_resources",
        )
    }
    messages = {key: value.composer_message for key, value in preparations.items()}

    assert len(set(messages.values())) == 3
    assert "минимальная передача" in messages["minimal_contract"]
    assert "agent_index.json как карту" in messages["indexed_bundle"]
    assert "staged selection" in messages["contextual_resources"]
    assert context_payload["selection_id"] in messages["contextual_resources"]
    assert "визуальные выводы" in (messages["contextual_resources"])


def test_project_python_environment_contract_is_delivered_to_agent(tmp_path):
    project = _write_project(tmp_path)
    from screen_selector.selector.persistence.project_python_environment_adapter import (
        prepare_project_python_environment,
    )

    environment = prepare_project_python_environment(
        project_dir=tmp_path,
        workspace_root=tmp_path,
        project_name="handoff-v2",
        project_target="internal",
        profile={
            "enabled": True,
            "manager": "venv",
            "create_pyproject": True,
            "create_requirements": True,
            "sync_dependencies": False,
            "allow_network": False,
            "include_target_dependencies": False,
            "include_ml_dependencies": False,
            "setup_timeout_seconds": 120,
        },
        bootstrap_python=sys.executable,
        language_code="en_US",
    )
    assert environment.status == "prepared"

    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Continue the Python project.",
        control_store=ControlStore(tmp_path / "python-environment.sqlite3"),
        projection_strategy_id="contextual_resources",
    )

    paths = preparation.bundle.resource_paths("python_environment_contract")
    assert len(paths) == 1
    payload = json.loads(paths[0].read_text(encoding="utf-8"))
    assert payload["status"] == "prepared"
    assert payload["shared_store"]["mutable_by_agent"] is False
    assert "authoritative_file" in preparation.composer_message


def test_target_profile_write_policy_allows_real_project_scaffolding(tmp_path):
    project = _write_project(tmp_path)
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build a Python project.",
        control_store=ControlStore(tmp_path / "write-profile.sqlite3"),
    )
    evaluator = WritePolicyEvaluator.from_payload(
        workspace_root=tmp_path,
        write_policy=preparation.intent.task.write_policy,
    )

    for relative in (
        "main.py",
        "pyproject.toml",
        "requirements-dev.txt",
        "README.md",
        "assets/icon.png",
        "scripts/build.py",
    ):
        assert (
            evaluator.assert_write_allowed(
                raw_path=relative,
                resolved_path=tmp_path / relative,
            )
            == relative
        )


def test_agent_ide_target_catalog_exposes_production_manual_fallback():
    assert generation_target_ids() == (
        "codex_cli",
        "codex_vscode",
        "trae",
        "pearai",
        "codegen",
        "generic_manual",
    )
    assert selection_target_ids() == (
        "codex_cli",
        "codex_vscode",
        "trae",
        "pearai",
        "codegen",
        "generic_manual",
    )


def test_codex_native_delivery_claim_launch_and_truthful_receipt(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tests.test_codex_windows import Settings
    from llm.core.codex_routes import CodexRoute
    from ide_interaction import codex_session
    from ide_interaction import agent_handoff_v2
    from ide_interaction.codex_cli import CodexCLIInteraction
    from runtime.dependencies import codex

    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "codex-native.sqlite3")
    real_prepare = agent_handoff_v2.prepare_agent_handoff
    monkeypatch.setattr(
        agent_handoff_v2,
        "prepare_agent_handoff",
        lambda **kwargs: real_prepare(**kwargs, control_store=store),
    )
    monkeypatch.setattr(
        codex, "selected_executable", lambda settings: tmp_path / "codex.exe"
    )
    monkeypatch.setattr(codex, "probe", lambda path: codex.VERSION)
    (tmp_path / "codex.exe").touch()
    route = CodexRoute("chatgpt", tmp_path / "codex.exe", tmp_path / "codex-home",
                       SimpleNamespace(id="gpt-5.6-terra"), "fixture-account")
    monkeypatch.setattr(codex_session, "resolve_coding_route", lambda *_: route)
    from tests.test_codex_coding_session import coding_factory
    factory, log = coding_factory(tmp_path)
    settings = Settings()
    settings.set_setting("codex_agent.use_desktop_ui", False)
    adapter = CodexCLIInteraction(settings)
    path = adapter.send_generation_request(tmp_path, project, None, model="gpt-5.6-terra",
                                           session_options={"client_factory": factory})
    adapter.last_session.join(8)
    assert adapter.last_session.done
    payload = json.loads(path.read_text(encoding="utf-8"))
    snapshot = store.delivery_snapshot(payload["delivery_id"])
    assert snapshot["delivery"]["state"] == "terminal"
    messages = [json.loads(row) for row in log.read_text(encoding="utf-8").splitlines()]
    launches = [row for row in messages if row.get("method") == "turn/start"]
    prompt = launches[0]["params"]["input"][0]["text"]
    assert len(launches) == 1 and path.relative_to(tmp_path).as_posix() in prompt
    assert "Project data (JSON)" in prompt and "generation_manifest.json" not in prompt
    assert {"bundle_materialized", "turn_started", "turn_completed", "change_observed", "result_collected"} <= {item["kind"] for item in snapshot["evidence"]}
    with pytest.raises(DuplicateSubmissionRiskError):
        store.claim_delivery(payload["delivery_id"], lease_owner="repeat")


def test_generic_manual_adapter_is_idempotent_and_truthful(
    tmp_path,
    monkeypatch,
):
    from ide_interaction import agent_handoff_v2
    from ide_interaction.generic_manual import GenericManualInteraction

    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "generic-manual.sqlite3")
    real_prepare = agent_handoff_v2.prepare_agent_handoff

    def prepare_with_test_store(**kwargs):
        return real_prepare(**kwargs, control_store=store)

    monkeypatch.setattr(
        agent_handoff_v2,
        "prepare_agent_handoff",
        prepare_with_test_store,
    )
    adapter = GenericManualInteraction(settings_manager=None)
    first = adapter.send_generation_request(tmp_path, project, None)
    second = adapter.send_generation_request(tmp_path, project, None)

    assert first == second
    payload = json.loads(first.read_text(encoding="utf-8"))
    assert payload["json_role"] == "agent_manual_request"
    assert "submit manually" in payload["user_action"]
    assert "does not claim" in payload["user_action"]
    assert len(list(first.parent.glob("*.json"))) == 1
    snapshot = store.delivery_snapshot(payload["delivery_id"])
    assert snapshot["delivery"]["state"] == "materialized"
    assert snapshot["attempts"][0]["transport_request_id"] == (payload["delivery_id"])


def test_materialization_atomic_replace_retries_transient_windows_denial(
    tmp_path,
    monkeypatch,
):
    from ide_interaction.agent_handoff_v2.adapters import bundle_io

    source = tmp_path / "source.tmp"
    target = tmp_path / "target.json"
    source.write_text("ready", encoding="utf-8")
    real_replace = bundle_io.os.replace
    attempts = 0

    def transient_replace(raw_source, raw_target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("transient scanner lock")
        return real_replace(raw_source, raw_target)

    monkeypatch.setattr(bundle_io.os, "replace", transient_replace)
    monkeypatch.setattr(bundle_io.time, "sleep", lambda _delay: None)

    bundle_io._replace_with_bounded_retry(source, target)

    assert attempts == 3
    assert target.read_text(encoding="utf-8") == "ready"


def test_snapshot_atomic_replace_retries_transient_windows_denial(
    tmp_path,
    monkeypatch,
):
    from ide_interaction.agent_handoff_v2.snapshot import publisher

    source = tmp_path / "source.tmp"
    target = tmp_path / "target.json"
    source.write_text("ready", encoding="utf-8")
    real_replace = publisher.os.replace
    attempts = 0

    def transient_replace(raw_source, raw_target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("transient scanner lock")
        return real_replace(raw_source, raw_target)

    monkeypatch.setattr(publisher.os, "replace", transient_replace)
    monkeypatch.setattr(publisher.time, "sleep", lambda _delay: None)

    publisher._replace_with_bounded_retry(source, target)

    assert attempts == 3
    assert target.read_text(encoding="utf-8") == "ready"


def test_control_store_releases_scoped_sqlite_file_handles(tmp_path):
    database = tmp_path / "scoped-control.sqlite3"
    store = ControlStore(database)
    assert store.retention_inventory()["deliveries"] == ()

    moved = tmp_path / "moved-control.sqlite3"
    os.replace(database, moved)

    assert moved.is_file()
    assert not database.exists()


def _settle_delivery_for_retention(
    store: ControlStore,
    delivery_id: str,
) -> None:
    claimed = store.claim_delivery(delivery_id, lease_owner="retention-test")
    store.add_evidence(
        claimed=claimed,
        kind="transport_accepted",
        producer="retention-test",
        strength="transport",
        summary={"accepted": True},
    )
    store.complete_attempt(claimed, delivery_state="adapter_accepted")
    store.record_agent_result(
        delivery_id=delivery_id,
        completion_status="completed",
        result_observability="runtime",
        result={"workspace_changes": []},
    )


def test_retention_preview_and_cleanup_preserve_current_generation(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "retention.sqlite3")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Retention test.",
        control_store=store,
    )
    delivery_id = preparation.intent.delivery.delivery_id
    _settle_delivery_for_retention(store, delivery_id)
    future = datetime.now(UTC) + timedelta(days=90)
    manager = AgentHandoffRetentionManager(
        control_store=store,
        policy=RetentionPolicy(settled_age_days=30),
        receipt_root=tmp_path / "retention-receipts",
        now=lambda: future,
    )

    preview = manager.run(dry_run=True)

    assert preview.candidate_count >= 1
    assert preparation.bundle.root.is_dir()
    assert preparation.published.root.joinpath("current.json").is_file()
    assert store.delivery_snapshot(delivery_id)["delivery"]["state"] == "terminal"

    result = manager.run(dry_run=False)

    assert result.removed_delivery_rows == 1
    assert not preparation.bundle.root.exists()
    assert preparation.published.root.joinpath("current.json").is_file()
    assert preparation.published.generation_dir.is_dir()
    with pytest.raises(InvalidContractError, match="unknown delivery"):
        store.delivery_snapshot(delivery_id)
    assert list((tmp_path / "retention-receipts").rglob("*.json"))


def test_retention_never_removes_active_delivery_even_when_limits_expire(
    tmp_path,
):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "active-retention.sqlite3")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Active retention root.",
        control_store=store,
    )
    manager = AgentHandoffRetentionManager(
        control_store=store,
        policy=RetentionPolicy(
            settled_age_days=1,
            max_settled_deliveries_per_workspace=1,
            max_workspace_bytes=16 * 1024 * 1024,
            generation_age_days=1,
            max_generations_per_project=1,
        ),
        receipt_root=tmp_path / "active-receipts",
        now=lambda: datetime.now(UTC) + timedelta(days=365),
    )

    result = manager.run(dry_run=False)

    assert result.removed_delivery_rows == 0
    assert preparation.bundle.root.is_dir()
    assert result.protected_counts["active_delivery"] == 1


def test_retention_restart_finishes_strict_quarantine(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "retention-crash.sqlite3")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Crash-safe retention.",
        control_store=store,
    )
    delivery_id = preparation.intent.delivery.delivery_id
    _settle_delivery_for_retention(store, delivery_id)
    manager = AgentHandoffRetentionManager(
        control_store=store,
        policy=RetentionPolicy(settled_age_days=1),
        receipt_root=tmp_path / "crash-receipts",
        now=lambda: datetime.now(UTC) + timedelta(days=30),
    )

    with pytest.raises(SystemExit, match="simulated retention crash"):
        manager.run(
            dry_run=False,
            failure_injector=lambda stage: (
                (_ for _ in ()).throw(SystemExit("simulated retention crash"))
                if stage == "after_quarantine_rename"
                else None
            ),
        )

    assert not preparation.bundle.root.exists()
    assert store.delivery_snapshot(delivery_id)["delivery"]["state"] == "terminal"

    restarted = manager.run(dry_run=False)

    assert restarted.removed_delivery_rows == 1
    assert not (preparation.bundle.root.parent / ".retention_quarantine").exists()


def test_retention_preserves_cas_object_shared_with_current_generation(
    tmp_path,
):
    project = _write_project(tmp_path)
    guide = tmp_path / "shared-guide.md"
    guide.write_text("# Shared guide", encoding="utf-8")
    store = ControlStore(tmp_path / "shared-cas.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        guide_paths=(guide,),
        adapter_profile_id="screph_code",
        objective="First generation.",
        control_store=store,
    )
    _settle_delivery_for_retention(
        store,
        first.intent.delivery.delivery_id,
    )
    payload = _canonical_payload()
    payload["project_info"]["project_id"] = first.published.manifest.project_id
    payload["project_info"]["annotation_timestamp"] = "2026-07-26T01:00:00Z"
    _write_project(tmp_path, payload)
    second = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        guide_paths=(guide,),
        adapter_profile_id="screph_code",
        objective="Current generation.",
        control_store=store,
    )
    old_time = (datetime.now(UTC) - timedelta(days=60)).timestamp()
    os.utime(first.published.generation_dir, (old_time, old_time))
    shared_resource = next(
        resource
        for resource in second.published.manifest.resources
        if resource.original_name == guide.name
    )
    shared_object = second.published.root.joinpath(
        *Path(shared_resource.object_ref).parts
    )
    manager = AgentHandoffRetentionManager(
        control_store=store,
        policy=RetentionPolicy(
            settled_age_days=1,
            generation_age_days=1,
            max_generations_per_project=1,
        ),
        receipt_root=tmp_path / "shared-cas-receipts",
        now=lambda: datetime.now(UTC) + timedelta(days=30),
    )

    preview = manager.run(dry_run=True)
    result = manager.run(dry_run=False)

    assert any(
        item.kind == "generation"
        and item.identifier == first.published.manifest.generation_id
        for item in preview.items
    )
    assert not first.published.generation_dir.exists()
    assert second.published.generation_dir.is_dir()
    assert shared_object.is_file()
    assert result.errors == ()


def test_retention_bounds_exported_receipts_and_cleans_restart_quarantine(
    tmp_path,
    monkeypatch,
):
    from ide_interaction.agent_handoff_v2 import retention as retention_module

    monkeypatch.setattr(retention_module, "_MAX_EXPORTED_RECEIPTS", 1)
    receipt_root = tmp_path / "bounded-receipts"
    task_dir = receipt_root / ("1" * 26)
    task_dir.mkdir(parents=True)
    old_receipt = task_dir / f"{'2' * 26}.json"
    new_receipt = task_dir / f"{'3' * 26}.json"
    old_receipt.write_text("{}", encoding="utf-8")
    new_receipt.write_text("{}", encoding="utf-8")
    old_time = (datetime.now(UTC) - timedelta(days=100)).timestamp()
    os.utime(old_receipt, (old_time, old_time))
    store = ControlStore(tmp_path / "receipt-retention.sqlite3")
    manager = AgentHandoffRetentionManager(
        control_store=store,
        receipt_root=receipt_root,
    )

    with pytest.raises(SystemExit, match="receipt crash"):
        manager.run(
            dry_run=False,
            failure_injector=lambda stage: (
                (_ for _ in ()).throw(SystemExit("receipt crash"))
                if stage == "after_quarantine_rename"
                else None
            ),
        )

    assert not old_receipt.exists()
    assert new_receipt.is_file()
    restarted = manager.run(dry_run=False)
    assert restarted.errors == ()
    assert not (receipt_root / ".retention_quarantine").exists()


def test_retention_policy_loader_returns_typed_policy():
    class Settings:
        values = {
            "agent_handoff.retention_settled_age_days": 12,
            "agent_handoff.retention_max_deliveries_per_workspace": 34,
            "agent_handoff.retention_max_workspace_mib": 56,
            "agent_handoff.retention_generation_age_days": 78,
            "agent_handoff.retention_max_generations_per_project": 9,
        }

        def get_setting(self, key, default=None, expected_type=None):
            value = self.values.get(key, default)
            return expected_type(value) if expected_type else value

    policy = retention_policy_from_settings(Settings())

    assert policy == RetentionPolicy(
        settled_age_days=12,
        max_settled_deliveries_per_workspace=34,
        max_workspace_bytes=56 * 1024 * 1024,
        generation_age_days=78,
        max_generations_per_project=9,
    )


def test_v2_round_trip_schemas_control_plane_and_receipt(tmp_path):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("# Authoring guide", encoding="utf-8")
    store = ControlStore(tmp_path / "control.sqlite3")

    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        guide_paths=(guide,),
        adapter_profile_id="screph_code",
        objective="Create the requested automation.",
        control_store=store,
    )

    manifest = preparation.published.manifest.to_dict()
    index = json.loads(
        preparation.published.agent_index_path.read_text(encoding="utf-8")
    )
    pointer = json.loads(preparation.published.pointer_path.read_text(encoding="utf-8"))
    task = preparation.intent.task.to_dict()
    transport = preparation.bundle.transport
    ready_snapshot = store.delivery_snapshot(preparation.intent.delivery.delivery_id)
    assert ready_snapshot["delivery"]["state"] == "ready_for_dispatch"
    assert ready_snapshot["outbox"]["state"] == "pending"
    assert Path(ready_snapshot["delivery"]["bundle_path"]) == (
        preparation.bundle.root.resolve()
    )
    for name, value in (
        ("screph-agent-generation-2.0.0.schema.json", manifest),
        ("screph-agent-index-2.1.0.schema.json", index),
        ("screph-agent-current-2.0.0.schema.json", pointer),
        ("screph-agent-task-3.0.0.schema.json", task),
        ("screph-agent-transport-2.1.0.schema.json", transport),
    ):
        schema = _schema(name)
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(value)

    loaded_transport, loaded_task, attachments = load_and_validate_delivery_bundle(
        transport_path=preparation.bundle.transport_path,
        workspace=tmp_path,
        expected_task=preparation.intent.task,
        expected_transport=transport,
    )
    assert loaded_transport == transport
    assert loaded_task == preparation.intent.task
    assert attachments == preparation.bundle.attachment_paths
    assert index["authoring_hints"]["visual_evidence_policy"] == ("inspect_when_needed")
    assert index["authoring_hints"]["human_annotation_field"] == ("description_human")
    serialized = json.dumps(
        {
            "manifest": manifest,
            "index": index,
            "task": task,
            "transport": transport,
        }
    )
    assert "voice_annotation_text" not in serialized
    profile = transport["adapter_profile"]
    declared_capabilities = {
        *profile["transport_capabilities"],
        *profile["agent_environment_capabilities"],
    }
    assert "command_execute" not in declared_capabilities
    assert "approval_bridge" not in declared_capabilities
    assert profile["write_enforcement"] == "enforced_by_host"
    assert transport["projection_strategy"]["id"] == "indexed_bundle"

    claimed = store.claim_delivery(
        preparation.intent.delivery.delivery_id,
        lease_owner="test",
    )
    assert claimed.delivery.state == "leased"
    store.add_evidence(
        claimed=claimed,
        kind="bundle_materialized",
        producer="test",
        strength="producer",
        summary={"ok": True},
    )
    store.add_evidence(
        claimed=claimed,
        kind="transport_accepted",
        producer="test",
        strength="transport",
        summary={"accepted": True},
    )
    store.complete_attempt(claimed, delivery_state="adapter_accepted")
    store.record_agent_result(
        delivery_id=preparation.intent.delivery.delivery_id,
        completion_status="completed",
        result_observability="runtime",
        result={"workspace_changes": ["main.py"]},
    )
    receipt_path = export_delivery_receipt(
        store,
        preparation.intent.delivery.delivery_id,
        output_root=tmp_path / "receipts",
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    Draft202012Validator(_schema("screph-agent-transport-2.1.0.schema.json")).validate(
        receipt
    )
    assert receipt["results"][0]["completion_status"] == "completed"


def test_v2_materialization_failure_never_creates_dispatchable_outbox(
    tmp_path,
    monkeypatch,
):
    import ide_interaction.agent_handoff_v2.service as service_module

    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "materialization-failure.sqlite3")

    def fail_materialization(**_kwargs):
        raise OSError("simulated materialization failure")

    monkeypatch.setattr(
        service_module,
        "materialize_delivery_bundle",
        fail_materialization,
    )

    with pytest.raises(OSError, match="simulated materialization failure"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
            workspace=tmp_path,
            canonical_project_path=project,
            adapter_profile_id="screph_code",
            objective="Build.",
            control_store=store,
        )

    with sqlite3.connect(store.path) as connection:
        connection.row_factory = sqlite3.Row
        delivery = connection.execute(
            "SELECT * FROM deliveries ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        assert delivery is not None
        outbox = connection.execute(
            "SELECT * FROM outbox WHERE delivery_id=?",
            (delivery["delivery_id"],),
        ).fetchone()

    assert delivery["state"] == "materialization_failed"
    assert delivery["materialization_error_code"] == "materialization_failed"
    assert outbox is None
    with pytest.raises(
        DuplicateSubmissionRiskError,
        match="no validated bundle",
    ):
        store.claim_delivery(
            str(delivery["delivery_id"]),
            lease_owner="test",
        )


def test_v2_reconciles_crash_after_bundle_rename_before_outbox_publish(
    tmp_path,
    monkeypatch,
):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "materialization-recovery.sqlite3")
    publish_ready = store.publish_materialized_delivery

    def simulate_process_crash(*_args, **_kwargs):
        raise SystemExit("simulated process crash")

    monkeypatch.setattr(
        store,
        "publish_materialized_delivery",
        simulate_process_crash,
    )
    with pytest.raises(SystemExit, match="simulated process crash"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
            workspace=tmp_path,
            canonical_project_path=project,
            adapter_profile_id="screph_code",
            objective="Build.",
            control_store=store,
        )

    incomplete = store.incomplete_materializations()
    assert len(incomplete) == 1
    delivery_id = str(incomplete[0]["delivery_id"])
    assert incomplete[0]["state"] == "materializing"
    assert (
        tmp_path
        / "screph_agent_handoff"
        / "v2"
        / "deliveries"
        / delivery_id
        / "transport.json"
    ).is_file()

    monkeypatch.setattr(
        store,
        "publish_materialized_delivery",
        publish_ready,
    )
    assert reconcile_incomplete_materializations(
        store,
        stale_after_seconds=0,
    ) == (delivery_id,)
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["delivery"]["state"] == "ready_for_dispatch"
    assert snapshot["outbox"]["state"] == "pending"


def test_v2_rejects_removed_and_unknown_fields(tmp_path):
    payload = _canonical_payload()
    payload["gui_elements"] = [{"voice_annotation_text": "obsolete"}]
    project = _write_project(tmp_path, payload)
    with pytest.raises(InvalidContractError, match="schema validation|removed"):
        publish_generation(project)

    clean_project = _write_project(tmp_path, _canonical_payload())
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=clean_project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / "strict.sqlite3"),
    )
    invalid_task = preparation.intent.task.to_dict()
    invalid_task["legacy"] = True
    with pytest.raises(InvalidContractError, match="unknown fields"):
        AgentTask.from_dict(invalid_task)


def test_v2_detects_materialized_tampering(tmp_path):
    project = _write_project(tmp_path)
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / "tamper.sqlite3"),
    )
    preparation.bundle.canonical_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ResourceHashMismatchError):
        load_and_validate_delivery_bundle(
            transport_path=preparation.bundle.transport_path,
            workspace=tmp_path,
        )


def test_v2_invalidates_tampered_ready_bundle_before_retry(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "tampered-ready.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    first.bundle.canonical_path.write_text("{}", encoding="utf-8")

    with pytest.raises(
        InvalidContractError,
        match="existing delivery bundle is invalid",
    ):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
            workspace=tmp_path,
            canonical_project_path=project,
            adapter_profile_id="screph_code",
            objective="Build.",
            control_store=store,
        )

    invalid = store.delivery_snapshot(first.intent.delivery.delivery_id)
    assert invalid["delivery"]["state"] == "materialization_failed"
    assert invalid["outbox"]["state"] == "failed"
    second = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    assert second.intent.delivery.delivery_id != first.intent.delivery.delivery_id
    load_and_validate_delivery_bundle(
        transport_path=second.bundle.transport_path,
        workspace=tmp_path,
    )


def test_v2_rejects_oversized_transport_before_json_parse(tmp_path):
    project = _write_project(tmp_path)
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / "oversized.sqlite3"),
    )
    preparation.bundle.transport_path.write_bytes(b"{" + b" " * (4 * 1024 * 1024))

    with pytest.raises(InvalidContractError, match="byte limit"):
        load_and_validate_delivery_bundle(
            transport_path=preparation.bundle.transport_path,
            workspace=tmp_path,
        )


def test_v2_materialization_removes_only_stale_exact_temp_directories(tmp_path):
    project = _write_project(tmp_path)
    deliveries = tmp_path / "screph_agent_handoff" / "v2" / "deliveries"
    stale = deliveries / ".t-00000000"
    recent = deliveries / ".t-11111111"
    unrelated = deliveries / ".not-a-delivery-temp"
    for path in (stale, recent, unrelated):
        path.mkdir(parents=True)
    os.utime(stale, (1, 1))

    prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / "temp-cleanup.sqlite3"),
    )

    assert not stale.exists()
    assert recent.is_dir()
    assert unrelated.is_dir()


def test_v2_rejects_unknown_nested_transport_resource_field(tmp_path):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("guide", encoding="utf-8")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        guide_paths=(guide,),
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / "nested-transport.sqlite3"),
    )
    transport = json.loads(
        preparation.bundle.transport_path.read_text(encoding="utf-8")
    )
    assert transport["resources"]
    transport["resources"][0]["unknown_nested_field"] = True
    preparation.bundle.transport_path.write_text(
        json.dumps(transport),
        encoding="utf-8",
    )

    with pytest.raises(InvalidContractError, match="schema validation"):
        load_and_validate_delivery_bundle(
            transport_path=preparation.bundle.transport_path,
            workspace=tmp_path,
        )


def test_v2_reuses_inflight_intent_but_allows_explicit_terminal_rerun(
    tmp_path,
):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "intent-lifecycle.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    same_ready = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    assert same_ready.intent.delivery.delivery_id == first.intent.delivery.delivery_id

    claimed = store.claim_delivery(
        first.intent.delivery.delivery_id,
        lease_owner="first-worker",
    )
    same_leased = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    assert same_leased.intent.delivery.delivery_id == first.intent.delivery.delivery_id
    assert same_leased.intent.delivery.state == "leased"

    store.add_evidence(
        claimed=claimed,
        kind="transport_accepted",
        producer="test",
        strength="transport",
        summary={"accepted": True},
    )
    store.complete_attempt(claimed, delivery_state="adapter_accepted")
    rerun = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    assert rerun.intent.delivery.delivery_id != first.intent.delivery.delivery_id


def test_v2_reuses_delivery_with_non_selection_task_resource(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "model-index-intent.sqlite3")
    resource = DeliveryResource.from_bytes(
        data=b'{"format":"test.model-index"}',
        semantic_role="ml_model_deployment_index",
        media_type="application/json",
        entity_kind="project",
        entity_id="test-project",
        original_name="model-index.json",
        availability="startup",
        necessity="required",
    )
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with model.",
        control_store=store,
        delivery_resources=(resource,),
    )
    second = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with model.",
        control_store=store,
        delivery_resources=(resource,),
    )

    assert second.intent.delivery.delivery_id == first.intent.delivery.delivery_id
    assert second.bundle.resource_paths("ml_model_deployment_index") == (
        first.bundle.resource_paths("ml_model_deployment_index")[0],
    )
    assert "weights_only=True" in second.composer_message

    changed_resource = DeliveryResource.from_bytes(
        data=b'{"format":"test.model-index","revision":2}',
        semantic_role="ml_model_deployment_index",
        media_type="application/json",
        entity_kind="project",
        entity_id="test-project",
        original_name="model-index.json",
        availability="startup",
        necessity="required",
    )
    changed = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with model.",
        control_store=store,
        delivery_resources=(changed_resource,),
    )
    assert changed.intent.delivery.delivery_id != first.intent.delivery.delivery_id


def test_v2_large_model_file_is_frozen_inside_its_delivery(tmp_path):
    project = _write_project(tmp_path)
    source = tmp_path / "large-model.pt"
    source.write_bytes(b"m" * (17 * 1024 * 1024))
    resource = DeliveryResource.from_file(
        source_path=source,
        semantic_role="ml_model_checkpoint",
        media_type="application/octet-stream",
        entity_kind="promoted_model_file",
        entity_id="model:test:model.pt",
        original_name="model.pt",
        availability="on_demand",
        necessity="required",
    )
    store = ControlStore(tmp_path / "large-model-delivery.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with a large model.",
        control_store=store,
        delivery_resources=(resource,),
    )
    frozen = first.bundle.resource_paths("ml_model_checkpoint")[0]
    assert frozen.stat().st_size == 17 * 1024 * 1024

    source.unlink()
    second = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with a large model.",
        control_store=store,
        delivery_resources=(resource,),
    )
    assert second.intent.delivery.delivery_id == first.intent.delivery.delivery_id
    assert second.bundle.resource_paths("ml_model_checkpoint") == (frozen,)
    assert frozen.is_file()


@pytest.mark.parametrize("models", [["model:first"], ["model:updated"], []])
def test_v2_automatically_composes_the_project_model_resource(
    tmp_path,
    monkeypatch,
    models,
):
    project = _write_project(tmp_path)
    resource = DeliveryResource.from_bytes(
        data=json.dumps({"format": "test.auto-model-index", "models": models}).encode(),
        semantic_role="ml_model_deployment_index",
        media_type="application/json",
        entity_kind="project",
        entity_id="test-project",
        original_name="model-index.json",
        availability="startup",
        necessity="required",
    )
    monkeypatch.setattr(
        "ide_interaction.agent_handoff_v2.model_delivery."
        "build_active_model_delivery_resources",
        lambda **_kwargs: (resource,),
    )

    prepared = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build with the promoted model.",
        control_store=ControlStore(tmp_path / "auto-model-resource.sqlite3"),
    )

    assert prepared.bundle.resource_paths("ml_model_deployment_index")
    assert "выбранные пользователем роли готовых моделей" in (prepared.composer_message)
    evaluator = WritePolicyEvaluator.from_payload(workspace_root=tmp_path,
        write_policy=prepared.intent.task.write_policy)
    assert evaluator.assert_write_allowed(raw_path="screph-model-assets.json",
        resolved_path=tmp_path / "screph-model-assets.json") == "screph-model-assets.json"
    for path in ("other.json", "screph-model-assets.json.bak", "sub/screph-model-assets.json"):
        with pytest.raises(WritePolicyViolation):
            evaluator.assert_write_allowed(raw_path=path, resolved_path=tmp_path / path)
    from ide_interaction.codex_context import build_codex_file_context
    assert "screph-model-assets.json" in build_codex_file_context(prepared, tmp_path).prompt


def test_v2_materialized_commit_is_reused_until_transport_progresses(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "materialized-intent.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Build.",
        control_store=store,
    )
    claimed = store.claim_delivery(
        first.intent.delivery.delivery_id,
        lease_owner="codex",
    )
    store.add_evidence(
        claimed=claimed,
        kind="bundle_materialized",
        producer="codex",
        strength="producer",
        summary={"request_path": "codex_artifacts/requests/request.json"},
    )
    store.complete_attempt(
        claimed,
        delivery_state="materialized",
        transport_request_id="request",
    )

    retried = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Build.",
        control_store=store,
    )
    assert retried.intent.delivery.delivery_id == (first.intent.delivery.delivery_id)
    assert retried.intent.delivery.state == "materialized"


def test_v2_intent_identity_includes_destination_workspace(tmp_path):
    project = _write_project(tmp_path)
    workspace_a = tmp_path / "workspace-a"
    workspace_b = tmp_path / "workspace-b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    store = ControlStore(tmp_path / "workspace-intent.sqlite3")

    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=workspace_a,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    second = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=workspace_b,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )

    assert first.intent.delivery.delivery_id != second.intent.delivery.delivery_id
    assert first.bundle.root.is_relative_to(workspace_a)
    assert second.bundle.root.is_relative_to(workspace_b)


def test_v2_expired_lease_cannot_mutate_new_attempt(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "lease-cas.sqlite3")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    delivery_id = preparation.intent.delivery.delivery_id
    first = store.claim_delivery(
        delivery_id,
        lease_owner="worker-a",
        lease_seconds=1,
    )
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            """
            UPDATE outbox
            SET lease_expires_at='2000-01-01T00:00:00Z'
            WHERE delivery_id=?
            """,
            (delivery_id,),
        )
    second = store.claim_delivery(
        delivery_id,
        lease_owner="worker-b",
    )

    with pytest.raises(DuplicateSubmissionRiskError, match="active lease"):
        store.add_evidence(
            claimed=first,
            kind="transport_accepted",
            producer="stale",
            strength="transport",
            summary={"accepted": True},
        )
    with pytest.raises(DuplicateSubmissionRiskError, match="active lease"):
        store.fail_attempt(
            first,
            error_code="stale",
            error_message="stale",
            retryable=False,
        )
    store.add_evidence(
        claimed=second,
        kind="transport_accepted",
        producer="current",
        strength="transport",
        summary={"accepted": True},
    )
    store.complete_attempt(second, delivery_state="adapter_accepted")
    assert store.delivery_snapshot(delivery_id)["delivery"]["state"] == (
        "adapter_accepted"
    )


def test_v2_retry_backoff_remains_one_active_intent(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "retry-intent.sqlite3")
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    claimed = store.claim_delivery(
        first.intent.delivery.delivery_id,
        lease_owner="retry-worker",
    )
    store.fail_attempt(
        claimed,
        error_code="temporary",
        error_message="temporary",
        retryable=True,
    )

    retried = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    assert retried.intent.delivery.delivery_id == (first.intent.delivery.delivery_id)
    with pytest.raises(DuplicateSubmissionRiskError, match="not available yet"):
        store.claim_delivery(
            first.intent.delivery.delivery_id,
            lease_owner="too-early",
        )
    with sqlite3.connect(store.path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM deliveries WHERE intent_key <> ''"
        ).fetchone()[0]
    assert count == 1


def test_v2_receipt_compacts_large_bounded_evidence(tmp_path):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "bounded-evidence.sqlite3")
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=store,
    )
    delivery_id = preparation.intent.delivery.delivery_id
    claimed = store.claim_delivery(delivery_id, lease_owner="bounded")
    store.add_evidence(
        claimed=claimed,
        kind="transport_accepted",
        producer="bounded",
        strength="transport",
        summary={"accepted": True},
    )
    store.complete_attempt(claimed, delivery_state="adapter_accepted")
    large_text = "x" * 30_000
    for index in range(16):
        store.record_external_evidence(
            delivery_id=delivery_id,
            kind="change_observed",
            producer="bounded",
            strength="host",
            summary={"index": index, "diagnostic": large_text},
        )
    store.record_agent_result(
        delivery_id=delivery_id,
        completion_status="completed",
        result_observability="runtime",
        result={"diagnostic": "y" * 60_000},
    )

    receipt_path = export_delivery_receipt(
        store,
        delivery_id,
        output_root=tmp_path / "bounded-receipts",
    )
    assert receipt_path.stat().st_size <= 256 * 1024
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    Draft202012Validator(_schema("screph-agent-transport-2.1.0.schema.json")).validate(
        receipt
    )
    serialized = json.dumps(receipt)
    assert large_text not in serialized
    assert "truncated_for_receipt" in serialized

    with pytest.raises(InvalidContractError, match="exceeds"):
        store.record_external_evidence(
            delivery_id=delivery_id,
            kind="change_observed",
            producer="bounded",
            strength="host",
            summary={"too_large": "z" * 40_000},
        )


@pytest.mark.parametrize(
    ("stage", "pointer_changes"),
    [
        ("after_canonical_write", False),
        ("after_cas_write", False),
        ("before_generation_rename", False),
        ("after_generation_rename", False),
        ("before_pointer_replace", False),
        ("after_pointer_replace", True),
    ],
)
def test_v2_crash_publication_leaves_old_or_complete_new_generation(
    tmp_path,
    stage,
    pointer_changes,
):
    project = _write_project(tmp_path)
    initial = publish_generation(project)

    payload = _canonical_payload()
    payload["project_info"]["project_id"] = initial.manifest.project_id
    payload["project_info"]["name"] = f"changed-{stage}"
    _write_project(tmp_path, payload)

    def fail(current_stage: str) -> None:
        if current_stage == stage:
            raise RuntimeError(stage)

    with pytest.raises(RuntimeError, match=stage):
        publish_generation(project, failure_injector=fail)

    current = load_current_generation(project)
    validate_published_generation(current)
    assert (
        current.manifest.generation_id != initial.manifest.generation_id
    ) is pointer_changes


def test_v2_snapshot_is_immutable_and_does_not_create_v1_sidecar(tmp_path):
    project = _write_project(tmp_path)
    original_bytes = project.read_bytes()
    published = publish_generation(project)

    assert published.canonical_path.read_bytes() == original_bytes
    assert not (tmp_path / "project.for_ai_agent.json").exists()
    assert published.generation_dir.parent.name == "generations"
    assert published.pointer_path.name == "current.json"


@pytest.mark.parametrize("as_iterator", [False, True])
def test_v2_republishes_when_guide_content_changes_under_same_name(
    tmp_path,
    as_iterator,
):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("first guide", encoding="utf-8")
    first = ensure_current_generation(project, guide_paths=(guide,))

    guide.write_text("second guide", encoding="utf-8")
    second = ensure_current_generation(
        project,
        guide_paths=iter((guide,)) if as_iterator else (guide,),
    )

    assert second.manifest.generation_id != first.manifest.generation_id
    current_guide = next(
        item
        for item in second.manifest.resources
        if item.semantic_role == "authoring_guide"
    )
    assert (
        second.root.joinpath(*Path(current_guide.object_ref).parts).read_text(
            encoding="utf-8"
        )
        == "second guide"
    )


def test_v2_refreshes_resource_bytes_and_availability_without_changing_old_bundle(
    tmp_path,
):
    payload = _canonical_payload()
    payload["source_images"] = [
        {
            "id": "source-1",
            "role": "primary",
            "ref": "source.png",
            "path": "source.png",
            "mime": "image/png",
            "sha256": "",
            "size_px": {"w": 1, "h": 1},
        }
    ]
    project = _write_project(tmp_path, payload)
    canonical_bytes = project.read_bytes()
    source = tmp_path / "source.png"
    source.write_bytes(b"first image")
    guide = tmp_path / "guide.md"
    guide.write_text("Read the task contract.", encoding="utf-8")
    store = ControlStore(tmp_path / "resource-freshness.sqlite3")
    common = dict(
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="generic_manual_bundle",
        objective="Use the current source image",
        control_store=store,
        projection_strategy_id="indexed_bundle",
    )
    first = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **common, guide_paths=iter((guide,)))
    unchanged = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **common)
    assert unchanged.published.manifest == first.published.manifest
    original_image = first.bundle.resource_paths("source_visual_evidence")[0]

    # Equal-length edits must be detected by content, not file size.
    source.write_bytes(b"other image")
    refreshed = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **common)
    assert (
        refreshed.published.manifest.generation_id
        != first.published.manifest.generation_id
    )
    assert (
        refreshed.bundle.resource_paths("source_visual_evidence")[0].read_bytes()
        == b"other image"
    )
    assert (
        refreshed.bundle.resource_paths("authoring_guide")[0].read_bytes()
        == guide.read_bytes()
    )
    assert original_image.read_bytes() == b"first image"

    source.unlink()
    missing = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **common)
    assert not missing.bundle.resource_paths("source_visual_evidence")
    source.write_bytes(b"third image")

    from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
    selection_base = ensure_current_generation(project)
    restored = prepare_agent_handoff(project_file_policy=all_project_file_policy(), **common)
    assert restored.published.manifest == selection_base.manifest
    assert (
        restored.bundle.resource_paths("source_visual_evidence")[0].read_bytes()
        == b"third image"
    )
    assert (
        restored.bundle.resource_paths("authoring_guide")[0].read_bytes()
        == guide.read_bytes()
    )
    assert project.read_bytes() == canonical_bytes
    load_and_validate_delivery_bundle(
        transport_path=first.bundle.transport_path,
        workspace=tmp_path,
    )
    without_guides = ensure_current_generation(project, guide_paths=())
    assert all(
        item.semantic_role != "authoring_guide"
        for item in without_guides.manifest.resources
    )


def test_v2_minimal_strategy_keeps_required_documents_at_startup(tmp_path):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("Authoring instructions", encoding="utf-8")
    environment = DeliveryResource.from_bytes(
        data=b'{"status":"prepared"}',
        semantic_role="python_environment_contract",
        media_type="application/json",
        entity_kind="project",
        entity_id="environment",
        original_name="python-environment.json",
        availability="startup",
        necessity="required",
    )
    evidence = DeliveryResource.from_bytes(
        data=b"visual evidence",
        semantic_role="selection_visual_evidence",
        media_type="image/png",
        entity_kind="gui_element",
        entity_id="element-1",
        original_name="evidence.png",
        availability="on_demand",
        necessity="optional",
    )
    prepared = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        guide_paths=(guide,),
        adapter_profile_id="generic_manual_bundle",
        objective="Generate code",
        projection_strategy_id="minimal_contract",
        control_store=ControlStore(tmp_path / "minimal-startup.sqlite3"),
        delivery_resources=(environment, evidence),
    )
    _, _, attachments = load_and_validate_delivery_bundle(
        transport_path=prepared.bundle.transport_path,
        workspace=tmp_path,
    )
    assert prepared.bundle.resource_paths("authoring_guide")[0] in attachments
    assert (
        prepared.bundle.resource_paths("python_environment_contract")[0] in attachments
    )
    assert (
        prepared.bundle.resource_paths("selection_visual_evidence")[0]
        not in attachments
    )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("target_id", "", "target_id and language"),
        ("language", "", "target_id and language"),
        ("guide_resource_ids", ["not-an-ulid"], "guide_resource_id"),
        ("primary_file", "C:/escape.py", "workspace-relative"),
        ("primary_file", "src\\main.py", "portable separators"),
    ],
)
def test_v2_rejects_invalid_task_target_fields(
    tmp_path,
    field,
    value,
    message,
):
    project = _write_project(tmp_path)
    preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Build.",
        control_store=ControlStore(tmp_path / f"{field}.sqlite3"),
    )
    payload = preparation.intent.task.to_dict()
    payload["target"][field] = value

    with pytest.raises(InvalidContractError, match=message):
        AgentTask.from_dict(payload)
