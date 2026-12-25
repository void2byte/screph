"""Download and verify signed external runtime dependency packs."""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Mapping
from screph_process import platform_support
from runtime.pack_metadata import (
    ARCHIVE_FORMAT, ARCHIVE_SIGNATURE_FORMAT, PUBLICATION_FORMAT, read_pack_document_bytes, read_pack_target, target_path_segment,
)
from runtime.pack_target import NativePackTarget, PackTargetError
from urllib import parse

from utils.app_paths import get_runtime_file
from utils.server_client import (
    ServerClientError,
    append_url_suffix,
    assert_supported_download_url,
    download_url_to_file,
    fetch_url_bytes,
    sibling_url,
)

from .artifacts import artifact_requirements_for_component
from .detached_signature import (
    has_detached_signature_trust_anchor,
    verify_detached_content_signature,
)
from .installer import RuntimeDependencyInstallTarget, RuntimeDependencyInstaller
from .manifest import default_runtime_dependency_manifest


EXTERNAL_PACK_PUBLICATION_MANIFEST_FORMAT = (
    "screph-runtime-dependency-publication-manifest"
)
MAX_PUBLICATION_MANIFEST_BYTES = 5 * 1024 * 1024
ProgressCallback = Callable[[str, int, int], None]
CancellationCallback = Callable[[], bool]


class RuntimeExternalPackDownloadError(RuntimeError):
    pass


def _require_available_pack(component_id: str) -> NativePackTarget:
    component = default_runtime_dependency_manifest().by_id().get(component_id)
    if component is None or platform_support.current_platform() not in component.managed_platforms:
        raise RuntimeExternalPackDownloadError(
            f"External runtime pack for {component_id} is unavailable on "
            f"{platform_support.current_platform()}"
        )
    target = artifact_requirements_for_component(component).pack_target
    if target is None:
        raise RuntimeExternalPackDownloadError(
            f"External runtime pack target is not declared for {component_id}"
        )
    return target


@dataclass(frozen=True)
class RuntimeExternalPackDownloadResult:
    component_id: str
    archive_path: Path
    manifest_path: Path
    sha256_path: Path
    signature_path: Path
    signature_metadata_path: Path
    signature_payload: dict[str, object]


@dataclass(frozen=True)
class RuntimeExternalPackPublicationManifest:
    component_id: str
    version: str
    channel: str
    manifest_url: str
    archive_url: str
    archive_filename: str
    archive_size_bytes: int
    archive_sha256: str
    signature_expected_signer_thumbprint: str
    signature_signer_thumbprint: str
    signature_signer_subject: str
    signature_trusted_chain_required: bool
    signature_certificate_not_before_utc: str
    signature_certificate_not_after_utc: str
    sidecars_size_bytes: int
    download_cache_size_bytes: int
    sbom_package_count: int
    sbom_wheelhouse_size_bytes: int
    raw_payload: dict[str, object]
    target: NativePackTarget


@dataclass(frozen=True)
class RuntimeExternalPackDownloadCache:
    component_id: str
    download_dir: Path
    file_paths: tuple[Path, ...]
    archive_paths: tuple[Path, ...]
    sidecar_paths: tuple[Path, ...]
    bundle_paths: tuple[Path, ...]
    temp_paths: tuple[Path, ...]
    total_size_bytes: int


def default_download_dir(component_id: str) -> Path:
    target = _require_available_pack(component_id)
    return get_runtime_file(
        "runtime",
        "dependencies",
        "downloads",
        str(component_id).replace(".", "_"),
        target_path_segment(target),
    )


def _sidecar_url(archive_url: str, suffix: str) -> str:
    return append_url_suffix(archive_url, suffix)


def publication_manifest_url_for_archive(archive_url: str) -> str:
    try:
        return sibling_url(archive_url, "publication.json")
    except ServerClientError as exc:
        raise RuntimeExternalPackDownloadError(str(exc)) from exc


def is_publication_manifest_url(url: str) -> bool:
    parsed = parse.urlsplit(str(url or ""))
    return Path(parse.unquote(parsed.path)).name.lower() == "publication.json"


