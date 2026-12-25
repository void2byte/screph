"""The Agent reviews pinned OCR acquisition before the ordinary install job."""
from dataclasses import replace
from pathlib import Path

import pytest

from ai_agent.contracts import ActionRequest, ActionStatus
from runtime.dependencies.artifacts import artifact_requirements_for_component
from runtime.dependencies.installer import RuntimeDependencyInstaller, RuntimeDependencyInstallTarget
from runtime.dependencies.manifest import RuntimeDependencyManifest, default_runtime_dependency_manifest
from tests.test_ai_agent_runtime_dependencies_live import (
    _FakeRuntimeDependencyInstaller, _FakeRuntimeDependencyService, _runtime_with_adapter,
)

pytestmark = pytest.mark.build_tooling


@pytest.fixture
def owner(tmp_path, monkeypatch):
    from runtime.dependencies import pinned_acquisition

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    component = default_runtime_dependency_manifest().component("ocr.neural.runtime")
    requirement = artifact_requirements_for_component(component)
    source_lock = Path(__file__).resolve().parents[1] / "requirements/runtime/dependencies/ocr.neural.runtime.lock.txt"
    lock = tmp_path / source_lock.name
    lock.write_bytes(source_lock.read_bytes())
    assets = tuple(replace(spec, resource_path_parts=(str(tmp_path / "missing" / spec.filename),))
                   for spec in requirement.managed_assets)
    requirement = replace(requirement, lockfile_path_parts=(str(lock),),
                          wheelhouse_path_parts=(str(tmp_path / "wheels"),), managed_assets=assets)
    target = RuntimeDependencyInstallTarget(component.id, component.title, "missing", requirement,
        str(tmp_path / "data/deps/venvs/ocr-neural-py312/Scripts/python.exe"), "venv:ocr-neural-py312")
    service = _FakeRuntimeDependencyService()
    service.manifest = RuntimeDependencyManifest((component,))
    state = replace(service.snapshot.components[0], id=component.id, title=component.title,
                    group="ocr", feature_gate="ocr", path=target.target_path, local_path=target.target_path)
    service.snapshot = replace(service.snapshot, components=(state,))
    service._policy = {component.id: {"enabled": True, "selected_source": "local"}}

    class Installer(_FakeRuntimeDependencyInstaller):
        def build_targets(self, snapshot, *, include_valid=False):
            return (target,)

        def validate_target_payloads(self, targets):
            return RuntimeDependencyInstaller(manifest=service.manifest).validate_target_payloads(targets)

    installer = Installer()
    runtime = _runtime_with_adapter(service=service, installer_factory=lambda _: installer)
    request = ActionRequest(kind="runtime_dependency.repair", input_payload={"component_id": component.id})
    return runtime, installer, request, target, lock


def test_preview_declares_download_and_has_no_install_side_effect(owner, monkeypatch):
    runtime, installer, request, target, lock = owner
    import urllib.request
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *a, **k: pytest.fail("Preview cannot access the network"))
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview.to_dict()
    assert preview.preview_payload["payload_issues"] == []
    assert preview.preview_payload["context_summary"]["download_required"] is True
    plan = preview.preview_payload["payload_acquisition"][0]
    assert plan["component_id"] == "ocr.neural.runtime"
    assert len(plan["packages"]) == 21 and len(plan["assets"]) == 6
    assert len(plan["lock_sha256"]) == 64
    assert installer.installed_targets == []


def test_approved_download_runs_through_existing_job_and_receipt(owner, qtbot):
    runtime, installer, request, target, lock = owner
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    accepted = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert accepted.status is ActionStatus.APPLIED, accepted.to_dict()
    assert accepted.output_payload["state"] == "running"
    adapter = runtime.action_router.adapters["runtime_dependencies"]
    qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
    receipt = runtime.apply_action(ActionRequest(kind="runtime_dependency.job_status",
        input_payload={"job_id": accepted.output_payload["job_id"]}))
    assert receipt.output_payload["state"] == "succeeded"
    assert len(installer.installed_targets) == 1


def test_changed_lock_revokes_preview_before_any_job(owner):
    runtime, installer, request, target, lock = owner
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    lock.write_text(lock.read_text(encoding="utf-8") + "\n# changed reviewed metadata\n", encoding="utf-8")
    result = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.platform_preview_stale"
    assert installer.installed_targets == []


def test_corrupt_staged_model_is_not_disguised_as_downloadable_missing(owner):
    runtime, installer, request, target, lock = owner
    model = target.requirement.managed_assets[0].resolve_archive()
    model.parent.mkdir(parents=True)
    model.write_bytes(b"corrupt")
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.BLOCKED
    assert preview.error_code == "agent.runtime_dependency.payload_issues"
    assert preview.output_payload["payload_issues"]
    assert installer.installed_targets == []


def test_plan_exposes_download_on_install_without_claiming_external_ml_pack(owner):
    runtime, installer, request, target, lock = owner
    plan = runtime.preview_action(ActionRequest(kind="runtime_dependency.explain_runtime_plan",
        input_payload={"component_id": "ocr.neural.runtime"}))
    assert plan.status is ActionStatus.PREVIEW
    component = plan.preview_payload["plan_components"][0]
    assert component["download_on_install_available"] is True
    assert component["download_on_install_action"] == "runtime_dependency.repair"
    assert component["download_external_pack_available"] is False


def test_cli_dry_run_reports_acquisition_without_downloading(owner, monkeypatch):
    from types import SimpleNamespace
    from runtime.dependencies import cli
    import urllib.request

    runtime, installer, request, target, lock = owner
    adapter = runtime.action_router.adapters["runtime_dependencies"]
    service = adapter._runtime_dependency_service()
    monkeypatch.setattr(service, "refresh_status", lambda **kwargs: service.snapshot)
    monkeypatch.setattr(cli, "_service_for_args", lambda *args, **kwargs: service)
    monkeypatch.setattr(cli, "RuntimeDependencyInstaller", lambda **kwargs: installer)
    monkeypatch.setattr(installer, "install_group_summary", lambda targets:
        RuntimeDependencyInstaller.install_group_summary(installer, targets), raising=False)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda *args, **kwargs:
        pytest.fail("dry-run must not access the network"))
    code, result = cli._install(SimpleNamespace(component=[target.component_id], dry_run=True))
    assert code == 0 and result["plan"]["install_ready"]
    assert not result["plan"]["payload_ready"]
    assert result["plan"]["payload_acquisition"][0]["network_required"]
    assert installer.installed_targets == []
