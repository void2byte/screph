"""Tiny real ZIPs with synthetic signature metadata, never signing evidence."""

import hashlib
import json
from pathlib import Path
import zipfile

from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from runtime.pack_metadata import ARCHIVE_FORMAT, PACK_FORMAT, pack_envelope, target_path_segment


WINDOWS_TARGET = WINDOWS_CPYTHON_312_CPU_TARGET
WINDOWS_TARGET_SEGMENT = target_path_segment(WINDOWS_TARGET)


def write_signed_pack_stub(
    directory: Path, *, target=WINDOWS_TARGET,
    certificate_not_before_utc="2026-01-01T00:00:00Z",
    certificate_not_after_utc="2099-01-01T00:00:00Z",
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    inner = json.dumps({**pack_envelope(PACK_FORMAT, target), "component_id": "ml.runtime"}).encode()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", inner)
    archive_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    sidecar = {
        **pack_envelope(ARCHIVE_FORMAT, target), "component_id": "ml.runtime",
        "archive_filename": path.name, "archive_size_bytes": path.stat().st_size,
        "archive_sha256": archive_hash, "unpacked_manifest_sha256": hashlib.sha256(inner).hexdigest(),
        "lock_sha256": "1" * 64, "wheel_count": 1, "wheelhouse_size_bytes": 3,
        "sbom_package_count": 1, "sbom_wheelhouse_size_bytes": 3,
    }
    Path(f"{path}.manifest.json").write_text(json.dumps(sidecar), encoding="utf-8")
    Path(f"{path}.sha256").write_text(f"{archive_hash}  {path.name}\n", encoding="utf-8")
    signature = Path(f"{path}.p7s")
    signature.write_bytes(b"signature")
    Path(f"{path}.signature.json").write_text(json.dumps({
        "schema_version": 1, "format": "screph-runtime-dependency-external-pack-archive-signature",
        "archive_filename": path.name, "archive_sha256": archive_hash,
        "signature_filename": signature.name, "signature_size_bytes": signature.stat().st_size,
        "signature_sha256": hashlib.sha256(signature.read_bytes()).hexdigest(),
        "signature_type": "cms-detached-pkcs7", "signer_subject": "CN=Screph Test",
        "signer_thumbprint": "ABC", "certificate_not_before_utc": certificate_not_before_utc,
        "certificate_not_after_utc": certificate_not_after_utc,
    }), encoding="utf-8")
    return path