def _filename_from_url(archive_url: str) -> str:
    parsed = parse.urlsplit(archive_url)
    filename = Path(parse.unquote(parsed.path)).name
    if not filename:
        raise RuntimeExternalPackDownloadError(
            f"External runtime pack URL has no filename: {archive_url}"
        )
    if (
        filename in {".", ".."} or filename.endswith((".", " "))
        or PureWindowsPath(filename).is_reserved()
        or any(ord(char) < 32 or char in '/\\<>:"|?*' for char in filename)
    ):
        raise RuntimeExternalPackDownloadError(
            f"External runtime pack URL filename is unsafe: {filename}"
        )
    return filename


def _assert_supported_download_url(url: str) -> None:
    try:
        assert_supported_download_url(
            url,
            allow_file_url=True,
            label="External runtime pack downloads",
        )
    except ServerClientError as exc:
        raise RuntimeExternalPackDownloadError(str(exc)) from exc


def _copy_url_to_file(
    *,
    url: str,
    destination: Path,
    label: str,
    progress_callback: ProgressCallback | None,
    cancellation_callback: CancellationCallback | None,
    max_bytes: int,
) -> None:
    try:
        download_url_to_file(
            url=url,
            destination=destination,
            label=label,
            allow_file_url=True,
            progress_callback=progress_callback,
            cancellation_callback=cancellation_callback,
            max_bytes=max_bytes,
        )
    except ServerClientError as exc:
        raise RuntimeExternalPackDownloadError(str(exc)) from exc


def _copy_url_to_bytes(
    *,
    url: str,
    label: str,
    max_bytes: int,
    cancellation_callback: CancellationCallback | None,
) -> bytes:
    try:
        return fetch_url_bytes(
            url=url,
            label=label,
            max_bytes=max_bytes,
            allow_file_url=True,
            cancellation_callback=cancellation_callback,
        )
    except ServerClientError as exc:
        raise RuntimeExternalPackDownloadError(str(exc)) from exc


def _read_json_object_from_bytes(
    *,
    payload_bytes: bytes,
    label: str,
) -> Mapping[str, Any]:
    try:
        return read_pack_document_bytes(payload_bytes)
    except PackTargetError as exc:
        raise RuntimeExternalPackDownloadError(f"{label}: {exc}") from exc


def _require_mapping(
    payload: Mapping[str, Any],
    key: str,
    *,
    label: str,
) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise RuntimeExternalPackDownloadError(f"{label}.{key} must be an object.")
    return value


def _path_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if not path.is_dir():
        return 0
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            total += child.stat().st_size
    return total


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def _publication_sidecars_size(sidecars: Mapping[str, Any]) -> int:
    total = 0
    for key in ("manifest", "sha256", "signature", "signature_metadata"):
        sidecar = sidecars.get(key)
        if not isinstance(sidecar, Mapping):
            raise RuntimeExternalPackDownloadError(
                f"Publication manifest sidecar is missing: {key}"
            )
        size = int(sidecar.get("size_bytes") or 0)
        if size <= 0:
            raise RuntimeExternalPackDownloadError(
                f"Publication manifest sidecar size is empty: {key}"
            )
        total += size
    return total


def _verify_publication_sidecar_urls(
    *,
    archive_url: str,
    sidecars: Mapping[str, Any],
) -> None:
    expected_urls = {
        "manifest": _sidecar_url(archive_url, ".manifest.json"),
        "sha256": _sidecar_url(archive_url, ".sha256"),
        "signature": _sidecar_url(archive_url, ".p7s"),
        "signature_metadata": _sidecar_url(archive_url, ".signature.json"),
    }
    for key, expected_url in expected_urls.items():
        sidecar = sidecars.get(key)
        if not isinstance(sidecar, Mapping):
            raise RuntimeExternalPackDownloadError(
                f"Publication manifest sidecar is missing: {key}"
            )
        if str(sidecar.get("url") or "") != expected_url:
            raise RuntimeExternalPackDownloadError(
                f"Publication manifest sidecar URL mismatch: {key}"
            )


def _verify_with_installer_core(*, component_id: str, archive_path: Path) -> None:
    manifest = default_runtime_dependency_manifest()
    component = manifest.component(component_id)
    target = RuntimeDependencyInstallTarget(
        component_id=component.id,
        title=component.title,
        status="missing",
        requirement=artifact_requirements_for_component(component),
        target_path="",
        install_group="",
        enabled_package_ids=tuple(package.id for package in component.packages),
        external_payload_path=str(archive_path),
    )
    issues = RuntimeDependencyInstaller(manifest=manifest).validate_target_payloads(
        (target,)
    )
    if issues:
        first = issues[0]
        raise RuntimeExternalPackDownloadError(
            f"{first.get('component_id')}: {first.get('message')}"
        )


