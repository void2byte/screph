"""Bounded immutable-file I/O and publication primitives for delivery bundles."""
from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping
from ..errors import InvalidContractError, ResourceHashMismatchError, ResourceOutOfRootError
from ..storage_budget import require_disk_space

_DELIVERY_TEMP_NAME = re.compile(r"^\.t-[0-9a-f]{8}$")
_ATOMIC_REPLACE_ATTEMPTS = 5

def _replace_with_bounded_retry(source: Path, target: Path) -> None:
    """Tolerate short-lived Windows scanner locks without hiding real ACL errors."""

    for attempt in range(_ATOMIC_REPLACE_ATTEMPTS):
        try:
            os.replace(
                _extended_windows_path(source),
                _extended_windows_path(target),
            )
            return
        except PermissionError:
            if attempt + 1 >= _ATOMIC_REPLACE_ATTEMPTS:
                raise
            time.sleep(0.02 * (attempt + 1))


def _extended_windows_path(path: Path) -> str:
    raw = os.fspath(path.resolve())
    if os.name != "nt" or raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    require_disk_space(path.parent, len(data), stage="Handoff delivery")
    fd, raw_temp = tempfile.mkstemp(
        prefix=".w-",
        dir=str(path.parent),
    )
    temporary = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_with_bounded_retry(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_workspace(workspace: Path) -> Path:
    root = Path(workspace)
    if not root.is_absolute():
        raise ResourceOutOfRootError("delivery workspace must be absolute")
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink():
        raise ResourceOutOfRootError("delivery workspace cannot be a symlink")
    return root.resolve(strict=True)


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(flag and attributes & flag)


def _secure_file_within(root: Path, candidate: Path, *, label: str) -> Path:
    resolved_root = root.resolve(strict=True)
    raw = Path(candidate)
    try:
        raw_relative = raw.absolute().relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise ResourceOutOfRootError(f"{label} is outside the workspace") from exc
    current = resolved_root
    for part in raw_relative.parts:
        current = current / part
        if _is_reparse_point(current):
            raise ResourceOutOfRootError(f"{label} traverses a reparse point")
    try:
        resolved = raw.resolve(strict=True)
    except OSError as exc:
        raise ResourceOutOfRootError(f"{label} is unavailable") from exc
    if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
        raise ResourceOutOfRootError(f"{label} is outside the workspace")
    return resolved


def _read_bounded_regular(
    path: Path,
    *,
    limit: int,
    label: str,
    expected_size: int | None = None,
) -> bytes:
    """Read a non-reparse regular file with a stable bounded snapshot."""

    candidate = Path(path)
    try:
        if _is_reparse_point(candidate):
            raise OSError("reparse point")
        before = candidate.stat()
        if not stat.S_ISREG(before.st_mode):
            raise OSError("not a regular file")
    except OSError as exc:
        raise ResourceOutOfRootError(f"{label} is unavailable") from exc
    size = int(before.st_size)
    if size < 0 or size > int(limit):
        raise InvalidContractError(f"{label} exceeds the byte limit: {size} > {limit}")
    if expected_size is not None and (
        not isinstance(expected_size, int)
        or expected_size < 0
        or expected_size > int(limit)
        or size != expected_size
    ):
        raise ResourceHashMismatchError(f"{label} size changed")
    try:
        with candidate.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or int(opened.st_size) != size:
                raise ResourceHashMismatchError(f"{label} changed before reading")
            data = stream.read(int(limit) + 1)
            after_handle = os.fstat(stream.fileno())
        after_path = candidate.stat()
    except ResourceHashMismatchError:
        raise
    except OSError as exc:
        raise ResourceHashMismatchError(f"{label} changed while reading") from exc
    identity_before = (
        int(getattr(before, "st_dev", 0)),
        int(getattr(before, "st_ino", 0)),
    )
    identity_opened = (
        int(getattr(opened, "st_dev", 0)),
        int(getattr(opened, "st_ino", 0)),
    )
    if (
        _is_reparse_point(candidate)
        or len(data) != size
        or len(data) > int(limit)
        or int(after_handle.st_size) != size
        or int(after_path.st_size) != size
        or (
            all(identity_before)
            and all(identity_opened)
            and identity_before != identity_opened
        )
    ):
        raise ResourceHashMismatchError(f"{label} changed while reading")
    return data


def bounded_file_sha256(
    *,
    root: Path,
    path: Path,
    limit: int,
    label: str,
) -> str:
    """Hash one bounded regular file after containment/reparse validation."""

    resolved = _secure_file_within(Path(root), Path(path), label=label)
    return _digest(
        _read_bounded_regular(
            resolved,
            limit=limit,
            label=label,
        )
    )


def cleanup_orphan_delivery_temporaries(
    workspace: Path,
    *,
    stale_after_seconds: int = 300,
) -> tuple[Path, ...]:
    """Remove only stale, exact-name, non-reparse delivery temp directories."""

    root_workspace = _safe_workspace(Path(workspace))
    deliveries_root = root_workspace / "screph_agent_handoff" / "v2" / "deliveries"
    if not deliveries_root.is_dir() or _is_reparse_point(deliveries_root):
        return ()
    cutoff = time.time() - max(0, int(stale_after_seconds))
    removed: list[Path] = []
    for candidate in deliveries_root.iterdir():
        if not _DELIVERY_TEMP_NAME.fullmatch(candidate.name) or _is_reparse_point(
            candidate
        ):
            continue
        try:
            resolved = candidate.resolve(strict=True)
            if (
                resolved.parent != deliveries_root.resolve(strict=True)
                or not resolved.is_dir()
                or resolved.stat().st_mtime > cutoff
            ):
                continue
        except OSError:
            continue
        shutil.rmtree(resolved)
        removed.append(resolved)
    return tuple(removed)


def _copy_verified(
    source: Path,
    target: Path,
    expected_digest: str,
    *,
    limit: int,
    expected_size: int | None = None,
) -> None:
    data = _read_bounded_regular(
        Path(source),
        limit=limit,
        label="delivery source",
        expected_size=expected_size,
    )
    if _digest(data) != expected_digest:
        raise ResourceHashMismatchError(f"delivery source changed: {source}")
    _atomic_write(target, data)


def _stable_file_digest(
    path: Path,
    *,
    limit: int,
    label: str,
    expected_size: int | None = None,
) -> tuple[str, int]:
    """Hash a stable regular file without retaining its contents in memory."""

    candidate = Path(path)
    try:
        if _is_reparse_point(candidate):
            raise OSError("reparse point")
        before = candidate.stat()
        if not stat.S_ISREG(before.st_mode):
            raise OSError("not a regular file")
    except OSError as exc:
        raise ResourceOutOfRootError(f"{label} is unavailable") from exc
    size = int(before.st_size)
    if (
        size < 0
        or size > limit
        or (expected_size is not None and size != expected_size)
    ):
        raise InvalidContractError(f"{label} size is invalid")
    digest = hashlib.sha256()
    try:
        with candidate.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or int(opened.st_size) != size:
                raise ResourceHashMismatchError(f"{label} changed before reading")
            read_size = 0
            while chunk := stream.read(1024 * 1024):
                read_size += len(chunk)
                if read_size > limit:
                    raise InvalidContractError(f"{label} exceeds the byte limit")
                digest.update(chunk)
            after_handle = os.fstat(stream.fileno())
        after_path = candidate.stat()
    except (InvalidContractError, ResourceHashMismatchError):
        raise
    except OSError as exc:
        raise ResourceHashMismatchError(f"{label} changed while reading") from exc
    if (
        _is_reparse_point(candidate)
        or read_size != size
        or int(after_handle.st_size) != size
        or int(after_path.st_size) != size
    ):
        raise ResourceHashMismatchError(f"{label} changed while reading")
    return "sha256:" + digest.hexdigest(), size


def _copy_verified_streaming(
    source: Path,
    target: Path,
    expected_digest: str,
    *,
    limit: int,
    expected_size: int,
) -> None:
    candidate = Path(source)
    try:
        if _is_reparse_point(candidate):
            raise OSError("reparse point")
        before = candidate.stat()
        if not stat.S_ISREG(before.st_mode) or int(before.st_size) != expected_size:
            raise OSError("not the expected regular file")
    except OSError as exc:
        raise ResourceOutOfRootError("delivery source is unavailable") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    require_disk_space(target.parent, expected_size, stage="Handoff delivery")
    fd, raw_temp = tempfile.mkstemp(prefix=".w-", dir=str(target.parent))
    temporary = Path(raw_temp)
    try:
        digest = hashlib.sha256()
        copied = 0
        try:
            with os.fdopen(fd, "wb") as output_stream:
                with candidate.open("rb") as input_stream:
                    opened = os.fstat(input_stream.fileno())
                    if (
                        not stat.S_ISREG(opened.st_mode)
                        or int(opened.st_size) != expected_size
                    ):
                        raise ResourceHashMismatchError(
                            f"delivery source changed before copying: {source}"
                        )
                    while chunk := input_stream.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > limit:
                            raise InvalidContractError(
                                "delivery source exceeds the byte limit"
                            )
                        digest.update(chunk)
                        output_stream.write(chunk)
                    after_handle = os.fstat(input_stream.fileno())
                output_stream.flush()
                os.fsync(output_stream.fileno())
            after_path = candidate.stat()
        except (InvalidContractError, ResourceHashMismatchError):
            raise
        except OSError as exc:
            raise ResourceHashMismatchError(
                f"delivery source changed while copying: {source}"
            ) from exc
        copied_digest = "sha256:" + digest.hexdigest()
        if (
            _is_reparse_point(candidate)
            or copied != expected_size
            or int(after_handle.st_size) != expected_size
            or int(after_path.st_size) != expected_size
            or copied_digest != expected_digest
        ):
            raise ResourceHashMismatchError(
                f"delivery source changed while copying: {source}"
            )
        _replace_with_bounded_retry(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
