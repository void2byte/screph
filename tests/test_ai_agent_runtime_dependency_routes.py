from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from ai_agent.contracts import ActionStatus
from tests.platform_action_helpers import apply_previewed
from tests.test_ai_agent_runtime_dependency_aliases import (
    _FakeRuntimeDependencyBackend,
    _FakeRuntimeDependencyInstaller,
    _FakeRuntimeDependencyService,
    _FakeSettingsManager,
)


def _runtime_with_runtime_dependencies(
    *,
    service=None,
    installer=None,
    backend=None,
) -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=service or _FakeRuntimeDependencyService(),
        installer_factory=lambda _service: installer or _FakeRuntimeDependencyInstaller(),
        download_backend=backend or _FakeRuntimeDependencyBackend(),
    )
    return runtime


class _RemoveReadyInstaller(_FakeRuntimeDependencyInstaller):
    def build_remove_targets(self, snapshot, *, selected_component_ids=()):
        del snapshot, selected_component_ids
        return (
            SimpleNamespace(
                component_id="ml.runtime",
                title="ML runtime",
                status="installed",
                target_path="C:/runtime/ml",
                install_group="ml",
                enabled_package_ids=("core",),
                external_payload_path="C:/packs/ml-runtime.zip",
            ),
        )

    def validate_remove_targets(self, targets, *, snapshot):
        del targets, snapshot
        return ()


class _DownloadReadyService(_FakeRuntimeDependencyService):
    def load_ml_runtime_pack_download_url(self):
        return "https://example.test/ml-runtime.zip"

    def load_ml_runtime_pack_expected_signer_thumbprint(self):
        return "ABCDEF123456"

    def load_ml_runtime_pack_require_trusted_chain(self):
        return True


class _DownloadReadyBackend(_FakeRuntimeDependencyBackend):
    def fetch_publication_manifest(
        self,
        *,
        archive_url,
        component_id,
        expected_signer_thumbprint,
        require_trusted_chain,
    ):
        return SimpleNamespace(
            archive_url=archive_url,
            component_id=component_id,
            expected_signer_thumbprint=expected_signer_thumbprint,
            require_trusted_chain=require_trusted_chain,
            manifest_url="https://example.test/publication.json",
            version="1.0.0",
        )


def test_runtime_routes_runtime_dependency_status_without_llm():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "объясни статус runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.explain_status"
    assert response.diagnostics["status"] == "preview"
    assert "Runtime dependencies" in response.answer


def test_runtime_routes_runtime_dependency_plan_without_llm():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "покажи план runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.explain_runtime_plan"
    assert response.diagnostics["status"] == "preview"
    assert "Runtime dependency plan" in response.answer


def test_runtime_routes_runtime_dependency_open_settings_to_proposed_action():
    class _SettingsHost:
        def open_runtime_dependencies_settings(self, component_id=""):
            return component_id

    runtime = _runtime_with_runtime_dependencies()
    runtime.attach("settings_main_window", _SettingsHost())
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "открой страницу настроек runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.open_settings_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.open_settings"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_open_settings_with_open_phrase_not_misrouted_to_log():
    class _SettingsHost:
        def open_runtime_dependencies_settings(self, component_id=""):
            return component_id

    runtime = _runtime_with_runtime_dependencies()
    runtime.attach("settings_main_window", _SettingsHost())
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "open runtime dependency settings",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.open_settings_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.open_settings"


def test_runtime_routes_runtime_dependency_open_log_path_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "открой лог runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.open_log_path_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.open_log_path"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_open_download_cache_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "открой cache runtime pack",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.open_download_cache_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.open_download_cache"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_use_downloaded_pack_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "используй скачанный runtime pack",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.use_downloaded_pack_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.use_downloaded_pack"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_clear_download_cache_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "очисти cache runtime pack",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.clear_download_cache_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.clear_download_cache"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_repair_to_blocked_preview():
    runtime = _runtime_with_runtime_dependencies()
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "почини runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.repair_suggested"
    assert response.diagnostics["status"] in {"preview", "blocked"}
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.repair"


def test_runtime_routes_runtime_dependency_remove_local_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies(installer=_RemoveReadyInstaller())
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "удали local runtime dependency",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.remove_local_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.remove_local"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_routes_runtime_dependency_download_external_pack_to_proposed_action():
    runtime = _runtime_with_runtime_dependencies(
        service=_DownloadReadyService(),
        backend=_DownloadReadyBackend(),
    )
    context = AgentContextSnapshot(
        source="runtime_dependency",
        competence="runtime_dependencies",
        metadata={"component_id": "ml.runtime"},
    )

    response = runtime.accept_user_task(
        "скачай external runtime pack",
        source="runtime_dependency",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.runtime_dependency.download_external_pack_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "runtime_dependency.download_external_pack"
    assert response.proposed_actions[0].input_payload == {"component_id": "ml.runtime"}


def test_runtime_dependencies_explain_status_filters_component():
    runtime = _runtime_with_runtime_dependencies()

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.explain_status",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["component_count"] == 1
    assert result.preview_payload["components"][0]["id"] == "ml.runtime"


def test_runtime_dependencies_open_settings_uses_attached_window():
    class _SettingsHost:
        def __init__(self):
            self.runtime_components = []

        def open_runtime_dependencies_settings(self, component_id=""):
            self.runtime_components.append(component_id)

    host = _SettingsHost()
    runtime = _runtime_with_runtime_dependencies()
    runtime.attach("settings_main_window", host)

    result = apply_previewed(runtime,
        ActionRequest(
            kind="runtime_dependency.open_settings",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert host.runtime_components == ["ml.runtime"]
    assert result.output_payload["component_id"] == "ml.runtime"


def test_runtime_dependency_open_download_cache_opens_managed_folder(tmp_path: Path):
    class _TmpBackend(_FakeRuntimeDependencyBackend):
        def inspect_cache(self, *, component_id):
            cache_dir = tmp_path / "managed_cache"
            return SimpleNamespace(
                component_id=component_id,
                download_dir=cache_dir,
                archive_paths=(cache_dir / "ml-runtime.zip",),
                sidecar_paths=(),
                temp_paths=(),
                file_paths=(cache_dir / "ml-runtime.zip",),
            )

    opened = []
    runtime = _runtime_with_runtime_dependencies(backend=_TmpBackend())
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: _FakeRuntimeDependencyInstaller(),
        download_backend=_TmpBackend(),
        path_opener=lambda path: opened.append(Path(path)) or True,
    )

    result = apply_previewed(runtime,
        ActionRequest(
            kind="runtime_dependency.open_download_cache",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert opened == [tmp_path / "managed_cache"]
    assert result.output_payload["context_summary"]["path"] == str(tmp_path / "managed_cache")