def _raise_if_canceled(cancellation_callback: CancellationCallback | None) -> None:
    if cancellation_callback is not None and cancellation_callback():
        raise RuntimeExternalPackDownloadError(
            "External runtime pack download was canceled."
        )


def assert_external_pack_signature_trust_policy(
    *,
    expected_signer_thumbprint: str,
    require_trusted_chain: bool,
) -> None:
    if has_detached_signature_trust_anchor(
        expected_signer_thumbprint=expected_signer_thumbprint,
        require_trusted_chain=require_trusted_chain,
    ):
        return
    raise RuntimeExternalPackDownloadError(
        "External runtime pack signature policy is incomplete: enable trusted-chain "
        "verification or pin the expected signer thumbprint."
    )


def inspect_external_pack_download_cache(
    *,
    component_id: str = "ml.runtime",
    download_dir: Path | None = None,
) -> RuntimeExternalPackDownloadCache:
    component_id = str(component_id or "").strip()
    if not component_id:
        raise RuntimeExternalPackDownloadError("Runtime pack component id is empty.")
    root = download_dir or default_download_dir(component_id)
    root = root.resolve(strict=False)
    if not root.exists():
        return RuntimeExternalPackDownloadCache(
            component_id=component_id,
            download_dir=root,
            file_paths=(),
            archive_paths=(),
            sidecar_paths=(),
            bundle_paths=(),
            temp_paths=(),
            total_size_bytes=0,
        )
    if not root.is_dir():
        raise RuntimeExternalPackDownloadError(
            f"External runtime pack download cache is not a directory: {root}"
        )
    file_paths: list[Path] = []
    archive_paths: list[Path] = []
    sidecar_paths: list[Path] = []
    bundle_paths: list[Path] = []
    temp_paths: list[Path] = []
    for child in root.iterdir():
        if not _is_relative_to(child, root):
            raise RuntimeExternalPackDownloadError(
                f"Download cache path escaped managed root: {child}"
            )
        if child.is_file():
            file_paths.append(child)
        elif child.is_dir() and child.suffix == ".pack":
            bundle_paths.append(child)
            for artifact in child.iterdir():
                if not _is_relative_to(artifact, child) or not artifact.is_file():
                    raise RuntimeExternalPackDownloadError(
                        f"Invalid download cache bundle artifact: {artifact}"
                    )
                file_paths.append(artifact)
        elif child.is_dir() and child.name.startswith(".") and child.name.endswith(
            ".download_tmp"
        ):
            temp_paths.append(child)
    for path in file_paths:
        if path.suffix.lower() == ".zip":
            archive_paths.append(path)
        else:
            sidecar_paths.append(path)
    total_size = sum(_path_size(path) for path in file_paths + temp_paths)
    return RuntimeExternalPackDownloadCache(
        component_id=component_id,
        download_dir=root,
        file_paths=tuple(sorted(file_paths)),
        archive_paths=tuple(sorted(archive_paths)),
        sidecar_paths=tuple(sorted(sidecar_paths)),
        bundle_paths=tuple(sorted(bundle_paths)),
        temp_paths=tuple(sorted(temp_paths)),
        total_size_bytes=total_size,
    )


def latest_external_pack_archive_path(
    cache: RuntimeExternalPackDownloadCache,
) -> Path | None:
    if not cache.archive_paths:
        return None
    return max(
        cache.archive_paths,
        key=lambda path: (
            path.stat().st_mtime if path.exists() else 0,
            path.name.lower(),
        ),
    )


