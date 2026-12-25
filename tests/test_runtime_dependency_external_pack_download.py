import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from runtime.dependencies import external_pack_download as module
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from runtime.pack_metadata import ARCHIVE_FORMAT, ARCHIVE_SIGNATURE_FORMAT, PUBLICATION_FORMAT, pack_envelope


def _write_pack_archive(source_dir: Path, filename: str = "ml-pack.zip") -> Path:
    archive_path = source_dir / filename
    archive_path.write_bytes(b"zip")
    manifest_path = Path(f"{archive_path}.manifest.json")
    manifest_path.write_text(
        json.dumps(
            {
                **pack_envelope(ARCHIVE_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "format": "screph-runtime-dependency-external-pack-archive",
                "archive_filename": archive_path.name,
                "archive_size_bytes": archive_path.stat().st_size,
                "archive_sha256": "0" * 64,
                "lock_sha256": "1" * 64,
                "wheel_count": 1,
                "wheelhouse_size_bytes": 3,
                "sbom_package_count": 1,
            }
        ),
        encoding="utf-8",
    )
    Path(f"{archive_path}.sha256").write_text(
        "0" * 64 + f"  {archive_path.name}\n",
        encoding="utf-8",
    )
    Path(f"{archive_path}.p7s").write_bytes(b"signature")
    Path(f"{archive_path}.signature.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "format": ARCHIVE_SIGNATURE_FORMAT,
                "archive_filename": archive_path.name,
                "archive_sha256": "0" * 64,
                "signature_filename": archive_path.name + ".p7s",
                "signature_size_bytes": 9,
                "signature_sha256": "2" * 64,
                "signature_type": "cms-detached-pkcs7",
            }
        ),
        encoding="utf-8",
    )
    return archive_path


def _write_publication_manifest(archive_path: Path, *, archive_url: str = "") -> Path:
    archive_url = archive_url or archive_path.as_uri()
    manifest_path = archive_path.parent / "publication.json"
    manifest_path.write_text(
        json.dumps(
            {
                **pack_envelope(PUBLICATION_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "version": "1.0.0",
                "channel": "stable",
                "archive_url": archive_url,
                "archive": {
                    "filename": archive_path.name,
                    "size_bytes": archive_path.stat().st_size,
                    "sha256": "0" * 64,
                    "url": archive_url,
                },
                "sidecars": {
                    "manifest": {
                        "filename": archive_path.name + ".manifest.json",
                        "size_bytes": 1,
                        "sha256": "1" * 64,
                        "url": archive_url + ".manifest.json",
                    },
                    "sha256": {
                        "filename": archive_path.name + ".sha256",
                        "size_bytes": 1,
                        "sha256": "2" * 64,
                        "url": archive_url + ".sha256",
                    },
                    "signature": {
                        "filename": archive_path.name + ".p7s",
                        "size_bytes": 1,
                        "sha256": "3" * 64,
                        "url": archive_url + ".p7s",
                    },
                    "signature_metadata": {
                        "filename": archive_path.name + ".signature.json",
                        "size_bytes": 1,
                        "sha256": "4" * 64,
                        "url": archive_url + ".signature.json",
                    },
                },
                "signature": {
                    "type": "cms-detached-pkcs7",
                    "required": True,
                    "trusted_chain_required": False,
                    "expected_signer_thumbprint": "ABC",
                    "signer_subject": "CN=Screph Test",
                    "signer_thumbprint": "ABC",
                    "certificate_not_before_utc": "2026-01-01T00:00:00Z",
                    "certificate_not_after_utc": "2027-01-01T00:00:00Z",
                },
                "archive_manifest": {
                    "format": "screph-runtime-dependency-external-pack-archive",
                    "archive_filename": archive_path.name,
                    "archive_sha256": "0" * 64,
                    "archive_size_bytes": archive_path.stat().st_size,
                    "wheel_count": 1,
                    "wheelhouse_size_bytes": 3,
                    "lock_sha256": "1" * 64,
                },
                "sbom": {
                    "package_count": 1,
                    "wheelhouse_size_bytes": 3,
                },
            }
        ),
        encoding="utf-8",
    )
    return manifest_path


def test_external_pack_download_fetches_signed_sidecars(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    download_dir = tmp_path / "downloads"
    source_dir.mkdir()
    archive_path = _write_pack_archive(source_dir)
    captured: dict[str, object] = {}

    def fake_verify(**kwargs):
        captured["signature_kwargs"] = kwargs
        return {
            "ok": True,
            "live_signature": {"signer_thumbprint": "ABC"},
        }

    def fake_validate(_self, targets):
        captured["targets"] = tuple(targets)
        return ()

    monkeypatch.setattr(module, "verify_detached_content_signature", fake_verify)
    monkeypatch.setattr(
        module.RuntimeDependencyInstaller,
        "validate_target_payloads",
        fake_validate,
    )

    result = module.download_external_pack_archive(
        archive_url=archive_path.as_uri(),
        download_dir=download_dir,
        expected_signer_thumbprint="ABC",
        require_trusted_chain=True,
    )

    assert result.archive_path.name == archive_path.name
    assert result.archive_path.parent.parent == download_dir
    assert result.archive_path.is_file()
    assert Path(f"{result.archive_path}.manifest.json").is_file()
    assert Path(f"{result.archive_path}.sha256").is_file()
    assert Path(f"{result.archive_path}.p7s").is_file()
    assert Path(f"{result.archive_path}.signature.json").is_file()
    signature_kwargs = captured["signature_kwargs"]
    assert signature_kwargs["content_path"].name == archive_path.name
    assert signature_kwargs["expected_signer_thumbprint"] == "ABC"
    assert signature_kwargs["require_trusted_chain"] is True
    targets = captured["targets"]
    assert targets[0].component_id == "ml.runtime"
    assert targets[0].external_payload_path.endswith(archive_path.name)


def test_external_pack_download_rejects_plain_http():
    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="require https",
    ):
        module.download_external_pack_archive(
            archive_url="http://example.invalid/ml-pack.zip",
        )


def test_external_pack_download_requires_trust_anchor(tmp_path):
    archive_path = tmp_path / "ml-pack.zip"
    archive_path.write_bytes(b"zip")

    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="signature policy is incomplete",
    ):
        module.download_external_pack_archive(
            archive_url=archive_path.as_uri(),
            download_dir=tmp_path / "downloads",
            expected_signer_thumbprint="",
            require_trusted_chain=False,
        )


