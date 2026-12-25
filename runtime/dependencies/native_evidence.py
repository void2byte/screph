"""Bind Linux build evidence to a manifest's verified wheel inventory.

Shared by producers, offline verifiers and installers. Callers verify the
actual wheel bytes against the SBOM before accepting this binding. Validation
neither invokes the auditor nor grants runtime readiness or signature trust.
"""
from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
import stat
import zipfile

from runtime.pack_metadata import read_pack_document_bytes
from runtime.pack_target import NativePackTarget
from .native_audit_report import AUDIT_FORMAT, MAX_AUDIT_REPORT_BYTES, validate_audit_report


NATIVE_AUDIT_PATH = "build-evidence/linux-wheel-audit.json"
MAX_NATIVE_AUDIT_BYTES = MAX_AUDIT_REPORT_BYTES


class NativeEvidenceError(ValueError):
    pass


def read_native_audit_report(pack_root: Path) -> bytes | None:
    """Read the fixed evidence member, bounded and without loading any payload."""
    path = pack_root / NATIVE_AUDIT_PATH
    try:
        if path.parent.is_symlink():
            raise NativeEvidenceError("Native audit report directory cannot be a symbolic link")
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise NativeEvidenceError("Native audit report must be a regular file")
        if info.st_size > MAX_NATIVE_AUDIT_BYTES:
            raise NativeEvidenceError("Native audit report exceeds its byte budget")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise NativeEvidenceError("Native audit report must be a regular file")
            content = stream.read(MAX_NATIVE_AUDIT_BYTES + 1)
        if len(content) > MAX_NATIVE_AUDIT_BYTES:
            raise NativeEvidenceError("Native audit report exceeds its byte budget")
        return content
    except OSError as error:
        raise NativeEvidenceError("Native audit report cannot be read") from error


def read_native_audit_archive(archive: zipfile.ZipFile) -> bytes | None:
    """Read the one canonical evidence member before any archive extraction."""
    members = [info for info in archive.infolist() if info.filename == NATIVE_AUDIT_PATH]
    if not members:
        return None
    if len(members) != 1:
        raise NativeEvidenceError("Native audit report archive entry is ambiguous")
    member, = members
    if member.is_dir() or stat.S_IFMT(member.external_attr >> 16) not in {0, stat.S_IFREG}:
        raise NativeEvidenceError("Native audit report must be a regular file")
    if member.file_size > MAX_NATIVE_AUDIT_BYTES:
        raise NativeEvidenceError("Native audit report exceeds its byte budget")
    try:
        with archive.open(member) as stream:
            content = stream.read(MAX_NATIVE_AUDIT_BYTES + 1)
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        raise NativeEvidenceError("Native audit report archive entry cannot be read") from error
    if len(content) > MAX_NATIVE_AUDIT_BYTES or len(content) != member.file_size:
        raise NativeEvidenceError("Native audit report size mismatch")
    return content


def native_audit_binding(
    report_bytes: bytes,
    *,
    target: NativePackTarget,
    packages: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    if target.platform != "linux":
        raise NativeEvidenceError("Native Linux audit cannot describe another platform")
    if type(report_bytes) is not bytes or len(report_bytes) > MAX_NATIVE_AUDIT_BYTES:
        raise NativeEvidenceError("Native audit report exceeds its byte budget")
    inventory = {}
    for package in packages:
        if not isinstance(package, Mapping):
            raise NativeEvidenceError("Native audit wheel inventory entry is invalid")
        filename = package.get("wheel_filename")
        if type(filename) is not str or not filename or filename in inventory:
            raise NativeEvidenceError("Native audit wheel inventory is ambiguous")
        inventory[filename] = {
            "size_bytes": package.get("size_bytes"),
            "sha256": package.get("sha256"),
        }
    report = read_pack_document_bytes(report_bytes)
    validate_audit_report(report, expected_target=target, expected_wheels=inventory)
    return {
        "format": AUDIT_FORMAT,
        "path": NATIVE_AUDIT_PATH,
        "size_bytes": len(report_bytes),
        "sha256": hashlib.sha256(report_bytes).hexdigest(),
    }


def verify_native_audit_binding(
    manifest: Mapping[str, object],
    *,
    target: NativePackTarget,
    report_bytes: bytes | None,
) -> None:
    binding = manifest.get("native_audit")
    if target.platform != "linux":
        if "native_audit" in manifest or report_bytes is not None:
            raise NativeEvidenceError("Unexpected Linux audit evidence for another platform")
        return
    if type(binding) is not dict or report_bytes is None:
        raise NativeEvidenceError("Linux pack requires bound native audit evidence")
    sbom = manifest.get("sbom")
    if type(sbom) is not dict or type(sbom.get("packages")) is not list:
        raise NativeEvidenceError("Native audit requires a complete pack SBOM")
    expected = native_audit_binding(report_bytes, target=target, packages=sbom["packages"])
    if (set(binding) != set(expected)
            or type(binding.get("size_bytes")) is not int
            or binding != expected):
        raise NativeEvidenceError("Native audit binding differs from pack evidence")