def clear_external_pack_download_cache(
    *,
    component_id: str = "ml.runtime",
    download_dir: Path | None = None,
) -> RuntimeExternalPackDownloadCache:
    cache = inspect_external_pack_download_cache(
        component_id=component_id,
        download_dir=download_dir,
    )
    root = cache.download_dir.resolve(strict=False)
    for path in cache.file_paths:
        if not _is_relative_to(path, root):
            raise RuntimeExternalPackDownloadError(
                f"Refusing to remove file outside download cache: {path}"
            )
        path.unlink(missing_ok=True)
    for path in cache.bundle_paths:
        if not _is_relative_to(path, root):
            raise RuntimeExternalPackDownloadError(
                f"Refusing to remove directory outside download cache: {path}"
            )
        path.rmdir()
    for path in cache.temp_paths:
        if not _is_relative_to(path, root):
            raise RuntimeExternalPackDownloadError(
                f"Refusing to remove directory outside download cache: {path}"
            )
        if path.exists():
            shutil.rmtree(path)
    return cache


def fetch_external_pack_publication_manifest(
    *,
    archive_url: str,
    component_id: str = "ml.runtime",
    publication_manifest_url: str = "",
    expected_signer_thumbprint: str = "",
    require_trusted_chain: bool = True,
    cancellation_callback: CancellationCallback | None = None,
) -> RuntimeExternalPackPublicationManifest:
    expected_target = _require_available_pack(component_id)
    reference_url = str(archive_url or "").strip()
    archive_url = reference_url
    component_id = str(component_id or "").strip()
    publication_manifest_url = str(publication_manifest_url or "").strip()
    if not reference_url:
        raise RuntimeExternalPackDownloadError(
            "External runtime pack URL or publication manifest URL is empty."
        )
    if not component_id:
        raise RuntimeExternalPackDownloadError("Runtime pack component id is empty.")
    assert_external_pack_signature_trust_policy(
        expected_signer_thumbprint=expected_signer_thumbprint,
        require_trusted_chain=require_trusted_chain,
    )
    payload: Mapping[str, Any] | None = None
    if not publication_manifest_url and is_publication_manifest_url(reference_url):
        publication_manifest_url = reference_url
        _assert_supported_download_url(publication_manifest_url)
        payload = _read_json_object_from_bytes(
            payload_bytes=_copy_url_to_bytes(
                url=publication_manifest_url,
                label="Publication manifest",
                max_bytes=MAX_PUBLICATION_MANIFEST_BYTES,
                cancellation_callback=cancellation_callback,
            ),
            label="Publication manifest",
        )
        archive_url = str(payload.get("archive_url") or "").strip()
        if not archive_url:
            raise RuntimeExternalPackDownloadError(
                "Publication manifest archive_url is empty."
            )
    else:
        _assert_supported_download_url(archive_url)

    _assert_supported_download_url(archive_url)
    if not publication_manifest_url:
        publication_manifest_url = publication_manifest_url_for_archive(archive_url)
    if payload is None:
        payload = _read_json_object_from_bytes(
            payload_bytes=_copy_url_to_bytes(
                url=publication_manifest_url,
                label="Publication manifest",
                max_bytes=MAX_PUBLICATION_MANIFEST_BYTES,
                cancellation_callback=cancellation_callback,
            ),
            label="Publication manifest",
        )
    try:
        target = read_pack_target(payload, expected_format=PUBLICATION_FORMAT)
    except PackTargetError as exc:
        raise RuntimeExternalPackDownloadError(
            f"Invalid publication native pack target: {exc}"
        ) from exc
    if target != expected_target:
        raise RuntimeExternalPackDownloadError("Publication manifest target mismatch.")
    if str(payload.get("format") or "") != EXTERNAL_PACK_PUBLICATION_MANIFEST_FORMAT:
        raise RuntimeExternalPackDownloadError(
            "Unsupported publication manifest format."
        )
    if str(payload.get("component_id") or "") != component_id:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest component mismatch."
        )
    version = str(payload.get("version") or "").strip()
    channel = str(payload.get("channel") or "").strip()
    if not version:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest version is empty."
        )
    if not channel:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest channel is empty."
        )
    if str(payload.get("archive_url") or "") != archive_url:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest archive_url does not match download URL."
        )
    archive = _require_mapping(payload, "archive", label="Publication manifest")
    sidecars = _require_mapping(payload, "sidecars", label="Publication manifest")
    signature = _require_mapping(payload, "signature", label="Publication manifest")
    sbom = _require_mapping(payload, "sbom", label="Publication manifest")
    _verify_publication_sidecar_urls(archive_url=archive_url, sidecars=sidecars)
    sidecars_size = _publication_sidecars_size(sidecars)
    if str(archive.get("url") or "") != archive_url:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest archive.url does not match download URL."
        )
    archive_size_bytes = int(archive.get("size_bytes") or 0)
    archive_sha256 = str(archive.get("sha256") or "").strip().lower()
    if archive_size_bytes <= 0:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest archive size is empty."
        )
    if len(archive_sha256) != 64:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest archive SHA-256 is invalid."
        )
    if not bool(signature.get("required", False)):
        raise RuntimeExternalPackDownloadError(
            "Publication manifest signature.required must be true."
        )
    if str(signature.get("type") or "") != "cms-detached-pkcs7":
        raise RuntimeExternalPackDownloadError(
            "Publication manifest signature.type is unsupported."
        )
    manifest_trusted_chain = bool(signature.get("trusted_chain_required", False))
    manifest_expected_signer = str(
        signature.get("expected_signer_thumbprint") or ""
    ).strip()
    if require_trusted_chain and not manifest_trusted_chain:
        raise RuntimeExternalPackDownloadError(
            "Publication manifest does not require a trusted signature chain."
        )
    if expected_signer_thumbprint:
        expected = expected_signer_thumbprint.lower()
        manifest_pins = {
            manifest_expected_signer.lower(),
            str(signature.get("signer_thumbprint") or "").lower(),
        }
        if expected not in manifest_pins:
            raise RuntimeExternalPackDownloadError(
                "Publication manifest signer thumbprint does not match "
                "the configured expected signer."
            )
    if not has_detached_signature_trust_anchor(
        expected_signer_thumbprint=manifest_expected_signer,
        require_trusted_chain=manifest_trusted_chain,
    ):
        raise RuntimeExternalPackDownloadError(
            "Publication manifest signature policy is incomplete."
        )
    return RuntimeExternalPackPublicationManifest(
        component_id=component_id,
        version=version,
        channel=channel,
        manifest_url=publication_manifest_url,
        archive_url=archive_url,
        archive_filename=str(archive.get("filename") or ""),
        archive_size_bytes=archive_size_bytes,
        archive_sha256=archive_sha256,
        signature_expected_signer_thumbprint=manifest_expected_signer,
        signature_signer_thumbprint=str(signature.get("signer_thumbprint") or ""),
        signature_signer_subject=str(signature.get("signer_subject") or ""),
        signature_trusted_chain_required=manifest_trusted_chain,
        signature_certificate_not_before_utc=str(
            signature.get("certificate_not_before_utc") or ""
        ),
        signature_certificate_not_after_utc=str(
            signature.get("certificate_not_after_utc") or ""
        ),
        sidecars_size_bytes=sidecars_size,
        download_cache_size_bytes=archive_size_bytes + sidecars_size,
        sbom_package_count=int(sbom.get("package_count") or 0),
        sbom_wheelhouse_size_bytes=int(sbom.get("wheelhouse_size_bytes") or 0),
        raw_payload={str(key): value for key, value in payload.items()},
        target=target,
    )


