"""Shared native-pack envelope; parsing makes no trust or readiness claim."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
import zipfile

from runtime.pack_target import NativePackTarget, PackTargetError
from runtime.pack_archive import ArchiveBoundsError, check_zip_bounds


PACK_SCHEMA_VERSION = 2
PACK_FORMAT = "screph-runtime-dependency-external-pack"
ARCHIVE_FORMAT = "screph-runtime-dependency-external-pack-archive"
ARCHIVE_SIGNATURE_FORMAT = "screph-runtime-dependency-external-pack-archive-signature"
PUBLICATION_FORMAT = "screph-runtime-dependency-publication-manifest"
_FORMATS = frozenset({PACK_FORMAT, ARCHIVE_FORMAT, PUBLICATION_FORMAT})
MAX_PACK_MANIFEST_BYTES = 5 * 1024 * 1024


def pack_envelope(format_name: str, target: NativePackTarget) -> dict[str, object]:
    """Build the same target identity for inner, archive and publication data."""
    if format_name not in _FORMATS or type(target) is not NativePackTarget:
        raise PackTargetError("pack_envelope_invalid")
    return {
        "schema_version": PACK_SCHEMA_VERSION,
        "format": format_name,
        "target": target.to_document(),
        "target_key": target.sha256_key,
    }


def read_pack_target(
    payload: Mapping[str, object], *, expected_format: str,
) -> NativePackTarget:
    """Reject legacy metadata and mismatched identity without host inference."""
    if (
        expected_format not in _FORMATS
        or not isinstance(payload, Mapping)
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != PACK_SCHEMA_VERSION
        or payload.get("format") != expected_format
    ):
        raise PackTargetError("pack_envelope_invalid")
    target = NativePackTarget.from_document(payload.get("target"))
    if payload.get("target_key") != target.sha256_key:
        raise PackTargetError("pack_target_key_mismatch")
    return target


def target_path_segment(target: NativePackTarget) -> str:
    """Filesystem-safe full digest; identities never share a cache/channel."""
    if type(target) is not NativePackTarget:
        raise PackTargetError("pack_target_invalid")
    return target.sha256_key.replace(":", "-", 1)


def read_pack_document_bytes(content: bytes) -> dict[str, object]:
    """Decode bounded unambiguous JSON metadata, independent of its envelope."""
    if type(content) is not bytes or not 0 < len(content) <= MAX_PACK_MANIFEST_BYTES:
        raise PackTargetError("pack_manifest_budget_exceeded")

    def unique_object(items):
        result = {}
        for key, value in items:
            if key in result:
                raise PackTargetError("pack_manifest_duplicate_field")
            result[key] = value
        return result

    def invalid_constant(_value):
        raise PackTargetError("pack_manifest_invalid")

    try:
        payload = json.loads(content.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=invalid_constant)
        if type(payload) is not dict:
            raise PackTargetError("pack_manifest_invalid")
        return payload
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, PackTargetError):
            raise
        raise PackTargetError("pack_manifest_invalid") from exc


def read_pack_document(path: Path) -> dict[str, object]:
    with path.open("rb") as stream:
        return read_pack_document_bytes(stream.read(MAX_PACK_MANIFEST_BYTES + 1))


def read_archive_pack_manifest(archive_path: Path) -> tuple[dict[str, object], str]:
    """Read the one bounded inner manifest and its hash without extracting ZIP.

    The caller verifies the archive signature separately before treating this
    declaration as authenticated. Outer sidecars cannot override its target.
    """
    try:
        with archive_path.open("rb") as source:
            check_zip_bounds(source, max_archive_bytes=32 * 1024**3,
                             max_members=100_000, max_central_directory_bytes=32 * 1024**2)
            with zipfile.ZipFile(source) as archive:
                matches = [info for info in archive.infolist() if info.filename == "manifest.json"]
                if len(matches) != 1 or not 0 < matches[0].file_size <= MAX_PACK_MANIFEST_BYTES:
                    raise PackTargetError("pack_archive_manifest_invalid")
                with archive.open(matches[0]) as stream:
                    content = stream.read(MAX_PACK_MANIFEST_BYTES + 1)
        if len(content) > MAX_PACK_MANIFEST_BYTES:
            raise PackTargetError("pack_archive_manifest_invalid")
        payload = read_pack_document_bytes(content)
        read_pack_target(payload, expected_format=PACK_FORMAT)
        return payload, hashlib.sha256(content).hexdigest()
    except (OSError, UnicodeError, ValueError, zipfile.BadZipFile, RecursionError, ArchiveBoundsError) as exc:
        if isinstance(exc, PackTargetError):
            raise
        raise PackTargetError("pack_archive_manifest_invalid") from exc
