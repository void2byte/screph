from dataclasses import replace

import pytest

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_ai_agent_runtime_dependencies_live import (
    _FakeRuntimeDependencyDownloadBackend, _FakeRuntimeDependencyInstaller,
    _FakeRuntimeDependencyService, _FakeSettingsManager,
)


def adapter_fixture():
    service = _FakeRuntimeDependencyService()
    backend = _FakeRuntimeDependencyDownloadBackend()
    adapter = RuntimeDependenciesAgentAdapter(settings_manager=_FakeSettingsManager(),
        service=service, download_backend=backend,
        installer_factory=lambda _service: _FakeRuntimeDependencyInstaller())
    return adapter, service, backend


def proposal(adapter, kind, component="ml.runtime"):
    spec = build_default_action_registry().get(kind)
    request = ActionRequest(kind, input_payload={"component_id": component})
    preview = adapter.preview(request, spec)
    assert preview.status == ActionStatus.PREVIEW and preview.preview_token
    return spec, replace(request, confirmed=True, preview_token=preview.preview_token)


def test_runtime_change_requires_exact_single_use_preview():
    adapter, service, _backend = adapter_fixture()
    spec, request = proposal(adapter, "runtime_dependency.use_downloaded_pack")
    assert not service.external_payload_paths
    missing = adapter.apply(replace(request, preview_token=""), spec)
    assert missing.status == ActionStatus.BLOCKED
    assert not service.external_payload_paths
    assert adapter.apply(request, spec).status == ActionStatus.APPLIED
    assert service.external_payload_paths["ml.runtime"]
    assert adapter.apply(request, spec).status == ActionStatus.BLOCKED
    assert service.refresh_calls == 1


@pytest.mark.parametrize("change", ["policy", "snapshot", "signer"])
def test_changed_runtime_owner_scope_never_launches_an_operation(change):
    adapter, service, backend = adapter_fixture()
    kind = "runtime_dependency.download_external_pack" if change == "signer" else "runtime_dependency.repair"
    spec, request = proposal(adapter, kind, "ml.runtime" if change == "signer" else "voice.local")
    if change == "policy":
        service._policy["voice.local"]["external_payload_path"] = "changed.zip"
    elif change == "snapshot":
        service.snapshot = replace(service.snapshot, last_probe_at="changed")
    else:
        service.ml_pack_expected_signer_thumbprint = "DIFFERENT"
    result = adapter.apply(request, spec)
    assert result.status == ActionStatus.BLOCKED
    assert result.error_code == "agent.platform_preview_stale"
    assert adapter._mutation_jobs is None
    assert not backend.download_calls
