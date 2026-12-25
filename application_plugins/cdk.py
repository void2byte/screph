"""Verified source-free CDK delivery for plugin authoring in installed Screph."""
from __future__ import annotations

from hashlib import sha256
from importlib.resources import files
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import stat
from zipfile import ZipFile

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_UNPACKED_BYTES = 32 * 1024 * 1024


def _verified_members(archive_bytes):
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ValueError("plugin_cdk_archive_too_large")
    with ZipFile(BytesIO(archive_bytes)) as archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        if len(names) != len({name.casefold() for name in names}) or len(names) > 512:
            raise ValueError("plugin_cdk_duplicate_or_excess_members")
        if sum(item.file_size for item in infos) > MAX_UNPACKED_BYTES:
            raise ValueError("plugin_cdk_unpacked_limit")
        for item in infos:
            path = PurePosixPath(item.filename)
            if (item.orig_filename != item.filename or path.is_absolute() or not path.parts
                    or path.as_posix() != item.filename or ".." in path.parts
                    or "\\" in item.filename or ":" in item.filename or item.is_dir()
                    or any(part.endswith((" ", ".")) or part.split(".")[0].upper() in {
                        "CON", "PRN", "AUX", "NUL", *("COM" + str(i) for i in range(1, 10)),
                        *("LPT" + str(i) for i in range(1, 10))} for part in path.parts)
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError("plugin_cdk_invalid_member")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("format") != "screph.cdk.manifest.v1" or manifest.get("scope") != "entire_application":
            raise ValueError("plugin_cdk_manifest_invalid")
        expected = manifest.get("files")
        if not isinstance(expected, dict) or set(names) != {*expected, "manifest.json"}:
            raise ValueError("plugin_cdk_manifest_members_mismatch")
        members = {}
        for name in names:
            data = archive.read(name)
            if name != "manifest.json":
                metadata = expected[name]
                if metadata.get("bytes") != len(data) or metadata.get("sha256") != sha256(data).hexdigest():
                    raise ValueError("plugin_cdk_integrity_mismatch:" + name)
            members[name] = data
        contract = json.loads(members["contract.json"])
        if contract.get("format") != "screph.application-cdk.v1":
            raise ValueError("plugin_cdk_contract_version_unsupported")
        return members


def export_for_agent(destination) -> dict:
    """Copy verified contract files to a NEW directory. Does not read app sources."""
    target = Path(destination).expanduser().resolve()
    if target.exists():
        raise FileExistsError(target)
    raw = files("application_plugins").joinpath("resources", "screph-cdk-v1.zip").read_bytes()
    members = _verified_members(raw)
    target.mkdir(parents=True, exist_ok=False)
    for name, data in members.items():
        path = target.joinpath(*PurePosixPath(name).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
    archive_path = target / "screph-cdk-v1.zip"
    with archive_path.open("xb") as output:
        output.write(raw)
    return {"path": str(target), "archive": str(archive_path),
            "sha256": sha256(raw).hexdigest(), "files": len(members)}


__all__ = ["export_for_agent"]
