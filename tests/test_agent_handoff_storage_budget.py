from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
"""Local disk-backed Handoff has capacity checks, not a 128 MiB project quota."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff, storage_budget
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
from ide_interaction.agent_handoff_v2.snapshot import cv_result_resources
from tests.test_agent_handoff_v2 import _write_project


def test_large_aggregate_publishes_shared_cas_and_validated_delivery(tmp_path):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_bytes(b"x" * (15 * 1024 * 1024))
    # Nine semantic resources share 15 MiB of CAS data, but require 135 MiB
    # in the delivery. Exercise real bytes/hashes without gigabyte fixtures.
    guides = (guide,) * 9
    prepared = prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=tmp_path, canonical_project_path=project,
        guide_paths=guides, adapter_profile_id="screph_code", objective="Build.",
        control_store=ControlStore(tmp_path / "control.sqlite3"))
    resources = prepared.published.manifest.resources
    assert sum(item.size_bytes for item in resources) > 128 * 1024 * 1024
    assert len({item.object_ref for item in resources}) == 1
    current = ensure_current_generation(project, guide_paths=guides)
    assert current.manifest.generation_id == prepared.published.manifest.generation_id
    transport, task, _ = load_and_validate_delivery_bundle(
        transport_path=prepared.bundle.transport_path, workspace=tmp_path,
        expected_task=prepared.intent.task)
    assert task == prepared.intent.task
    assert sum(item["size_bytes"] for item in transport["resources"]) > 128 * 1024 * 1024


def test_existing_cas_and_generation_reuse_needs_no_new_capacity(tmp_path, monkeypatch):
    project = _write_project(tmp_path)
    guide = tmp_path / "guide.md"
    guide.write_text("Original guide", encoding="utf-8")
    published = ensure_current_generation(project, guide_paths=(guide,))
    pointer = published.pointer_path.read_bytes()
    monkeypatch.setattr(storage_budget.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    reused = ensure_current_generation(project, guide_paths=(guide,))
    assert reused.manifest.generation_id == published.manifest.generation_id
    guide.write_text("Changed guide", encoding="utf-8")
    with pytest.raises(OSError, match="Insufficient disk space"):
        ensure_current_generation(project, guide_paths=(guide,))
    assert published.pointer_path.read_bytes() == pointer
    assert published.canonical_path.is_file()
    assert not list(published.root.glob("generations/.t-*"))


def test_delivery_capacity_failure_has_no_dispatchable_outbox(tmp_path, monkeypatch):
    project = _write_project(tmp_path)
    store = ControlStore(tmp_path / "control.sqlite3")
    estimates = []
    real_check = storage_budget.require_disk_space

    def check(directory, required_bytes, *, stage):
        if stage == "Handoff delivery":
            estimates.append(required_bytes)
        return real_check(directory, required_bytes, stage=stage)

    monkeypatch.setattr("ide_interaction.agent_handoff_v2.adapters.materialization.require_disk_space", check)
    monkeypatch.setattr(storage_budget.shutil, "disk_usage",
        lambda path: SimpleNamespace(free=0 if "deliveries" in path.parts else 1024**3))
    with pytest.raises(OSError, match="Insufficient disk space for Handoff delivery"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=tmp_path, canonical_project_path=project,
            adapter_profile_id="screph_code", objective="Build.", control_store=store)
    assert len(estimates) == 1 and estimates[0] > project.stat().st_size
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT state FROM deliveries").fetchall() == [("materialization_failed",)]
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
    assert not list(tmp_path.glob("screph_agent_handoff/v2/deliveries/.t-*"))


@pytest.mark.parametrize("budget", ["MAX_CV_CAPTURE_BYTES", "MAX_CV_CAPTURE_RESOURCES"])
def test_cv_capture_retains_independent_memory_and_count_bounds(tmp_path, monkeypatch, budget):
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cv_result_resources, budget, 0)
    with pytest.raises(InvalidContractError, match="CV artifact closure exceeds the capture limit"):
        cv_result_resources.capture_cv_result_resources(
            {"artifact_root": "artifacts", "cv_result_manifest_path": "artifacts/manifest.json"},
            tmp_path, byte_limit=16 * 1024 * 1024)
