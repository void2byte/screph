from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.adapters import runtime_dependencies as runtime_dependencies_adapter_module
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from ai_agent.contracts import ActionStatus
from runtime.dependencies.manifest import DependencyComponent, RuntimeDependencyManifest
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)
from runtime.dependencies.install_operation import InstallOperationOutcome


_APP = QApplication.instance() or QApplication([])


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
        self.manifest = RuntimeDependencyManifest(
            (
                DependencyComponent(
                    id="voice.local",
                    title="Local voice runtime",
                    group="voice",
                    feature_gate="local_voice_annotation",
                    estimated_local_size_mb=90,
                    required_imports=("vosk", "pyaudio"),
                ),
                DependencyComponent(
                    id="ml.runtime",
                    title="ML dependencies",
                    group="ml",
                    feature_gate="ml_analysis",
                    estimated_local_size_mb=6500,
                    required_imports=("torch",),
                ),
            )
        )
        self.snapshot = RuntimeDependencySnapshot(
            schema_version=1,
            last_probe_at="2026-06-18T00:00:00+00:00",
            components=(
                RuntimeDependencyComponentState(
                    id="voice.local",
                    title="Local voice runtime",
                    group="voice",
                    feature_gate="local_voice_annotation",
                    selected_source="local",
                    effective_source="local",
                    status="missing",
                    local_status="missing",
                    global_status="unknown",
                    estimated_local_size_mb=90,
                    enabled=True,
                    last_error="vosk is missing",
                ),
                RuntimeDependencyComponentState(
                    id="ml.runtime",
                    title="ML dependencies",
                    group="ml",
                    feature_gate="ml_analysis",
                    selected_source="skip",
                    effective_source="skip",
                    status="skipped",
                    local_status="unknown",
                    global_status="unknown",
                    estimated_local_size_mb=6500,
                    enabled=False,
                ),
            ),
        )
        self.refresh_calls = 0
        self.state_store = SimpleNamespace(save=self._save_snapshot)
        self.external_payload_paths = {}
        self.ml_pack_download_url = "https://example.test/ml.runtime/latest/publication.json"
        self.ml_pack_expected_signer_thumbprint = "ABC123"
        self.ml_pack_require_trusted_chain = True
        self._policy = {
            "voice.local": {"external_payload_path": ""},
            "ml.runtime": {"external_payload_path": ""},
        }

    def load_snapshot(self):
        return self.snapshot

    def require_current_policy(self, snapshot):
        assert snapshot is self.snapshot

    def _save_snapshot(self, snapshot):
        self.snapshot = snapshot

    def refresh_status(self):
        self.refresh_calls += 1
        return self.snapshot

    def set_component_external_payload_path(self, component_id, path):
        self.external_payload_paths[component_id] = path
        component_policy = dict(self._policy.get(component_id, {}))
        component_policy["external_payload_path"] = str(path or "")
        self._policy[component_id] = component_policy

    def load_ml_runtime_pack_download_url(self):
        return self.ml_pack_download_url

    def load_ml_runtime_pack_expected_signer_thumbprint(self):
        return self.ml_pack_expected_signer_thumbprint

    def load_ml_runtime_pack_require_trusted_chain(self):
        return self.ml_pack_require_trusted_chain

    def load_policy(self):
        return {key: dict(value) for key, value in self._policy.items()}


