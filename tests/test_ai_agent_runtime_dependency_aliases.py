from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from ai_agent.contracts import (
    ActionRequest,
    ActionStatus,
    AgentContextSnapshot,
)
from ai_agent.runtime import AIAgentRuntime
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeRuntimeDependencyService:
    def __init__(self):
        self.manifest = SimpleNamespace(by_id=lambda: {})
        self.refresh_calls = 0

    def load_snapshot(self):
        return RuntimeDependencySnapshot(
            schema_version=1,
            last_probe_at="2026-06-20T12:00:00Z",
            components=(
                RuntimeDependencyComponentState(
                    id="ml.runtime",
                    title="ML runtime",
                    group="ml",
                    feature_gate="",
                    selected_source="downloaded_external",
                    effective_source="downloaded_external",
                    status="missing",
                    local_status="missing",
                    global_status="unknown",
                    enabled=True,
                    downloaded_external_payload_path="C:/packs/ml-runtime.zip",
                    last_error="",
                    estimated_local_size_mb=256,
                ),
            ),
        )

    def refresh_status(self):
        self.refresh_calls += 1
        return self.load_snapshot()

    def load_policy(self):
        return {"ml.runtime": {"external_payload_path": "C:/packs/ml-runtime.zip"}}


class _FakeRuntimeDependencyInstaller:
    def __init__(self, issues=()):
        self.issues = tuple(issues)
        self.validate_calls = []

    def build_targets(self, snapshot, include_valid=False):
        del snapshot, include_valid
        return (
            SimpleNamespace(
                component_id="ml.runtime",
                title="ML runtime",
                status="missing",
                target_path="C:/runtime/ml",
                install_group="ml",
                enabled_package_ids=("core",),
                external_payload_path="C:/packs/ml-runtime.zip",
            ),
        )

    def build_remove_targets(self, snapshot, *, selected_component_ids=()):
        del snapshot, selected_component_ids
        return ()

    def validate_target_payloads(self, targets):
        self.validate_calls.append(tuple(targets))
        return self.issues


class _FakeRuntimeDependencyBackend:
    def inspect_cache(self, *, component_id):
        return SimpleNamespace(
            component_id=component_id,
            download_dir="C:/packs",
            archive_paths=(Path("C:/packs/ml-runtime.zip"),),
            sidecar_paths=(),
            temp_paths=(),
            file_paths=(Path("C:/packs/ml-runtime.zip"),),
        )

    def latest_archive_path(self, cache):
        archives = tuple(getattr(cache, "archive_paths", ()) or ())
        return archives[-1] if archives else None



def _apply_reviewed_adapter(adapter, request, spec):
    preview = adapter.preview(request, spec)
    if preview.status != ActionStatus.PREVIEW:
        return preview
    return adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)

def test_registry_contains_dependencies_alias_actions():
    registry = build_default_action_registry()

    assert registry.get("dependencies.explain_runtime_plan") is not None
    assert registry.get("dependencies.open_log_path") is not None
    assert registry.get("dependencies.verify_external_pack") is not None


def test_dependencies_explain_runtime_plan_alias_uses_runtime_adapter():
    service = _FakeRuntimeDependencyService()
    adapter = RuntimeDependenciesAgentAdapter(
        settings_manager=_FakeSettingsManager(),
        service=service,
        installer_factory=lambda _service: _FakeRuntimeDependencyInstaller(),
        download_backend=_FakeRuntimeDependencyBackend(),
    )
    spec = build_default_action_registry().get("dependencies.explain_runtime_plan")

    result = adapter.preview(
        ActionRequest(
            kind="dependencies.explain_runtime_plan",
            input_payload={"component_id": "ml.runtime"},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["component_count"] == 1
    assert result.preview_payload["plan_components"][0]["id"] == "ml.runtime"


def test_dependencies_open_log_path_alias_opens_latest_log(monkeypatch, tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    latest_log = log_dir / "installer-runtime-20260620.log"
    latest_log.write_text("runtime log", encoding="utf-8")
    opened_paths = []
    adapter = RuntimeDependenciesAgentAdapter(
        settings_manager=_FakeSettingsManager(),
        path_opener=lambda path: opened_paths.append(Path(path)) or True,
    )
    spec = build_default_action_registry().get("dependencies.open_log_path")

    monkeypatch.setattr(
        "ai_agent.adapters.runtime_dependencies._runtime_dependency_logs_dir",
        lambda: log_dir,
    )

    request = ActionRequest(kind="dependencies.open_log_path")
    preview = adapter.preview(request, spec)
    result = adapter.apply(replace(request, preview_token=preview.preview_token), spec)

    assert result.status is ActionStatus.APPLIED
    assert opened_paths == [latest_log]
    assert result.output_payload["path"] == str(latest_log)


def test_dependencies_verify_external_pack_alias_validates_current_payload():
    service = _FakeRuntimeDependencyService()
    installer = _FakeRuntimeDependencyInstaller()
    adapter = RuntimeDependenciesAgentAdapter(
        settings_manager=_FakeSettingsManager(),
        service=service,
        installer_factory=lambda _service: installer,
    )
    spec = build_default_action_registry().get("dependencies.verify_external_pack")

    result = _apply_reviewed_adapter(adapter,
        ActionRequest(
            kind="dependencies.verify_external_pack",
            input_payload={"component_id": "ml.runtime"},
        ),
        spec,
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["context_summary"]["target_count"] == 1
    assert result.output_payload["context_summary"]["payload_issue_count"] == 0
    assert installer.validate_calls


def test_runtime_routes_dependencies_verify_task_to_alias_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: _FakeRuntimeDependencyInstaller(),
        download_backend=_FakeRuntimeDependencyBackend(),
    )
    context = AgentContextSnapshot(
        source="dependencies",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "проверь external runtime pack",
        source="dependencies",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.verify_external_pack_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "dependencies.verify_external_pack"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}