def download_external_pack_archive(
    *,
    archive_url: str,
    component_id: str = "ml.runtime",
    download_dir: Path | None = None,
    expected_signer_thumbprint: str = "",
    require_trusted_chain: bool = True,
    progress_callback: ProgressCallback | None = None,
    cancellation_callback: CancellationCallback | None = None,
) -> RuntimeExternalPackDownloadResult:
    expected_target = _require_available_pack(component_id)
    archive_url = str(archive_url or "").strip()
    if not archive_url:
        raise RuntimeExternalPackDownloadError(
            "External runtime pack URL or publication manifest URL is empty."
        )
    _raise_if_canceled(cancellation_callback)
    publication: RuntimeExternalPackPublicationManifest | None = None
    if is_publication_manifest_url(archive_url):
        publication = fetch_external_pack_publication_manifest(
            archive_url=archive_url,
            component_id=component_id,
            expected_signer_thumbprint=expected_signer_thumbprint,
            require_trusted_chain=require_trusted_chain,
            cancellation_callback=cancellation_callback,
        )
        archive_url = publication.archive_url
        _raise_if_canceled(cancellation_callback)
    assert_external_pack_signature_trust_policy(
        expected_signer_thumbprint=expected_signer_thumbprint,
        require_trusted_chain=require_trusted_chain,
    )
    filename = _filename_from_url(archive_url)
    download_dir = download_dir or default_download_dir(component_id)
    download_dir.mkdir(parents=True, exist_ok=True)
    bundle_id = uuid.uuid4().hex
    tmp_dir = download_dir / f".{bundle_id}.download_tmp"
    bundle_dir = download_dir / f"{bundle_id}.pack"
    tmp_dir.mkdir(parents=True)
    try:
        tmp_archive = tmp_dir / filename
        tmp_manifest = Path(f"{tmp_archive}.manifest.json")
        tmp_sha = Path(f"{tmp_archive}.sha256")
        tmp_signature = Path(f"{tmp_archive}.p7s")
        tmp_signature_metadata = Path(f"{tmp_archive}.signature.json")
        for url, path, label in (
            (_sidecar_url(archive_url, ".manifest.json"), tmp_manifest, "manifest"),
            (_sidecar_url(archive_url, ".sha256"), tmp_sha, "sha256"),
            (_sidecar_url(archive_url, ".p7s"), tmp_signature, "signature"),
            (
                _sidecar_url(archive_url, ".signature.json"),
                tmp_signature_metadata,
                "signature metadata",
            ),
        ):
            _copy_url_to_file(
                url=url,
                destination=path,
                label=label,
                progress_callback=progress_callback,
                cancellation_callback=cancellation_callback,
                max_bytes=MAX_PUBLICATION_MANIFEST_BYTES,
            )
            _raise_if_canceled(cancellation_callback)
        archive_manifest = _read_json_object_from_bytes(
            payload_bytes=tmp_manifest.read_bytes(), label="External runtime pack manifest",
        )
        try:
            archive_target = read_pack_target(archive_manifest, expected_format=ARCHIVE_FORMAT)
        except PackTargetError as exc:
            raise RuntimeExternalPackDownloadError(
                f"Invalid archive native pack target: {exc}"
            ) from exc
        if archive_target != expected_target or (
            publication is not None and archive_target != publication.target
        ):
            raise RuntimeExternalPackDownloadError("External runtime pack target mismatch.")
        archive_size = archive_manifest.get("archive_size_bytes")
        if type(archive_size) is not int or archive_size <= 0:
            raise RuntimeExternalPackDownloadError("External runtime pack archive size must be positive")
        if publication is not None and (
            archive_size != publication.archive_size_bytes
            or str(archive_manifest.get("archive_sha256") or "").strip().lower() != publication.archive_sha256
        ):
            raise RuntimeExternalPackDownloadError("External runtime pack manifest does not match publication")
        _copy_url_to_file(
            url=archive_url, destination=tmp_archive, label="archive",
            progress_callback=progress_callback, cancellation_callback=cancellation_callback,
            max_bytes=archive_size,
        )
        _raise_if_canceled(cancellation_callback)
        signature_payload = verify_detached_content_signature(
            content_path=tmp_archive,
            signature_format=ARCHIVE_SIGNATURE_FORMAT,
            content_filename_key="archive_filename",
            content_sha256_key="archive_sha256",
            signature_path=tmp_signature,
            metadata_path=tmp_signature_metadata,
            expected_signer_thumbprint=expected_signer_thumbprint,
            require_trusted_chain=require_trusted_chain,
        )
        _raise_if_canceled(cancellation_callback)
        _verify_with_installer_core(component_id=component_id, archive_path=tmp_archive)
        _raise_if_canceled(cancellation_callback)
        # Publish the verified archive and all sidecars as one immutable unit.
        # Same-name downloads keep separate generations, including on failure.
        tmp_dir.rename(bundle_dir)
        archive_path = bundle_dir / filename
        manifest_path = Path(f"{archive_path}.manifest.json")
        sha_path = Path(f"{archive_path}.sha256")
        signature_path = Path(f"{archive_path}.p7s")
        signature_metadata_path = Path(f"{archive_path}.signature.json")
        return RuntimeExternalPackDownloadResult(
            component_id=component_id,
            archive_path=archive_path,
            manifest_path=manifest_path,
            sha256_path=sha_path,
            signature_path=signature_path,
            signature_metadata_path=signature_metadata_path,
            signature_payload={
                str(key): value for key, value in signature_payload.items()
            },
        )
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
