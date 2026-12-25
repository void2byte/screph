"""Conservative capability probe for editable project roots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

from .locking import ProjectLockMetadata, ProjectWriterLock
from .lock_probe_helper import LOCK_PROBE_UNAVAILABLE_EXIT_CODE
from .paths import MAX_ARTIFACT_REF_LENGTH
from .safe_fs import PinnedDirectory, _windows_extended_path
from .storage import AtomicFileStore


class FilesystemKind(StrEnum):
    CLOUD_SYNC = "cloud_sync"
    LOCAL = "local"
    REMOVABLE = "removable"
    REMOTE = "remote"
    UNKNOWN = "unknown"
    VOLATILE = "volatile"


_REMOTE_POSIX_FILESYSTEMS = frozenset(
    {
        "9p",
        "afs",
        "ceph",
        "cifs",
        "davfs",
        "davfs2",
        "fuse.rclone",
        "fuse.s3fs",
        "fuse.sshfs",
        "gpfs",
        "glusterfs",
        "lustre",
        "nfs",
        "nfs4",
        "smb3",
    }
)

_LOCAL_POSIX_FILESYSTEMS = frozenset(
    {
        "apfs",
        "btrfs",
        "exfat",
        "ext2",
        "ext3",
        "ext4",
        "f2fs",
        "hfs",
        "hfsplus",
        "jfs",
        "ntfs",
        "ntfs3",
        "overlay",
        "reiserfs",
        "ufs",
        "vfat",
        "xfs",
        "zfs",
    }
)

_VOLATILE_POSIX_FILESYSTEMS = frozenset({"ramfs", "tmpfs"})


@dataclass(frozen=True, slots=True)
class FilesystemProbeResult:
    root: Path
    kind: FilesystemKind
    lock_contention_confirmed: bool
    path_budget_confirmed: bool
    immutable_create_confirmed: bool
    atomic_replace_confirmed: bool
    read_back_confirmed: bool
    supported_for_edit: bool
    failure_code: str | None = None


def _kind_for_windows_drive_type(drive_type: int) -> FilesystemKind:
    if drive_type == 3:  # DRIVE_FIXED
        return FilesystemKind.LOCAL
    if drive_type in {2, 5}:  # DRIVE_REMOVABLE, DRIVE_CDROM
        return FilesystemKind.REMOVABLE
    if drive_type == 4:  # DRIVE_REMOTE
        return FilesystemKind.REMOTE
    if drive_type == 6:  # DRIVE_RAMDISK
        return FilesystemKind.VOLATILE
    return FilesystemKind.UNKNOWN


def _windows_filesystem_kind(path: Path) -> FilesystemKind:
    import ctypes

    cloud_sync = _windows_cloud_sync_root_state(path)
    if cloud_sync is True:
        return FilesystemKind.CLOUD_SYNC
    if cloud_sync is None:
        return FilesystemKind.UNKNOWN
    drive_type = int(ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)))
    return _kind_for_windows_drive_type(drive_type)


def _windows_cloud_sync_root_state(path: Path) -> bool | None:
    """Use the Cloud Files registry API; None means the query was inconclusive."""

    import ctypes

    try:
        cloud_api = ctypes.WinDLL("CldApi.dll")
        get_sync_root = cloud_api.CfGetSyncRootInfoByPath
    except (AttributeError, OSError):
        return None
    get_sync_root.argtypes = (
        ctypes.c_wchar_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    )
    get_sync_root.restype = ctypes.c_long
    basic_info = ctypes.c_longlong()
    returned_length = ctypes.c_uint32()
    result = int(
        get_sync_root(
            str(path.resolve(strict=True)),
            0,  # CF_SYNC_ROOT_INFO_BASIC
            ctypes.byref(basic_info),
            ctypes.sizeof(basic_info),
            ctypes.byref(returned_length),
        )
    )
    if result == 0:
        return True
    unsigned = ctypes.c_uint32(result).value
    if (unsigned & 0xFFFF0000) == 0x80070000:
        win32_code = unsigned & 0xFFFF
        # These are the documented/observed "not under a registered sync
        # root" results: ERROR_INVALID_FUNCTION,
        # ERROR_CLOUD_FILE_NOT_UNDER_SYNC_ROOT and
        # ERROR_NOT_A_CLOUD_SYNC_ROOT.
        if win32_code in {1, 390, 405}:
            return False
    return None


def _decode_mountinfo_path(value: str) -> str | None:
    replacements = {
        "040": " ",
        "011": "\t",
        "012": "\n",
        "134": "\\",
    }

    invalid_escape = False

    def replace(match: re.Match[str]) -> str:
        nonlocal invalid_escape
        code = match.group(1)
        replacement = replacements.get(code)
        if replacement is None:
            invalid_escape = True
            return match.group(0)
        return replacement

    decoded = re.sub(r"\\([0-9]{3})", replace, value)
    return None if invalid_escape else decoded


def _kind_from_posix_mountinfo(resolved: Path, mountinfo_text: str) -> FilesystemKind:
    best_mount: Path | None = None
    best_type = ""
    for line in mountinfo_text.splitlines():
        before, separator, after = line.partition(" - ")
        if not separator:
            continue
        fields = before.split()
        after_fields = after.split()
        if len(fields) < 5 or not after_fields:
            continue
        decoded_mount = _decode_mountinfo_path(fields[4])
        if decoded_mount is None:
            return FilesystemKind.UNKNOWN
        mount = Path(decoded_mount)
        try:
            resolved.relative_to(mount)
        except ValueError:
            continue
        if best_mount is None or len(mount.parts) > len(best_mount.parts):
            best_mount = mount
            best_type = after_fields[0]
    if best_mount is None:
        return FilesystemKind.UNKNOWN
    normalized_type = best_type.casefold()
    if normalized_type in _REMOTE_POSIX_FILESYSTEMS:
        return FilesystemKind.REMOTE
    if normalized_type in _VOLATILE_POSIX_FILESYSTEMS:
        return FilesystemKind.VOLATILE
    if normalized_type in _LOCAL_POSIX_FILESYSTEMS:
        return FilesystemKind.LOCAL
    return FilesystemKind.UNKNOWN


def _posix_filesystem_kind(path: Path) -> FilesystemKind:
    mountinfo = Path("/proc/self/mountinfo")
    if not mountinfo.is_file():
        return FilesystemKind.UNKNOWN
    resolved = path.resolve(strict=True)
    return _kind_from_posix_mountinfo(
        resolved,
        mountinfo.read_text(encoding="utf-8"),
    )


def classify_filesystem(path: str | os.PathLike[str]) -> FilesystemKind:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() or not candidate.is_dir() or candidate.is_symlink():
        return FilesystemKind.UNKNOWN
    if os.name == "nt":
        return _windows_filesystem_kind(candidate)
    return _posix_filesystem_kind(candidate)


def _failure(root: Path, kind: FilesystemKind, code: str) -> FilesystemProbeResult:
    return FilesystemProbeResult(
        root=root,
        kind=kind,
        lock_contention_confirmed=False,
        path_budget_confirmed=False,
        immutable_create_confirmed=False,
        atomic_replace_confirmed=False,
        read_back_confirmed=False,
        supported_for_edit=False,
        failure_code=code,
    )


def _project_lock_contender_command(
    root: Path,
    *,
    executable: str | None = None,
    packaged: bool | None = None,
) -> tuple[str, ...]:
    runtime_executable = str(executable or sys.executable)
    is_packaged = (
        bool(getattr(sys, "frozen", False) or globals().get("__compiled__"))
        if packaged is None
        else bool(packaged)
    )
    if is_packaged:
        return (
            runtime_executable,
            "--internal-project-lock-probe",
            str(root),
        )
    return (
        runtime_executable,
        "-m",
        "project_core.lock_probe_helper",
        str(root),
    )


def _maximum_artifact_ref() -> str:
    # Three separators plus four portable segments exercise the public v1
    # length limit exactly, including long-path behavior on Windows.
    final_length = MAX_ARTIFACT_REF_LENGTH - (128 * 3) - 3
    value = "/".join(("a" * 128, "b" * 128, "c" * 128, "d" * final_length))
    if len(value) != MAX_ARTIFACT_REF_LENGTH:
        raise AssertionError("filesystem probe ref does not match the public limit")
    return value


def probe_project_filesystem(
    path: str | os.PathLike[str],
) -> FilesystemProbeResult:
    """Probe real primitives and remove only synthetic artifact-test data.

    The real project lock file is a persistent coordination authority and is
    deliberately retained after the probe.
    """

    root = Path(path).expanduser()
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        return _failure(root, FilesystemKind.UNKNOWN, "root_unavailable")
    root = root.resolve(strict=True)
    kind = classify_filesystem(root)
    if kind is FilesystemKind.CLOUD_SYNC:
        return _failure(root, kind, "cloud_sync_root_blocked")
    if kind is FilesystemKind.REMOTE:
        return _failure(root, kind, "remote_filesystem_blocked")
    if kind is FilesystemKind.REMOVABLE:
        return _failure(root, kind, "removable_filesystem_blocked")
    if kind is FilesystemKind.VOLATILE:
        return _failure(root, kind, "volatile_filesystem_blocked")
    if kind is FilesystemKind.UNKNOWN:
        return _failure(root, kind, "filesystem_kind_unconfirmed")

    root_stat = root.stat(follow_symlinks=False)
    root_parent = root.parent.resolve(strict=True)
    parent_stat = root_parent.stat(follow_symlinks=False)
    # For an ordinary project, a sibling probe exercises the exact adjacent
    # coordination parent. If the project itself is a mount point, keep the
    # artifact probe inside that mount to preserve same-volume hard links.
    probe_parent = (
        root
        if int(root_stat.st_dev) != int(parent_stat.st_dev)
        else root_parent
    )
    probe_root = probe_parent / f".screph-fs-probe-{uuid.uuid4().hex}"
    atomic_coordination_parent = probe_parent / ".screph-locks"
    atomic_coordination_parent_preexisting = atomic_coordination_parent.exists()
    coordination_root: Path | None = None
    root_pin: PinnedDirectory | None = None
    probe_parent_pin: PinnedDirectory | None = None
    probe_pin: PinnedDirectory | None = None
    lock_confirmed = False
    path_budget_confirmed = False
    immutable_confirmed = False
    replace_confirmed = False
    read_back_confirmed = False
    failure_code: str | None = None
    try:
        root_pin = PinnedDirectory(root)
        root_pin.__enter__()
        if probe_parent != root:
            probe_parent_pin = PinnedDirectory(probe_parent)
            probe_parent_pin.__enter__()
        probe_pin = PinnedDirectory(
            probe_parent,
            (probe_root.name,),
            create=True,
        )
        probe_pin.__enter__()

        owner = ProjectLockMetadata(
            project_id="project:filesystem-probe-parent",
            pid=os.getpid(),
            process_started_at="2026-08-23T00:00:00Z",
            nonce=f"filesystem-probe-parent:{uuid.uuid4().hex}",
            app_version="filesystem-probe-v1",
        )
        with ProjectWriterLock(root, owner):
            contender = subprocess.run(
                _project_lock_contender_command(root),
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if contender.returncode == LOCK_PROBE_UNAVAILABLE_EXIT_CODE:
                lock_confirmed = True
            else:
                failure_code = "lock_contention_unconfirmed"

        if failure_code is None:
            store = AtomicFileStore(probe_root)
            coordination_root = store.coordination_root
            immutable = store.create_immutable_bytes(
                "immutable.bin",
                b"screph-filesystem-probe-v1",
            )
            immutable_confirmed = (
                store.read_bytes("immutable.bin") == b"screph-filesystem-probe-v1"
            )
            first = store.create_pointer_json(
                "pointer.json",
                {"previous": None, "revision": 1},
                revision_field="revision",
                previous_digest_field="previous",
            )
            second = store.replace_pointer_json(
                "pointer.json",
                {"previous": first.content_sha256, "revision": 2},
                expected_current_digest=first.content_sha256,
                expected_revision=1,
                revision_field="revision",
                previous_digest_field="previous",
            )
            replace_confirmed = first.content_sha256 != second.content_sha256
            read_back_confirmed = store.current_digest("pointer.json") == (
                second.content_sha256
            )
            immutable_confirmed = immutable_confirmed and (
                store.current_digest("immutable.bin") == immutable.content_sha256
            )
            maximum_ref = _maximum_artifact_ref()
            maximum = store.create_immutable_bytes(
                maximum_ref,
                b"screph-path-budget-v1",
            )
            path_budget_confirmed = (
                store.current_digest(maximum_ref) == maximum.content_sha256
            )
            if not path_budget_confirmed:
                failure_code = "path_budget_unconfirmed"
    except subprocess.TimeoutExpired:
        failure_code = failure_code or "lock_probe_timeout"
    except Exception:
        failure_code = failure_code or "probe_operation_failed"
    finally:
        try:
            if probe_pin is not None:
                probe_pin.close()
            if probe_root.exists():
                is_junction = getattr(probe_root, "is_junction", None)
                if (
                    probe_root.is_symlink()
                    or (is_junction is not None and is_junction())
                    or probe_root.resolve(strict=True).parent != probe_parent
                ):
                    raise RuntimeError("probe root identity is unsafe during cleanup")
                shutil.rmtree(
                    _windows_extended_path(probe_root)
                    if os.name == "nt"
                    else probe_root
                )
            if coordination_root is not None and coordination_root.exists():
                resolved_coordination = coordination_root.resolve(strict=True)
                resolved_coordination.relative_to(probe_parent)
                is_junction = getattr(coordination_root, "is_junction", None)
                if coordination_root.is_symlink() or (
                    is_junction is not None and is_junction()
                ):
                    raise RuntimeError("probe coordination root is link-like")
                shutil.rmtree(
                    _windows_extended_path(coordination_root)
                    if os.name == "nt"
                    else coordination_root
                )
            if (
                not atomic_coordination_parent_preexisting
                and atomic_coordination_parent.is_dir()
                and not any(atomic_coordination_parent.iterdir())
            ):
                atomic_coordination_parent.rmdir()
        except Exception:
            failure_code = failure_code or "probe_cleanup_failed"
        finally:
            if probe_parent_pin is not None:
                probe_parent_pin.close()
            if root_pin is not None:
                root_pin.close()

    supported = all(
        (
            lock_confirmed,
            path_budget_confirmed,
            immutable_confirmed,
            replace_confirmed,
            read_back_confirmed,
            failure_code is None,
        )
    )
    return FilesystemProbeResult(
        root=root,
        kind=kind,
        lock_contention_confirmed=lock_confirmed,
        path_budget_confirmed=path_budget_confirmed,
        immutable_create_confirmed=immutable_confirmed,
        atomic_replace_confirmed=replace_confirmed,
        read_back_confirmed=read_back_confirmed,
        supported_for_edit=supported,
        failure_code=failure_code,
    )


__all__ = [
    "FilesystemKind",
    "FilesystemProbeResult",
    "classify_filesystem",
    "probe_project_filesystem",
]