class _FakeRuntimeDependencyCache:
    component_id = "ml.runtime"
    download_dir = Path(r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime")
    archive_paths = (
        Path(r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\old.zip"),
    )
    file_paths = archive_paths
    sidecar_paths = ()
    temp_paths = ()
    total_size_bytes = 1024


class _FakeRuntimeDependencyPublication:
    component_id = "ml.runtime"
    version = "2026.06"
    channel = "latest"
    manifest_url = "https://example.test/ml.runtime/latest/publication.json"
    archive_url = "https://example.test/ml.runtime/archive.zip"
    archive_filename = "archive.zip"
    archive_size_bytes = 4096
    archive_sha256 = "a" * 64
    signature_expected_signer_thumbprint = "ABC123"
    signature_signer_thumbprint = "ABC123"
    signature_signer_subject = "CN=Screph"
    signature_trusted_chain_required = True
    sbom_package_count = 6


class _FakeRuntimeDependencyDownloadResult:
    component_id = "ml.runtime"
    archive_path = Path(
        r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\archive.zip"
    )
    manifest_path = Path(
        r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\archive.zip.manifest.json"
    )
    sha256_path = Path(
        r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\archive.zip.sha256"
    )
    signature_path = Path(
        r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\archive.zip.p7s"
    )
    signature_metadata_path = Path(
        r"C:\ScrephData\runtime\dependencies\downloads\ml_runtime\archive.zip.signature.json"
    )
    signature_payload = {"live_signature": {"signer_thumbprint": "ABC123"}}


class _FakeRuntimeDependencyDownloadBackend:
    def __init__(self):
        self.download_calls = []
        self.preflight_calls = []
        self.clear_calls = []

    def inspect_cache(self, *, component_id):
        assert component_id == "ml.runtime"
        return _FakeRuntimeDependencyCache()

    def latest_archive_path(self, cache):
        return cache.archive_paths[0]

    def fetch_publication_manifest(self, **kwargs):
        self.preflight_calls.append(dict(kwargs))
        return _FakeRuntimeDependencyPublication()

    def download_archive(self, **kwargs):
        self.download_calls.append(dict(kwargs))
        return _FakeRuntimeDependencyDownloadResult()

    def clear_cache(self, *, component_id):
        self.clear_calls.append(component_id)
        return _FakeRuntimeDependencyCache()


class _FakeRuntimeDependencyTarget:
    component_id = "voice.local"
    title = "Local voice runtime"
    status = "missing"
    target_path = r"C:\ScrephData\deps\voice\python.exe"
    install_group = "venv:automation-py312"
    enabled_package_ids = ()
    external_payload_path = ""

    def to_dict(self):
        return {
            "component_id": self.component_id,
            "title": self.title,
            "status": self.status,
            "target_path": self.target_path,
            "install_group": self.install_group,
            "enabled_package_ids": [],
            "external_payload_path": "",
        }


class _FakeRuntimeDependencyInstallResult:
    ok = True
    code = "installed"
    message = "Runtime dependency installation completed."
    log_path = r"C:\ScrephData\runtime\dependencies\install.log"
    errors = ()
    refreshed_snapshot = None

    def __init__(self, targets):
        self.targets = tuple(targets)

    def to_dict(self):
        return {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "log_path": self.log_path,
            "targets": [target.to_dict() for target in self.targets],
            "errors": [],
        }


class _FakeRuntimeDependencyRemoveResult(_FakeRuntimeDependencyInstallResult):
    code = "removed"
    message = "Runtime dependency removal completed."


class _FakeRuntimeDependencyOperation:
    def __init__(self, execute):
        self.execute = execute
        self.cleanup_complete = False
        self.cleanup_error_code = None
        self.result = None

    def run(self, *, wait_for_cleanup):
        assert wait_for_cleanup
        self.result = self.execute()
        self.cleanup_complete = True
        return self.outcome()

    def outcome(self):
        return InstallOperationOutcome(self.result, self.cleanup_complete, None)

    def request_stop(self):
        pass

    def retry_cleanup(self):
        raise AssertionError("No pending cleanup in this fixture")


class _FakeRuntimeDependencyInstaller:
    def __init__(self):
        self.installed_targets = []
        self.removed_targets = []

    def build_targets(self, snapshot, *, include_valid=False):
        del snapshot, include_valid
        return (_FakeRuntimeDependencyTarget(),)

    def validate_target_payloads(self, targets):
        del targets
        return ()

    def create_install_operation(self, targets, *, component_states):
        def execute():
            self.installed_targets.append((tuple(targets), dict(component_states)))
            return _FakeRuntimeDependencyInstallResult(targets)
        return _FakeRuntimeDependencyOperation(execute)

    def build_remove_targets(self, snapshot, *, selected_component_ids):
        del snapshot
        selected = set(selected_component_ids)
        if "voice.local" not in selected:
            return ()
        return (_FakeRuntimeDependencyTarget(),)

    def validate_remove_targets(self, targets, *, snapshot):
        del targets, snapshot
        return ()

    def create_remove_operation(self, targets, *, snapshot):
        def execute():
            self.removed_targets.append((tuple(targets), snapshot))
            return _FakeRuntimeDependencyRemoveResult(targets)
        return _FakeRuntimeDependencyOperation(execute)


def _runtime_with_adapter(*, service=None, installer_factory=None, download_backend=None):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=service or _FakeRuntimeDependencyService(),
        installer_factory=installer_factory
        or (lambda _service: _FakeRuntimeDependencyInstaller()),
        download_backend=download_backend or _FakeRuntimeDependencyDownloadBackend(),
    )
    return runtime



def _apply_reviewed(runtime, request):
    spec = runtime.action_router.registry.get(request.kind)
    if spec.risk_level.value != 'read_only' and (request.confirmed or not spec.permission_required):
        preview = runtime.preview_action(request)
        if preview.status != ActionStatus.PREVIEW:
            return preview
        request = replace(request, preview_token=preview.preview_token)
    return runtime.apply_action(request)

def test_runtime_dependencies_explain_status_summarizes_snapshot():
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())

    result = runtime.preview_action(ActionRequest(kind="runtime_dependency.explain_status"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["snapshot"]["component_count"] == 2
    assert result.preview_payload["status_counts"] == {"missing": 1, "skipped": 1}
    assert result.preview_payload["context_summary"]["not_ready"] == ["voice.local"]
    assert result.preview_payload["components"][0]["manifest"]["package_count"] == 0


def test_runtime_dependencies_explain_status_blocks_unknown_component():
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.explain_status",
            input_payload={"component_id": "missing.runtime"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.runtime_dependency.component_unknown"


def test_runtime_dependencies_open_settings_uses_attached_window():
    class _SettingsHost:
        def __init__(self):
            self.runtime_components = []

        def open_runtime_dependencies_settings(self, component_id=""):
            self.runtime_components.append(component_id)

    host = _SettingsHost()
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())
    runtime.attach("settings_main_window", host)

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.open_settings",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert host.runtime_components == ["voice.local"]
    assert result.output_payload["component_id"] == "voice.local"


def test_runtime_dependency_repair_requires_confirmation_before_adapter_apply():
    installer = _FakeRuntimeDependencyInstaller()
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: installer,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.repair",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert installer.installed_targets == []


def test_runtime_dependency_repair_previews_install_targets():
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.repair",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["target_count"] == 1
    assert result.preview_payload["targets"][0]["component_id"] == "voice.local"
    assert result.preview_payload["payload_issues"] == []


def test_runtime_dependency_repair_apply_runs_installer_after_confirmation(qtbot):
    service = _FakeRuntimeDependencyService()
    installer = _FakeRuntimeDependencyInstaller()
    runtime = _runtime_with_adapter(
        service=service,
        installer_factory=lambda _service: installer,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.repair",
            input_payload={"component_id": "voice.local"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["state"] == "running"
    assert "install_result" not in result.output_payload
    job_id = result.output_payload["job_id"]
    adapter = runtime.action_router.adapters["runtime_dependencies"]
    qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
    terminal = _apply_reviewed(runtime, ActionRequest(
        kind="runtime_dependency.job_status", input_payload={"job_id": job_id},
    ))
    assert terminal.output_payload["state"] == "succeeded"
    assert terminal.output_payload["install_result"]["ok"] is True
    assert result.output_payload["context_summary"]["target_count"] == 1
    assert len(installer.installed_targets) == 1
    assert service.refresh_calls == 1


def test_runtime_dependency_repair_blocks_payload_issues():
    class _IssueInstaller(_FakeRuntimeDependencyInstaller):
        def validate_target_payloads(self, targets):
            del targets
            return (
                {
                    "component_id": "voice.local",
                    "code": "local_payload_missing",
                    "message": "payload missing",
                },
            )

    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: _IssueInstaller(),
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.repair",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.runtime_dependency.payload_issues"
    assert result.output_payload["context_summary"]["payload_issue_count"] == 1


def test_runtime_dependency_remove_local_requires_confirmation():
    installer = _FakeRuntimeDependencyInstaller()
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: installer,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.remove_local",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert installer.removed_targets == []


def test_runtime_dependency_remove_local_previews_targets():
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.remove_local",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["target_count"] == 1
    assert result.preview_payload["targets"][0]["component_id"] == "voice.local"
    assert result.preview_payload["remove_issues"] == []


def test_runtime_dependency_remove_local_apply_runs_installer_after_confirmation(qtbot):
    service = _FakeRuntimeDependencyService()
    installer = _FakeRuntimeDependencyInstaller()
    runtime = _runtime_with_adapter(
        service=service,
        installer_factory=lambda _service: installer,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.remove_local",
            input_payload={"component_id": "voice.local"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["state"] == "running"
    assert "remove_result" not in result.output_payload
    job_id = result.output_payload["job_id"]
    adapter = runtime.action_router.adapters["runtime_dependencies"]
    qtbot.waitUntil(lambda: not adapter._mutation_jobs.busy)
    terminal = _apply_reviewed(runtime, ActionRequest(
        kind="runtime_dependency.job_status", input_payload={"job_id": job_id},
    ))
    assert terminal.output_payload["state"] == "succeeded"
    assert terminal.output_payload["remove_result"]["ok"] is True
    assert result.output_payload["context_summary"]["target_count"] == 1
    assert len(installer.removed_targets) == 1
    assert service.refresh_calls == 1


def test_runtime_dependency_remove_local_blocks_validation_issues():
    class _IssueInstaller(_FakeRuntimeDependencyInstaller):
        def validate_remove_targets(self, targets, *, snapshot):
            del targets, snapshot
            return (
                {
                    "component_id": "voice.local",
                    "code": "local_remove_shared_group_requires_all_components",
                    "message": "shared group",
                },
            )

    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: _IssueInstaller(),
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.remove_local",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.runtime_dependency.remove_issues"
    assert result.output_payload["context_summary"]["remove_issue_count"] == 1


def test_runtime_dependency_download_external_pack_previews_plan():
    service = _FakeRuntimeDependencyService()
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(service=service, download_backend=backend)

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.download_external_pack",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["publication_version"] == "2026.06"
    assert result.preview_payload["context_summary"]["cache_archive_count"] == 1
    assert backend.preflight_calls


def test_runtime_dependency_download_external_pack_blocks_unsupported_component():
    runtime = _runtime_with_adapter(service=_FakeRuntimeDependencyService())

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.download_external_pack",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.runtime_dependency.external_pack_unsupported"


def test_runtime_dependency_download_external_pack_requires_confirmation():
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        download_backend=backend,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.download_external_pack",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert backend.download_calls == []


def test_runtime_dependency_download_external_pack_apply_downloads_and_saves_path():
    service = _FakeRuntimeDependencyService()
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(service=service, download_backend=backend)

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.download_external_pack",
            input_payload={"component_id": "ml.runtime"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert backend.download_calls
    assert service.external_payload_paths["ml.runtime"] == str(
        _FakeRuntimeDependencyDownloadResult.archive_path
    )
    assert result.output_payload["download_result"]["archive_path"].endswith("archive.zip")
    assert result.output_payload["context_summary"]["publication_version"] == "2026.06"


def test_runtime_dependency_explain_runtime_plan_summarizes_available_actions():
    service = _FakeRuntimeDependencyService()
    installer = _FakeRuntimeDependencyInstaller()
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(
        service=service,
        installer_factory=lambda _service: installer,
        download_backend=backend,
    )

    result = runtime.preview_action(ActionRequest(kind="runtime_dependency.explain_runtime_plan"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["component_count"] == 2
    assert result.preview_payload["context_summary"]["repair_ready_count"] == 1
    assert result.preview_payload["context_summary"]["remove_ready_count"] == 1
    assert result.preview_payload["context_summary"]["download_ready_count"] == 1


def test_runtime_dependency_open_log_path_opens_latest_log(monkeypatch, tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    latest = log_dir / "installer-runtime-20260618-120000.log"
    latest.write_text("log", encoding="utf-8")
    older = log_dir / "installer-runtime-20260618-110000.log"
    older.write_text("older", encoding="utf-8")

    opened = []
    monkeypatch.setattr(
        runtime_dependencies_adapter_module,
        "_runtime_dependency_logs_dir",
        lambda: log_dir,
    )
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        installer_factory=lambda _service: _FakeRuntimeDependencyInstaller(),
    )
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=_FakeRuntimeDependencyService(),
        path_opener=lambda path: opened.append(Path(path)) or True,
    )

    result = _apply_reviewed(runtime, ActionRequest(kind="runtime_dependency.open_log_path"))

    assert result.status is ActionStatus.APPLIED
    assert opened == [latest]
    assert result.output_payload["latest_log_path"] == str(latest)


def test_runtime_dependency_open_download_cache_opens_managed_folder(tmp_path):
    class _TmpCache:
        component_id = "ml.runtime"
        download_dir = tmp_path / "managed_cache"
        archive_paths = ()
        file_paths = ()
        sidecar_paths = ()
        temp_paths = ()
        total_size_bytes = 0

    class _TmpBackend(_FakeRuntimeDependencyDownloadBackend):
        def inspect_cache(self, *, component_id):
            assert component_id == "ml.runtime"
            return _TmpCache()

        def latest_archive_path(self, cache):
            del cache
            return None

    opened = []
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        download_backend=_TmpBackend(),
    )
    runtime.action_router.adapters["runtime_dependencies"] = RuntimeDependenciesAgentAdapter(
        settings_manager=runtime.settings_manager,
        service=_FakeRuntimeDependencyService(),
        download_backend=_TmpBackend(),
        path_opener=lambda path: opened.append(Path(path)) or True,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.open_download_cache",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert _TmpCache.download_dir.exists() is True
    assert opened == [_TmpCache.download_dir]
    assert result.output_payload["context_summary"]["path"] == str(_TmpCache.download_dir)


def test_runtime_dependency_use_downloaded_pack_requires_confirmation():
    service = _FakeRuntimeDependencyService()
    runtime = _runtime_with_adapter(service=service)

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.use_downloaded_pack",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert service.external_payload_paths == {}


def test_runtime_dependency_use_downloaded_pack_blocks_without_cached_archive():
    class _NoArchiveBackend(_FakeRuntimeDependencyDownloadBackend):
        def latest_archive_path(self, cache):
            del cache
            return None

    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        download_backend=_NoArchiveBackend(),
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.use_downloaded_pack",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.runtime_dependency.downloaded_pack_missing"


def test_runtime_dependency_use_downloaded_pack_apply_selects_latest_archive():
    service = _FakeRuntimeDependencyService()
    runtime = _runtime_with_adapter(service=service)

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.use_downloaded_pack",
            input_payload={"component_id": "ml.runtime"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert service.external_payload_paths["ml.runtime"] == str(
        _FakeRuntimeDependencyCache.archive_paths[0]
    )
    assert service.refresh_calls == 1
    assert result.output_payload["latest_archive_path"] == str(
        _FakeRuntimeDependencyCache.archive_paths[0]
    )


def test_runtime_dependency_clear_download_cache_requires_confirmation():
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(
        service=_FakeRuntimeDependencyService(),
        download_backend=backend,
    )

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.clear_download_cache",
            input_payload={"component_id": "ml.runtime"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert backend.clear_calls == []


def test_runtime_dependency_clear_download_cache_apply_clears_active_payload():
    service = _FakeRuntimeDependencyService()
    service.set_component_external_payload_path(
        "ml.runtime",
        str(_FakeRuntimeDependencyCache.archive_paths[0]),
    )
    backend = _FakeRuntimeDependencyDownloadBackend()
    runtime = _runtime_with_adapter(service=service, download_backend=backend)

    result = _apply_reviewed(runtime, 
        ActionRequest(
            kind="runtime_dependency.clear_download_cache",
            input_payload={"component_id": "ml.runtime"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert backend.clear_calls == ["ml.runtime"]
    assert service.external_payload_paths["ml.runtime"] == ""
    assert result.output_payload["cleared_external_payload"] is True
