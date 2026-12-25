"""Detached CMS/PKCS#7 signature helpers for runtime dependency artifacts."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence


DEFAULT_SIGNATURE_SUFFIX = ".p7s"
DEFAULT_METADATA_SUFFIX = ".signature.json"


class DetachedSignatureError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_signature_path(content_path: Path) -> Path:
    return Path(f"{content_path}{DEFAULT_SIGNATURE_SUFFIX}")


def default_metadata_path(content_path: Path) -> Path:
    return Path(f"{content_path}{DEFAULT_METADATA_SUFFIX}")


def has_detached_signature_trust_anchor(
    *,
    expected_signer_thumbprint: str = "",
    require_trusted_chain: bool = False,
) -> bool:
    return bool(require_trusted_chain or str(expected_signer_thumbprint or "").strip())


def _utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_json_object(path: Path) -> Mapping[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise DetachedSignatureError(f"Invalid JSON file: {path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise DetachedSignatureError(f"JSON root must be an object: {path}")
    return payload


def _run_powershell_json(
    script: str,
    args: Sequence[str],
    *,
    powershell_exe: str = "powershell",
) -> Mapping[str, Any]:
    import tempfile
    import os

    
    fd, script_path = tempfile.mkstemp(suffix=".ps1", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(script)
        completed = subprocess.run(
            [
                powershell_exe,
                "-NoLogo",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script_path,
                *args,
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
        )
    finally:
        try:
            os.remove(script_path)
        except OSError:
            pass
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "").strip()
        raise DetachedSignatureError(message or "PowerShell CMS command failed.")
    try:
        payload = json.loads(completed.stdout)
    except Exception as exc:
        raise DetachedSignatureError(
            f"PowerShell CMS command returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(payload, Mapping):
        raise DetachedSignatureError("PowerShell CMS command returned non-object JSON.")
    return payload


SIGN_SCRIPT = r"""
param(
    [string]$ContentPath,
    [string]$SignaturePath,
    [string]$CertificateThumbprint,
    [string]$CertificateFile,
    [string]$PasswordEnvVar
)
$ErrorActionPreference = 'Stop'

function Add-CmsAssembly() {
    $loaded = $false
    foreach ($assemblyName in @("System.Security.Cryptography.Pkcs", "System.Security")) {
        try {
            Add-Type -AssemblyName $assemblyName -ErrorAction Stop
            $loaded = $true
            break
        }
        catch {
        }
    }
    if (-not $loaded) {
        throw "Unable to load CMS signing assemblies."
    }
}