def test_external_pack_download_respects_early_cancellation(tmp_path):
    archive_path = tmp_path / "ml-pack.zip"
    archive_path.write_bytes(b"zip")

    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="canceled",
    ):
        module.download_external_pack_archive(
            archive_url=archive_path.as_uri(),
            download_dir=tmp_path / "downloads",
            expected_signer_thumbprint="ABC",
            require_trusted_chain=False,
            cancellation_callback=lambda: True,
        )

    assert not (tmp_path / "downloads" / archive_path.name).exists()


def test_external_pack_publication_manifest_preflight_reads_adjacent_json(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    archive_path = _write_pack_archive(source_dir)
    _write_publication_manifest(archive_path)

    payload = module.fetch_external_pack_publication_manifest(
        archive_url=archive_path.as_uri(),
        expected_signer_thumbprint="ABC",
        require_trusted_chain=False,
    )

    assert payload.manifest_url.endswith("/publication.json")
    assert payload.version == "1.0.0"
    assert payload.channel == "stable"
    assert payload.archive_size_bytes == 3
    assert payload.sidecars_size_bytes == 4
    assert payload.download_cache_size_bytes == 7
    assert payload.signature_signer_thumbprint == "ABC"
    assert payload.signature_signer_subject == "CN=Screph Test"
    assert payload.sbom_package_count == 1


def test_external_pack_publication_manifest_accepts_manifest_url_pointer(tmp_path):
    version_dir = tmp_path / "version"
    latest_dir = tmp_path / "latest"
    version_dir.mkdir()
    latest_dir.mkdir()
    archive_path = _write_pack_archive(version_dir)
    manifest_path = _write_publication_manifest(archive_path)
    latest_manifest = latest_dir / "publication.json"
    latest_manifest.write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")

    payload = module.fetch_external_pack_publication_manifest(
        archive_url=latest_manifest.as_uri(),
        expected_signer_thumbprint="ABC",
        require_trusted_chain=False,
    )

    assert payload.manifest_url == latest_manifest.as_uri()
    assert payload.archive_url == archive_path.as_uri()
    assert payload.archive_filename == archive_path.name


def test_external_pack_publication_manifest_rejects_url_mismatch(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    archive_path = _write_pack_archive(source_dir)
    _write_publication_manifest(
        archive_path,
        archive_url="file:///wrong/ml-pack.zip",
    )

    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="archive_url does not match",
    ):
        module.fetch_external_pack_publication_manifest(
            archive_url=archive_path.as_uri(),
            expected_signer_thumbprint="ABC",
            require_trusted_chain=False,
        )


def test_external_pack_publication_manifest_rejects_signer_mismatch(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    archive_path = _write_pack_archive(source_dir)
    _write_publication_manifest(archive_path)

    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="signer thumbprint does not match",
    ):
        module.fetch_external_pack_publication_manifest(
            archive_url=archive_path.as_uri(),
            expected_signer_thumbprint="DEF",
            require_trusted_chain=False,
        )


def test_external_pack_download_cache_inspect_and_clear(tmp_path):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    archive_path = download_dir / "ml-pack.zip"
    archive_path.write_bytes(b"zip")
    Path(f"{archive_path}.manifest.json").write_bytes(b"manifest")
    temp_dir = download_dir / ".ml-pack.zip.download_tmp"
    temp_dir.mkdir()
    (temp_dir / "partial").write_bytes(b"partial")

    cache = module.inspect_external_pack_download_cache(
        download_dir=download_dir,
    )

    assert cache.total_size_bytes == len(b"zipmanifestpartial")
    assert archive_path in cache.file_paths
    assert cache.archive_paths == (archive_path,)
    assert Path(f"{archive_path}.manifest.json") in cache.sidecar_paths
    assert module.latest_external_pack_archive_path(cache) == archive_path
    assert temp_dir in cache.temp_paths

    removed = module.clear_external_pack_download_cache(
        download_dir=download_dir,
    )

    assert removed.total_size_bytes == cache.total_size_bytes
    assert not archive_path.exists()
    assert not Path(f"{archive_path}.manifest.json").exists()
    assert not temp_dir.exists()
    assert download_dir.exists()


def test_external_pack_download_accepts_publication_manifest_url_pointer(
    tmp_path,
    monkeypatch,
):
    version_dir = tmp_path / "version"
    latest_dir = tmp_path / "latest"
    download_dir = tmp_path / "downloads"
    version_dir.mkdir()
    latest_dir.mkdir()
    archive_path = _write_pack_archive(version_dir)
    manifest_path = _write_publication_manifest(archive_path)
    latest_manifest = latest_dir / "publication.json"
    latest_manifest.write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_verify(**kwargs):
        captured["signature_kwargs"] = kwargs
        return {
            "ok": True,
            "live_signature": {"signer_thumbprint": "ABC"},
        }

    def fake_validate(_self, targets):
        captured["targets"] = tuple(targets)
        return ()

    monkeypatch.setattr(module, "verify_detached_content_signature", fake_verify)
    monkeypatch.setattr(
        module.RuntimeDependencyInstaller,
        "validate_target_payloads",
        fake_validate,
    )

    result = module.download_external_pack_archive(
        archive_url=latest_manifest.as_uri(),
        download_dir=download_dir,
        expected_signer_thumbprint="ABC",
        require_trusted_chain=False,
    )

    assert result.archive_path.name == archive_path.name
    assert result.archive_path.parent.parent == download_dir
    assert result.archive_path.is_file()
    assert captured["signature_kwargs"]["content_path"].name == archive_path.name


def test_external_pack_download_cache_rejects_file_root(tmp_path):
    cache_root = tmp_path / "downloads"
    cache_root.write_text("not a dir", encoding="utf-8")

    with pytest.raises(
        module.RuntimeExternalPackDownloadError,
        match="not a directory",
    ):
        module.inspect_external_pack_download_cache(download_dir=cache_root)


def test_external_pack_download_same_name_keeps_verified_bundles_isolated(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    archive = _write_pack_archive(source_dir)
    download_dir = tmp_path / "downloads"
    verification_barrier = threading.Barrier(2)

    def verify(**kwargs):
        path = kwargs["content_path"]
        before = {p.name: p.read_bytes() for p in path.parent.iterdir()}
        verification_barrier.wait(timeout=5)
        assert {p.name: p.read_bytes() for p in path.parent.iterdir()} == before
        return {"ok": True}

    monkeypatch.setattr(module, "verify_detached_content_signature", verify)
    monkeypatch.setattr(module, "_verify_with_installer_core", lambda **kwargs: None)

    def download():
        return module.download_external_pack_archive(
            archive_url=archive.as_uri(), download_dir=download_dir,
            expected_signer_thumbprint="ABC",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(download) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]

    assert results[0].archive_path != results[1].archive_path
    cache = module.inspect_external_pack_download_cache(download_dir=download_dir)
    assert set(cache.archive_paths) == {result.archive_path for result in results}
    assert len(cache.file_paths) == 10
    assert len(cache.bundle_paths) == 2
    assert not cache.temp_paths
    for result in results:
        assert {p.name: p.read_bytes() for p in result.archive_path.parent.iterdir()} == {
            p.name: p.read_bytes() for p in source_dir.iterdir()
        }

    module.clear_external_pack_download_cache(download_dir=download_dir)
    assert not list(download_dir.iterdir())


def test_external_pack_failed_publication_preserves_previous_download(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    archive = _write_pack_archive(source_dir)
    download_dir = tmp_path / "downloads"
    monkeypatch.setattr(module, "verify_detached_content_signature", lambda **kwargs: {"ok": True})
    monkeypatch.setattr(module, "_verify_with_installer_core", lambda **kwargs: None)
    kwargs = dict(archive_url=archive.as_uri(), download_dir=download_dir,
                  expected_signer_thumbprint="ABC")
    original = module.download_external_pack_archive(**kwargs)
    original_files = {p: p.read_bytes() for p in original.archive_path.parent.iterdir()}

    def fail_publish(self, target):
        raise OSError("publication failed")

    monkeypatch.setattr(Path, "rename", fail_publish)
    with pytest.raises(OSError, match="publication failed"):
        module.download_external_pack_archive(**kwargs)
    assert {p: p.read_bytes() for p in original.archive_path.parent.iterdir()} == original_files
    cache = module.inspect_external_pack_download_cache(download_dir=download_dir)
    assert cache.archive_paths == (original.archive_path,)
    assert not cache.temp_paths


def test_external_pack_cancels_during_archive_stream(tmp_path):
    source = _write_pack_archive(tmp_path, "pack.zip")
    source.write_bytes(b"x" * (3 * 1024 * 1024))
    manifest_path = Path(f"{source}.manifest.json")
    manifest = json.loads(manifest_path.read_text("utf-8"))
    manifest["archive_size_bytes"] = source.stat().st_size
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    progress = []
    download_dir = tmp_path / "downloads"
    with pytest.raises(module.RuntimeExternalPackDownloadError, match="canceled"):
        module.download_external_pack_archive(
            archive_url=source.as_uri(), download_dir=download_dir,
            expected_signer_thumbprint="ABC",
            progress_callback=lambda label, done, total: progress.append(done) if label == "archive" else None,
            cancellation_callback=lambda: bool(progress),
        )
    assert 0 < max(progress) < source.stat().st_size
    assert not list(download_dir.iterdir())


@pytest.mark.parametrize("failure", ["size_limit", "publication_mismatch"])
def test_pack_manifest_bounds_archive_transfer_before_signature_verification(tmp_path, failure):
    source = _write_pack_archive(tmp_path)
    publication = _write_publication_manifest(source)
    path = Path(f"{source}.manifest.json")
    payload = json.loads(path.read_text("utf-8"))
    if failure == "size_limit":
        payload["archive_size_bytes"] = 2
        url = source.as_uri()
        error = "too large"
    else:
        payload["archive_sha256"] = "f" * 64
        url = publication.as_uri()
        error = "does not match publication"
    path.write_text(json.dumps(payload), encoding="utf-8")
    download_dir = tmp_path / "downloads"
    with pytest.raises(module.RuntimeExternalPackDownloadError, match=error):
        module.download_external_pack_archive(
            archive_url=url, download_dir=download_dir, expected_signer_thumbprint="ABC",
            require_trusted_chain=False,
        )
    assert not list(download_dir.iterdir())


def test_wrong_native_target_is_rejected_before_archive_download(tmp_path, monkeypatch):
    from dataclasses import replace

    source = tmp_path / "source"
    source.mkdir()
    archive = _write_pack_archive(source)
    sidecar = Path(f"{archive}.manifest.json")
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    linux = replace(WINDOWS_CPYTHON_312_CPU_TARGET, platform="linux", glibc_minimum=(2, 28))
    payload.update(pack_envelope(ARCHIVE_FORMAT, linux))
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    labels = []
    copy = module._copy_url_to_file

    def copied(**kwargs):
        labels.append(kwargs["label"])
        return copy(**kwargs)

    monkeypatch.setattr(module, "_copy_url_to_file", copied)
    destination = tmp_path / "downloads"
    with pytest.raises(module.RuntimeExternalPackDownloadError, match="target mismatch"):
        module.download_external_pack_archive(
            archive_url=archive.as_uri(), download_dir=destination,
            expected_signer_thumbprint="ABC", require_trusted_chain=False,
        )
    assert "archive" not in labels
    assert not list(destination.iterdir())
