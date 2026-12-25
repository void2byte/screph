"""Constrained installation primitives for downloaded Vosk model archives."""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import unquote, urlsplit

from voice_control.utils.vosk_paths import find_vosk_model_layout_issues


MAX_VOSK_ARCHIVE_BYTES = 4 * 1024 * 1024 * 1024
MAX_VOSK_EXTRACTED_BYTES = 16 * 1024 * 1024 * 1024
MAX_VOSK_ARCHIVE_MEMBERS = 200_000
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_OFFICIAL_MODEL_HOSTS = frozenset({"alphacephei.com", "www.alphacephei.com"})
_WINDOWS_INVALID_PATH_CHARS = frozenset('<>:"|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }
)


class VoskModelInstallError(RuntimeError):
    """A downloaded model failed an installation security invariant."""


def validate_official_vosk_model_url(value: object) -> str:
    """Return a canonical official HTTPS model archive URL."""

    raw_url = str(value or "").strip()
    try:
        parsed = urlsplit(raw_url)
    except ValueError as exc:
        raise VoskModelInstallError("Vosk model URL is malformed") from exc
    host = str(parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError as exc:
        raise VoskModelInstallError(
            "Vosk model URL contains an invalid port"
        ) from exc
    if (
        parsed.scheme.lower() != "https"
        or host not in _OFFICIAL_MODEL_HOSTS
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        raise VoskModelInstallError(
            "Vosk models may only be downloaded from the official HTTPS host"
        )
    decoded_path = unquote(parsed.path)
    if not decoded_path.startswith("/vosk/models/") or not decoded_path.endswith(
        ".zip"
    ):
        raise VoskModelInstallError(
            "Vosk model URL must identify an official .zip archive"
        )
    archive_name = PurePosixPath(decoded_path).name
    if not archive_name or "/" in archive_name or "\\" in archive_name:
        raise VoskModelInstallError("Vosk model URL has an unsafe archive name")
    return raw_url


def validate_vosk_model_name(value: object) -> str:
    """Validate a single direct child name for the managed model root."""

    name = str(value or "").strip()
    if (
        not _MODEL_NAME_RE.fullmatch(name)
        or name in {".", ".."}
        or name.rstrip(" .") != name
        or name.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES
    ):
        raise VoskModelInstallError("Vosk model directory name is unsafe")
    return name


def validate_model_identity(model_url: object, model_name: object) -> tuple[str, str]:
    """Validate that the remote archive and managed directory name agree."""

    url = validate_official_vosk_model_url(model_url)
    name = validate_vosk_model_name(model_name)
    archive_stem = PurePosixPath(unquote(urlsplit(url).path)).stem
    if archive_stem != name:
        raise VoskModelInstallError(
            "Vosk model archive name does not match its directory name"
        )
    return url, name


def resolve_managed_vosk_model_path(
    models_dir: str | os.PathLike[str],
    model_name: object,
) -> Path:
    """Resolve exactly one validated child below an explicit model root."""

    root = Path(models_dir).expanduser().resolve()
    name = validate_vosk_model_name(model_name)
    target = root / name
    if target.parent != root:
        raise VoskModelInstallError("Vosk model path escaped the managed root")
    return target


def remove_managed_vosk_model(
    models_dir: str | os.PathLike[str],
    model_path: str | os.PathLike[str],
) -> None:
    """Remove only a direct, validated child of the managed model root."""

    root = Path(models_dir).expanduser().resolve()
    candidate = Path(model_path).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    lexical = Path(os.path.abspath(os.fspath(candidate)))
    if lexical.parent.resolve() != root:
        raise VoskModelInstallError(
            "Refusing to remove a model outside the managed model root"
        )
    validate_vosk_model_name(lexical.name)
    _remove_path_no_follow(lexical)


def validate_vosk_archive(
    archive_path: str | os.PathLike[str],
) -> None:
    """Validate archive paths, types and bounded expansion before extraction."""

    path = Path(archive_path)
    try:
        archive_size = path.stat().st_size
    except OSError as exc:
        raise VoskModelInstallError("Vosk model archive is unavailable") from exc
    if archive_size <= 0 or archive_size > MAX_VOSK_ARCHIVE_BYTES:
        raise VoskModelInstallError("Vosk model archive size is outside limits")

    try:
        with zipfile.ZipFile(path) as archive:
            _validate_zip_members(archive)
    except zipfile.BadZipFile as exc:
        raise VoskModelInstallError("Vosk model archive is not a valid ZIP") from exc


def install_vosk_model_archive(
    archive_path: str | os.PathLike[str],
    models_dir: str | os.PathLike[str],
    model_name: object,
    *,
    cancel_requested: Callable[[], bool] | None = None,
) -> Path:
    """Install through isolated staging and atomically replace the target."""

    root = Path(models_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = resolve_managed_vosk_model_path(root, model_name)
    _raise_if_install_cancelled(cancel_requested)
    validate_vosk_archive(archive_path)
    _raise_if_install_cancelled(cancel_requested)

    staging = Path(tempfile.mkdtemp(prefix=".vosk-install-", dir=root))
    extract_root = staging / "payload"
    extract_root.mkdir()
    backup = root / f".{target.name}.backup-{uuid.uuid4().hex}"
    backup_created = False
    try:
        with zipfile.ZipFile(archive_path) as archive:
            _validate_zip_members(archive)
            _extract_zip_members(
                archive,
                extract_root,
                cancel_requested=cancel_requested,
            )
        _raise_if_install_cancelled(cancel_requested)
        _validate_extracted_tree(extract_root)
        _raise_if_install_cancelled(cancel_requested)
        payload = _locate_model_payload(extract_root, target.name)
        _validate_model_payload(payload, target.name)
        _raise_if_install_cancelled(cancel_requested)

        if os.path.lexists(target):
            os.replace(target, backup)
            backup_created = True
        try:
            os.replace(payload, target)
        except Exception:
            if backup_created and not os.path.lexists(target):
                os.replace(backup, target)
                backup_created = False
            raise
        if backup_created:
            _remove_path_no_follow(backup)
            backup_created = False
        return target
    except VoskModelInstallError:
        raise
    except Exception as exc:
        raise VoskModelInstallError("Vosk model installation failed") from exc
    finally:
        if backup_created and not os.path.lexists(target):
            try:
                os.replace(backup, target)
                backup_created = False
            except OSError:
                pass
        if backup_created:
            try:
                _remove_path_no_follow(backup)
            except OSError:
                pass
        _remove_path_no_follow(staging)


def _extract_zip_members(
    archive: zipfile.ZipFile,
    extract_root: Path,
    *,
    cancel_requested: Callable[[], bool] | None,
) -> None:
    """Extract validated members while retaining a cooperative cancel point."""

    for member in archive.infolist():
        _raise_if_install_cancelled(cancel_requested)
        relative = PurePosixPath(member.filename)
        destination = extract_root.joinpath(*relative.parts)
        if member.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member, "r") as source, destination.open("xb") as output:
            while True:
                _raise_if_install_cancelled(cancel_requested)
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
    _raise_if_install_cancelled(cancel_requested)


def _raise_if_install_cancelled(
    cancel_requested: Callable[[], bool] | None,
) -> None:
    if cancel_requested is not None and bool(cancel_requested()):
        raise VoskModelInstallError("Vosk model installation was cancelled")


def _validate_zip_members(archive: zipfile.ZipFile) -> None:
    members = archive.infolist()
    if not members or len(members) > MAX_VOSK_ARCHIVE_MEMBERS:
        raise VoskModelInstallError(
            "Vosk model archive member count is outside limits"
        )
    total_size = 0
    normalized_names: set[str] = set()
    for member in members:
        raw_name = str(member.filename or "")
        if (
            not raw_name
            or "\x00" in raw_name
            or "\\" in raw_name
            or len(raw_name) > 1024
            or member.flag_bits & 0x1
        ):
            raise VoskModelInstallError(
                "Vosk model archive contains an unsafe member"
            )
        relative = PurePosixPath(raw_name)
        parts = relative.parts
        if (
            relative.is_absolute()
            or not parts
            or any(
                part in {"", ".", ".."}
                or part.rstrip(" .") != part
                or len(part) > 255
                or any(
                    ord(character) < 32
                    or character in _WINDOWS_INVALID_PATH_CHARS
                    for character in part
                )
                or part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES
                for part in parts
            )
        ):
            raise VoskModelInstallError(
                "Vosk model archive contains an unsafe path"
            )
        normalized = "/".join(parts).casefold()
        if normalized in normalized_names:
            raise VoskModelInstallError(
                "Vosk model archive contains duplicate paths"
            )
        normalized_names.add(normalized)

        unix_mode = member.external_attr >> 16
        file_type = stat.S_IFMT(unix_mode)
        if file_type == stat.S_IFLNK or file_type not in {
            0,
            stat.S_IFREG,
            stat.S_IFDIR,
        }:
            raise VoskModelInstallError(
                "Vosk model archive contains a link or special file"
            )
        if member.file_size < 0:
            raise VoskModelInstallError(
                "Vosk model archive contains an invalid member size"
            )
        total_size += member.file_size
        if total_size > MAX_VOSK_EXTRACTED_BYTES:
            raise VoskModelInstallError(
                "Vosk model archive expands beyond the configured limit"
            )
        if (
            member.file_size > 64 * 1024 * 1024
            and member.file_size > max(1, member.compress_size) * 2_000
        ):
            raise VoskModelInstallError(
                "Vosk model archive has an unsafe compression ratio"
            )


def _validate_extracted_tree(root: Path) -> None:
    total_size = 0
    count = 0
    resolved_root = root.resolve()
    for path in root.rglob("*"):
        count += 1
        if count > MAX_VOSK_ARCHIVE_MEMBERS:
            raise VoskModelInstallError(
                "Extracted Vosk model contains too many files"
            )
        if path.is_symlink():
            raise VoskModelInstallError(
                "Extracted Vosk model contains a symbolic link"
            )
        resolved = path.resolve()
        if resolved != resolved_root and resolved_root not in resolved.parents:
            raise VoskModelInstallError(
                "Extracted Vosk model escaped the staging directory"
            )
        if path.is_file():
            total_size += path.stat().st_size
            if total_size > MAX_VOSK_EXTRACTED_BYTES:
                raise VoskModelInstallError(
                    "Extracted Vosk model exceeds the configured limit"
                )


def _locate_model_payload(extract_root: Path, model_name: str) -> Path:
    expected = extract_root / model_name
    if expected.is_dir() and not expected.is_symlink():
        return expected
    top_level = [
        path
        for path in extract_root.iterdir()
        if path.name != "__MACOSX"
    ]
    if len(top_level) == 1 and top_level[0].is_dir():
        return top_level[0]
    raise VoskModelInstallError(
        "Vosk model archive must contain exactly one model directory"
    )


def _validate_model_payload(payload: Path, model_name: str) -> None:
    if model_name.startswith("vosk-model-"):
        layout_issues = find_vosk_model_layout_issues(payload)
        if layout_issues:
            raise VoskModelInstallError(
                "Vosk model archive is incomplete; missing: "
                + ", ".join(layout_issues)
            )


def _remove_path_no_follow(path: Path) -> None:
    if not os.path.lexists(path):
        return
    is_junction = bool(
        getattr(path, "is_junction", lambda: False)()
    )
    if path.is_symlink():
        path.unlink()
        return
    if is_junction:
        os.rmdir(path)
        return
    if not path.is_dir():
        path.unlink()
        return
    shutil.rmtree(path)


__all__ = [
    "MAX_VOSK_ARCHIVE_BYTES",
    "VoskModelInstallError",
    "install_vosk_model_archive",
    "remove_managed_vosk_model",
    "resolve_managed_vosk_model_path",
    "validate_model_identity",
    "validate_official_vosk_model_url",
    "validate_vosk_archive",
    "validate_vosk_model_name",
]