function Resolve-Certificate([string]$Thumbprint, [string]$PfxPath, [string]$PasswordEnvVar) {
    if (-not [string]::IsNullOrWhiteSpace($Thumbprint)) {
        $normalized = $Thumbprint.Replace(" ", "").ToUpperInvariant()
        foreach ($storePath in @("Cert:\CurrentUser\My", "Cert:\LocalMachine\My")) {
            $cert = Get-ChildItem -Path $storePath -ErrorAction SilentlyContinue |
                Where-Object { $_.Thumbprint.Replace(" ", "").ToUpperInvariant() -eq $normalized } |
                Select-Object -First 1
            if ($null -ne $cert) {
                return $cert
            }
        }
        throw "Signing certificate thumbprint not found in CurrentUser/LocalMachine My stores: $Thumbprint"
    }
    if (-not [string]::IsNullOrWhiteSpace($PfxPath)) {
        if (-not (Test-Path -LiteralPath $PfxPath -PathType Leaf)) {
            throw "Signing certificate file not found: $PfxPath"
        }
        $password = ""
        if (-not [string]::IsNullOrWhiteSpace($PasswordEnvVar)) {
            $password = [string][System.Environment]::GetEnvironmentVariable($PasswordEnvVar)
        }
        return [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
            $PfxPath,
            $password,
            [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet
        )
    }
    throw "Detached signature requires a certificate thumbprint or PFX file."
}

Add-CmsAssembly
$cert = Resolve-Certificate -Thumbprint $CertificateThumbprint -PfxPath $CertificateFile -PasswordEnvVar $PasswordEnvVar
if (-not $cert.HasPrivateKey) {
    throw "Signing certificate has no private key: $($cert.Subject)"
}
$contentBytes = [System.IO.File]::ReadAllBytes($ContentPath)
$contentInfo = [System.Security.Cryptography.Pkcs.ContentInfo]::new($contentBytes)
$signedCms = [System.Security.Cryptography.Pkcs.SignedCms]::new($contentInfo, $true)
$signer = [System.Security.Cryptography.Pkcs.CmsSigner]::new($cert)
$signer.IncludeOption = [System.Security.Cryptography.X509Certificates.X509IncludeOption]::EndCertOnly
$signedCms.ComputeSignature($signer)
[System.IO.File]::WriteAllBytes($SignaturePath, $signedCms.Encode())
[ordered]@{
    signer_subject = [string]$cert.Subject
    signer_thumbprint = [string]$cert.Thumbprint
    certificate_not_before_utc = $cert.NotBefore.ToUniversalTime().ToString("o")
    certificate_not_after_utc = $cert.NotAfter.ToUniversalTime().ToString("o")
} | ConvertTo-Json -Compress
"""


VERIFY_SCRIPT = r"""
param(
    [string]$ContentPath,
    [string]$SignaturePath,
    [string]$ExpectedThumbprint,
    [string]$RequireTrustedChain
)
$ErrorActionPreference = 'Stop'

function Add-CmsAssembly() {
    $loaded = $false
    foreach ($assemblyName in @("System.Security.Cryptography.Pkcs", "System.Security")) {
        try {
            Add-Type -AssemblyName $assemblyName -ErrorAction Stop
            $loaded = $true
            break
        }
        catch {
        }
    }
    if (-not $loaded) {
        throw "Unable to load CMS signing assemblies."
    }
}

Add-CmsAssembly
$contentBytes = [System.IO.File]::ReadAllBytes($ContentPath)
$signatureBytes = [System.IO.File]::ReadAllBytes($SignaturePath)
$contentInfo = [System.Security.Cryptography.Pkcs.ContentInfo]::new($contentBytes)
$signedCms = [System.Security.Cryptography.Pkcs.SignedCms]::new($contentInfo, $true)
$signedCms.Decode($signatureBytes)
$signedCms.CheckSignature($true)
if ($signedCms.SignerInfos.Count -lt 1) {
    throw "CMS signature has no signer."
}
$signerInfo = $signedCms.SignerInfos | Select-Object -First 1
$cert = $signerInfo.Certificate
if ($null -eq $cert) {
    if ($signedCms.Certificates.Count -lt 1) {
        throw "CMS signature has no signer certificate."
    }
    $cert = $signedCms.Certificates | Select-Object -First 1
}
$thumbprint = [string]$cert.Thumbprint
if (-not [string]::IsNullOrWhiteSpace($ExpectedThumbprint)) {
    $actual = $thumbprint.Replace(" ", "").ToUpperInvariant()
    $expected = $ExpectedThumbprint.Replace(" ", "").ToUpperInvariant()
    if ($actual -ne $expected) {
        throw "CMS signer thumbprint mismatch: expected $ExpectedThumbprint, got $thumbprint"
    }
}
$chain_status = "not_checked"
if ($RequireTrustedChain -eq "true") {
    $chain = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
    $trusted = $chain.Build($cert)
    if (-not $trusted) {
        $messages = @($chain.ChainStatus | ForEach-Object { $_.StatusInformation.Trim() }) -join "; "
        throw "CMS signer certificate chain is not trusted: $messages"
    }
    $chain_status = "trusted"
}
[ordered]@{
    signature_status = "valid"
    chain_status = $chain_status
    signer_subject = [string]$cert.Subject
    signer_thumbprint = $thumbprint
    certificate_not_before_utc = $cert.NotBefore.ToUniversalTime().ToString("o")
    certificate_not_after_utc = $cert.NotAfter.ToUniversalTime().ToString("o")
} | ConvertTo-Json -Compress
"""


def sign_detached_content(
    *,
    content_path: Path,
    signature_format: str,
    content_filename_key: str,
    content_sha256_key: str,
    signature_path: Path | None = None,
    metadata_path: Path | None = None,
    certificate_thumbprint: str = "",
    certificate_file: str = "",
    password_env_var: str = "SCREPH_SIGNING_PFX_PASSWORD",
    powershell_exe: str = "powershell",
) -> Path:
    content_path = content_path.resolve(strict=False)
    signature_path = signature_path or default_signature_path(content_path)
    metadata_path = metadata_path or default_metadata_path(content_path)
    if not content_path.is_file():
        raise DetachedSignatureError(f"Signed content is missing: {content_path}")
    signature_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    signer_payload = _run_powershell_json(
        SIGN_SCRIPT,
        [
            str(content_path),
            str(signature_path),
            certificate_thumbprint,
            certificate_file,
            password_env_var,
        ],
        powershell_exe=powershell_exe,
    )
    metadata = {
        "schema_version": 1,
        "format": signature_format,
        "generated_at_utc": _utc_timestamp(),
        content_filename_key: content_path.name,
        content_sha256_key: sha256_file(content_path),
        "signature_filename": signature_path.name,
        "signature_size_bytes": signature_path.stat().st_size,
        "signature_sha256": sha256_file(signature_path),
        "signature_type": "cms-detached-pkcs7",
        **dict(signer_payload),
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return signature_path


def verify_detached_content_signature(
    *,
    content_path: Path,
    signature_format: str,
    content_filename_key: str,
    content_sha256_key: str,
    signature_path: Path | None = None,
    metadata_path: Path | None = None,
    expected_signer_thumbprint: str = "",
    require_trusted_chain: bool = False,
    powershell_exe: str = "powershell",
) -> dict[str, Any]:
    content_path = content_path.resolve(strict=False)
    signature_path = signature_path or default_signature_path(content_path)
    metadata_path = metadata_path or default_metadata_path(content_path)
    if not content_path.is_file():
        raise DetachedSignatureError(f"Signed content is missing: {content_path}")
    if not signature_path.is_file():
        raise DetachedSignatureError(f"Detached signature is missing: {signature_path}")
    if not metadata_path.is_file():
        raise DetachedSignatureError(
            f"Detached signature metadata is missing: {metadata_path}"
        )
    metadata = _read_json_object(metadata_path)
    if int(metadata.get("schema_version") or 0) != 1:
        raise DetachedSignatureError(
            f"Unsupported detached signature metadata schema: {metadata_path}"
        )
    if str(metadata.get("format") or "") != signature_format:
        raise DetachedSignatureError(
            f"Unsupported detached signature metadata format: {metadata_path}"
        )
    if str(metadata.get(content_filename_key) or "") != content_path.name:
        raise DetachedSignatureError(
            f"Detached signature metadata filename mismatch: {metadata_path}"
        )
    if str(metadata.get(content_sha256_key) or "").lower() != sha256_file(content_path):
        raise DetachedSignatureError(
            f"Detached signature metadata content hash mismatch: {metadata_path}"
        )
    if str(metadata.get("signature_filename") or "") != signature_path.name:
        raise DetachedSignatureError(
            f"Detached signature metadata signature filename mismatch: {metadata_path}"
        )
    if int(metadata.get("signature_size_bytes") or -1) != signature_path.stat().st_size:
        raise DetachedSignatureError(
            f"Detached signature metadata signature size mismatch: {metadata_path}"
        )
    if str(metadata.get("signature_sha256") or "").lower() != sha256_file(signature_path):
        raise DetachedSignatureError(
            f"Detached signature metadata signature hash mismatch: {metadata_path}"
        )
    live = _run_powershell_json(
        VERIFY_SCRIPT,
        [
            str(content_path),
            str(signature_path),
            expected_signer_thumbprint,
            "true" if require_trusted_chain else "false",
        ],
        powershell_exe=powershell_exe,
    )
    return {
        "ok": True,
        "content_sha256": sha256_file(content_path),
        "signature_sha256": sha256_file(signature_path),
        "metadata": dict(metadata),
        "live_signature": dict(live),
    }
