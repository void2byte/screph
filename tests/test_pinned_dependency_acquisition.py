"""Pinned optional payload acquisition from an absent cache, without the network."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import subprocess
import zipfile

import pytest

from runtime.dependencies import pinned_acquisition as acq
from runtime.dependencies import pinned_acquisition_download as download
from runtime.dependencies.assets import RuntimeManagedAssetSpec
from runtime.dependencies.artifacts import RuntimeArtifactRequirement
from runtime.dependencies.installer import RuntimeDependencyInstaller, RuntimeDependencyInstallTarget
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.state_store import RuntimeDependencyComponentState
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET


class Operation:
    def __init__(self):
        self.paths = {}
        self.cancelled = False

    def checkpoint(self):
        if self.cancelled:
            raise RuntimeError("cancelled")

    def revalidate_destination(self, *, check_stop=True):
        if check_stop:
            self.checkpoint()

    def retain_path(self, path, *, cleanup):
        self.paths[path] = cleanup

    def release_path(self, path):
        self.paths[path](path)
        self.paths.pop(path)


@pytest.fixture
def payload(tmp_path, monkeypatch):
    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("demo_pkg.py", "VALUE = 1\n")
        archive.writestr("demo_pkg-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: demo-pkg\nVersion: 1.0\nLicense: MIT\n")
        archive.writestr("demo_pkg-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
    wheel_bytes, model = wheel.getvalue(), b"fixed model"
    resource = tmp_path / "resources"
    runtime = tmp_path / "runtime"
    resource.mkdir()
    runtime.mkdir()
    lock = resource / "neural.lock.txt"
    lock.write_text("demo-pkg==1.0 --hash=sha256:" + hashlib.sha256(wheel_bytes).hexdigest() + "\n")
    filename = "demo_pkg-1.0-py3-none-any.whl"
    wheel_url = "https://files.pythonhosted.org/packages/" + filename
    asset_url = "https://www.modelscope.cn/model.onnx"
    spec = RuntimeManagedAssetSpec(
        id="model", component_id="ocr.neural.runtime", title="Model", kind="file", filename="model.onnx",
        sha256=hashlib.sha256(model).hexdigest(), size_bytes=len(model),
        resource_path_parts=(str(resource / "missing-model.onnx"),),
        target_path_parts=("deps", "ocr", "neural", "model.onnx"), source_url=asset_url)
    target_path = runtime / "deps/venvs/ocr-neural-py312/Scripts/python.exe"
    target = RuntimeDependencyInstallTarget(
        "ocr.neural.runtime", "Neural OCR", "missing", RuntimeArtifactRequirement(
            "ocr.neural.runtime", wheelhouse_path_parts=(str(resource / "missing-wheelhouse"),),
            lockfile_path_parts=(str(lock),), managed_assets=(spec,),
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET), target_path=str(target_path),
        install_group="venv:ocr-neural-py312")
    metadata = {"urls": [{"filename": filename, "packagetype": "bdist_wheel", "url": wheel_url,
                          "size": len(wheel_bytes), "digests": {"sha256": hashlib.sha256(wheel_bytes).hexdigest()}}]}
    content = {wheel_url: wheel_bytes, asset_url: model}
    calls = []

    class Response(io.BytesIO):
        def __init__(self, url, data):
            super().__init__(data)
            self.url = url
            self.headers = {"Content-Length": str(len(data))}

    class Opener:
        def open(self, request, timeout):
            url = request.full_url
            calls.append(url)
            data = json.dumps(metadata).encode() if url.startswith("https://pypi.org/") else content[url]
            return Response(url, data)

    monkeypatch.setattr(download, "build_opener", lambda *_handlers: Opener())
    monkeypatch.setattr(acq, "get_runtime_data_dir", lambda: runtime)
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: runtime)
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_file", lambda *parts: runtime.joinpath(*parts))
    return target, content, calls, runtime


def test_absent_payload_is_acquired_verified_and_bound_then_reused_offline(payload):
    target, _content, calls, runtime = payload
    plan = acq.acquisition_plan(target)
    assert plan["network_required"] and not calls
    operation = Operation()
    bound = acq.acquire_target_payload(target, operation=operation)
    assert len(calls) == 3
    assert not operation.paths
    assert Path(bound.requirement.wheelhouse_path_parts[0]).is_relative_to(runtime)
    assert not RuntimeDependencyInstaller(log=RuntimeDependencyInstallLog(runtime / "test.log")).validate_target_payloads((bound,))
    assert acq.acquisition_plan(target)["cache_ready"]
    assert not acq.acquisition_plan(target)["network_required"]
    acq.acquire_target_payload(target, operation=operation)
    assert len(calls) == 3


def test_tampered_download_never_promotes_cache(payload):
    target, content, _calls, _runtime = payload
    content[next(url for url in content if url.endswith("model.onnx"))] = b"bad content"
    plan = acq.acquisition_plan(target)
    with pytest.raises(download.PinnedAcquisitionError, match="acquisition_(size|digest)_mismatch"):
        acq.acquire_target_payload(target, operation=Operation())
    root = Path(plan["cache_path"])
    assert not root.exists()
    assert not list(root.parent.glob("*.part"))
    assert not list(root.parent.glob(".*.part"))


def test_committed_cache_corruption_is_a_blocker(payload):
    target, _content, _calls, _runtime = payload
    bound = acq.acquire_target_payload(target, operation=Operation())
    Path(bound.requirement.managed_assets[0].resource_path_parts[0]).write_bytes(b"corrupt")
    with pytest.raises(download.PinnedAcquisitionError, match="acquisition_cache_invalid"):
        acq.acquisition_plan(target)


def test_cancel_removes_all_unpublished_payload_bytes(payload, monkeypatch):
    target, _content, _calls, _runtime = payload
    operation = Operation()
    original = acq.transfer
    def cancel_after_first_file(*args, **kwargs):
        result = original(*args, **kwargs)
        operation.cancelled = True
        return result
    monkeypatch.setattr(acq, "transfer", cancel_after_first_file)
    plan = acq.acquisition_plan(target)
    with pytest.raises(RuntimeError, match="cancelled"):
        acq.acquire_target_payload(target, operation=operation)
    assert not operation.paths
    assert not list(Path(plan["cache_path"]).parent.iterdir())


def test_preview_defers_missing_bytes_but_preserves_tamper_and_lock_blockers(payload):
    target, _content, calls, _runtime = payload
    issues = [{"component_id": target.component_id, "code": code} for code in (
        "local_wheelhouse_missing", "local_asset_missing", "local_asset_hash_mismatch", "local_lockfile_missing")]
    assert [x["code"] for x in acq.acquisition_preview_issues(target, issues)] == [
        "local_asset_hash_mismatch", "local_lockfile_missing"]
    assert not calls
    Path(target.requirement.lockfile_path_parts[0]).unlink()
    with pytest.raises(download.PinnedAcquisitionError, match="local_lockfile_missing"):
        acq.acquisition_plan(target)


def test_replaced_staging_is_retained_as_cleanup_incomplete(payload, monkeypatch):
    target, _content, _calls, _runtime = payload
    operation = Operation()
    displaced = []
    def replace_staging(*args, **kwargs):
        staging = next(iter(operation.paths))
        original = staging.with_name(staging.name + ".original")
        staging.rename(original)
        staging.mkdir()
        (staging / "foreign.txt").write_text("keep")
        displaced.append((staging, original))
        operation.cancelled = True
        operation.checkpoint()
    monkeypatch.setattr(acq, "transfer", replace_staging)
    with pytest.raises(download.PinnedAcquisitionError, match="install_staging_identity_changed"):
        acq.acquire_target_payload(target, operation=operation)
    staging, original = displaced[0]
    assert (staging / "foreign.txt").read_text() == "keep"
    assert original.is_dir()
    assert staging in operation.paths


@pytest.mark.parametrize("url", ["http://pypi.org/x", "https://evil.example/x", "https://pypi.org@evil.example/x", "https://pypi.org:444/x"])
def test_sources_and_redirects_require_exact_https_hosts(url):
    with pytest.raises(download.PinnedAcquisitionError, match="acquisition_source_untrusted"):
        download.validate_url(url, ("pypi.org",))
    with pytest.raises(download.PinnedAcquisitionError, match="acquisition_source_untrusted"):
        download._Redirects(("pypi.org",)).redirect_request(None, None, 302, "", {}, url)


def test_wrong_platform_wheel_is_not_selected_even_with_matching_hash(payload, monkeypatch):
    target, _content, _calls, _runtime = payload
    package = acq.acquisition_plan(target)["packages"][0]
    monkeypatch.setattr(acq, "fetch_metadata", lambda *_a, **_kw: {"urls": [{
        "filename": "demo_pkg-1.0-cp312-cp312-manylinux_2_17_x86_64.whl", "packagetype": "bdist_wheel",
        "url": "https://files.pythonhosted.org/wrong.whl", "size": 10,
        "digests": {"sha256": package["sha256"]}}]})
    with pytest.raises(download.PinnedAcquisitionError, match="acquisition_pinned_wheel_unavailable"):
        acq.acquire_target_payload(target, operation=Operation())


def test_existing_install_owner_acquires_only_after_destination_admission(payload, monkeypatch):
    target, _content, calls, runtime = payload
    installer = RuntimeDependencyInstaller(log=RuntimeDependencyInstallLog(runtime / "install.log"))
    state = RuntimeDependencyComponentState(
        id=target.component_id, title=target.title, group="ocr", feature_gate="ocr",
        selected_source="local", effective_source="local", status="missing", local_status="missing",
        global_status="unavailable", path=target.target_path, local_path=target.target_path, enabled=True)
    seen = []
    def installed(bound, **kwargs):
        assert calls and installer._operation.python_destinations
        installer._operation.revalidate_destination()
        assert Path(bound.requirement.wheelhouse_path_parts[0]).is_relative_to(runtime)
        seen.append(bound)
    monkeypatch.setattr(installer, "_install_target", installed)
    monkeypatch.setattr(installer, "_smoke_test_target", lambda *a, **kw: None)
    result = installer.install_targets((target,), component_states={target.component_id: state})
    assert result.ok, result.errors
    assert len(seen) == 1


@pytest.mark.build_tooling
def test_default_packaging_excludes_neural_payload_but_keeps_lock_metadata():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "scripts/hybrid_component_manifest.json").read_text(encoding="utf8"))
    component = next(c for c in manifest["components"] if c["id"] == "com.screph.boteye.dependencies")
    assert "ocr.neural.runtime" in component["dependency_wheelhouse_exclude_components"]
    assert "ocr/neural" in component["dependency_asset_exclude_dirs"]
    assert component["dependency_lock_root"] == "requirements/runtime/dependencies"


@pytest.mark.build_tooling
def test_actual_asset_copier_skips_neural_directory_and_preserves_other_assets(tmp_path):
    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "source"
    (source / "ocr/neural").mkdir(parents=True)
    (source / "ocr/neural/model.onnx").write_bytes(b"heavy model")
    (source / "ocr/tesseract.zip").write_bytes(b"ordinary payload")
    harness = tmp_path / "assets.ps1"
    harness.write_text(r'''
param($RepoRoot, $AssetRoot, $Target)
$ErrorActionPreference = 'Stop'
function Get-OptionalString($ObjectValue, $PropertyName, $Default) {
    if ($ObjectValue.PSObject.Properties.Name -contains $PropertyName) { return $ObjectValue.$PropertyName }; return $Default
}
function Get-OptionalStringArray($ObjectValue, $PropertyName) { return @($ObjectValue.$PropertyName) }
function Resolve-RepoRelativePath($RepoRoot, $PathValue) { return $PathValue }
function Initialize-Directory($PathValue) { New-Item -ItemType Directory -Force $PathValue | Out-Null }
function Get-RelativePathFromBase($BaseDir, $PathValue) { return $PathValue.Substring($BaseDir.Length + 1) }
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $RepoRoot 'scripts/prepare_ifw_packages.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
$definition = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Copy-OptionalRuntimeDependencyAssetPayload' }, $false)
Invoke-Expression $definition.Extent.Text
$manifest = Get-Content -Raw (Join-Path $RepoRoot 'scripts/hybrid_component_manifest.json') | ConvertFrom-Json
$component = $manifest.components | Where-Object { $_.id -eq 'com.screph.boteye.dependencies' }
$component.dependency_asset_root = $AssetRoot
Copy-OptionalRuntimeDependencyAssetPayload -Component $component -RepoRoot $RepoRoot -ComponentDir $Target -RequirePayload $true

# The default wheelhouse copier must exclude the entire optional environment,
# even when a populated build cache is present. Wheel validation is outside
# this test's scope, while the real directory-selection/copy logic runs here.
function Invoke-TestPython { $global:LASTEXITCODE = 0 }
$PythonExe = 'Invoke-TestPython'
function Invoke-RobocopyCopy($From, $To) {
    Initialize-Directory $To
    Copy-Item -LiteralPath (Join-Path $From 'payload.whl') -Destination $To
}
$definition = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Copy-RuntimeDependencyWheelhouses' }, $false)
Invoke-Expression $definition.Extent.Text
$wheelRoot = Join-Path $AssetRoot 'wheel-inputs'
foreach ($componentId in @('cv.runtime', 'ocr.neural.runtime')) {
    Initialize-Directory (Join-Path $wheelRoot $componentId)
    Set-Content -LiteralPath (Join-Path $wheelRoot "$componentId/payload.whl") -Value 'test wheel bytes'
}
Copy-RuntimeDependencyWheelhouses -WheelhouseRoot $wheelRoot -TargetDir (Join-Path $Target 'wheels') `
    -RepoRoot $RepoRoot -LockRoot $AssetRoot `
    -ExcludeComponents $component.dependency_wheelhouse_exclude_components -RequirePayload $true
''', encoding="utf8")
    completed = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
        str(harness), str(root), str(source), str(tmp_path / "target")],
        capture_output=True, text=True, encoding="utf8", errors="replace", timeout=30)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    files = [p.name for p in (tmp_path / "target").rglob("*") if p.is_file()]
    assert sorted(files) == ["payload.whl", "tesseract.zip"]
    assert (tmp_path / "target/wheels/cv.runtime/payload.whl").is_file()
    assert not (tmp_path / "target/wheels/ocr.neural.runtime").exists()
