"""Strict, non-executing standalone Industrial package verification.

The manifest is an inventory, never Python source or shell commands.
An execution snapshot contains only declared, digest-checked bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType

SCHEMA = "screph.industrial-package.v1"
MAX_FILES = 512
MAX_TOTAL = 64 * 1024 * 1024
MAX_MANIFEST = 256 * 1024


class IndustrialPackageError(ValueError):
    pass


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise IndustrialPackageError("Duplicate manifest key")
        result[key] = value
    return result


def _relative(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise IndustrialPackageError("Invalid relative package path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value or any(p in ("", ".", "..") for p in value.split("/")):
        raise IndustrialPackageError("Package path escape")
    if any(p.endswith((".", " ")) or p.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))} for p in path.parts):
        raise IndustrialPackageError("Nonportable package path")
    return path


def _read(root, relative, maximum):
    path = root
    for part in _relative(relative).parts:
        path = path / part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise IndustrialPackageError("Symlink/reparse package path")
    if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
        raise IndustrialPackageError("Invalid or oversized package file")
    data = path.read_bytes()
    if len(data) > maximum:
        raise IndustrialPackageError("Package file grew beyond limit")
    return data


@dataclass(frozen=True)
class IndustrialPackage:
    manifest_path: Path
    identity: str
    title: str
    minimum_python: tuple[int, int]
    entrypoint: str
    arguments: tuple[str, ...]
    digest: str
    files: object


def inspect_industrial_package(manifest_path) -> IndustrialPackage:
    try:
        path = Path(manifest_path).absolute()
        # Do not resolve symlinks before checking the complete ancestry.
        for parent in (path, *path.parents):
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise IndustrialPackageError("Manifest ancestry is a symlink/reparse point")
        data = _read(path.parent, path.name, MAX_MANIFEST)
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
        fields = {"schema", "identity", "title", "mode", "runtime", "entrypoint", "arguments", "files"}
        if not isinstance(doc, dict) or set(doc) != fields or doc["schema"] != SCHEMA or doc["mode"] != "industrial":
            raise IndustrialPackageError("Unsupported Industrial manifest schema/mode")
        if not isinstance(doc["runtime"], dict) or doc["runtime"] not in (
            {"kind": "python", "minimum_version": "3.11", "requirements": "requirements.txt"},
            {"kind": "python", "minimum_version": "3.12", "requirements": "requirements.txt"},
        ):
            raise IndustrialPackageError("Unsupported runtime contract")
        if not isinstance(doc["identity"], str) or not re.fullmatch(r"[a-z][a-z0-9.-]{0,79}", doc["identity"]):
            raise IndustrialPackageError("Invalid identity")
        if not isinstance(doc["title"], str) or not 1 <= len(doc["title"]) <= 160:
            raise IndustrialPackageError("Invalid title")
        entry = _relative(doc["entrypoint"]).as_posix()
        if not entry.endswith(".py"):
            raise IndustrialPackageError("Python entrypoint required")
        args = doc["arguments"]
        if not isinstance(args, list) or len(args) > 32 or any(not isinstance(a, str) or "\0" in a or len(a) > 1024 for a in args):
            raise IndustrialPackageError("Invalid literal arguments")
        inventory = doc["files"]
        if not isinstance(inventory, dict) or not 1 <= len(inventory) <= MAX_FILES:
            raise IndustrialPackageError("Invalid package inventory")
        if entry not in inventory or "requirements.txt" not in inventory:
            raise IndustrialPackageError("Undeclared entrypoint/requirements")
        payload = {}; identities = set(); total = 0
        for name, digest in inventory.items():
            normalized = _relative(name).as_posix()
            if normalized.casefold() in identities:
                raise IndustrialPackageError("Case-insensitive duplicate path")
            identities.add(normalized.casefold())
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise IndustrialPackageError("Invalid SHA256")
            content = _read(path.parent, normalized, MAX_TOTAL-total)
            total += len(content)
            if hashlib.sha256(content).hexdigest() != digest:
                raise IndustrialPackageError(f"Changed package file: {name}")
            payload[name] = content
        return IndustrialPackage(path, doc["identity"], doc["title"], tuple(int(x) for x in doc['runtime']['minimum_version'].split('.')), entry, tuple(args),
                                 hashlib.sha256(data).hexdigest(), MappingProxyType(payload))
    except IndustrialPackageError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise IndustrialPackageError(f"Package unavailable or malformed: {exc}") from exc


def materialize_industrial_package(package: IndustrialPackage, destination: Path) -> Path:
    """Create a NEW owner-owned snapshot; never merge into an existing directory."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    try:
        for name, data in package.files.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
            target.chmod(0o444)
    except Exception:
        # Retain failed snapshot for owner cleanup; never execute partial bytes.
        raise IndustrialPackageError("Execution snapshot could not be completed")
    return destination / package.entrypoint

def build_industrial_launch_spec(package, snapshot_root, *, settings_manager=None, python_command=None, environment_source=None):
    """Use existing explicit runtime selection; child verifies the full snapshot."""
    from runtime.process_host import ProcessLaunchSpec, ProcessProtocolMode, ProcessSubjectRef
    from .runtime_launch import (
        _normalize_python_command, _resolve_executable, resolve_python_command,
        snapshot_python_final_code_environment,
    )
    command = _normalize_python_command(python_command) if python_command is not None else resolve_python_command(package.manifest_path.parent/package.entrypoint, settings_manager=settings_manager)
    executable = _resolve_executable(command[0])
    root = Path(snapshot_root).absolute()
    inventory = {name: hashlib.sha256(data).hexdigest() for name, data in package.files.items()}
    bootstrap = """import hashlib,json,os,runpy,stat,sys
from pathlib import Path
if sys.version_info < REQUIRED_PYTHON:
    raise SystemExit('Industrial package requires Python '+'.'.join(map(str,REQUIRED_PYTHON)))
root=Path(sys.argv[1])
inventory=json.loads(sys.argv[2])
manifest=Path(sys.argv[4])
def verify(path,digest,maximum):
    for ancestor in (path,*path.parents):
        info=ancestor.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise SystemExit('Industrial integrity failure: symlink/reparse '+str(path))
    info=path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size>maximum:
        raise SystemExit('Industrial integrity failure: size/type '+str(path))
    with path.open('rb') as stream:
        data=stream.read(maximum+1)
    if len(data)>maximum or hashlib.sha256(data).hexdigest()!=digest:
        raise SystemExit('Industrial integrity failure: changed '+str(path))
# Actual-start preflight belongs to the controlled child, never catalogue/Qt I/O.
verify(manifest,sys.argv[5],262144)
for name,digest in inventory.items():
    verify(manifest.parent/name,digest,67108864)
    verify(root/name,digest,67108864)
entry=str(root/sys.argv[3])
sys.path.insert(0,str(root))
sys.argv=[entry,*sys.argv[6:]]
runpy.run_path(entry,run_name='__main__')
"""
    bootstrap = bootstrap.replace('REQUIRED_PYTHON', repr(package.minimum_python))
    return ProcessLaunchSpec(
        launch_id="industrial-package:"+package.digest,
        executable=str(executable),
        argv=(*command[1:], "-u", "-B", "-c", bootstrap, str(root),
              json.dumps(inventory, separators=(",", ":")), package.entrypoint,
              str(package.manifest_path), package.digest, *package.arguments),
        cwd=str(root),
        subject=ProcessSubjectRef(subject_id="industrial-package:"+package.identity,
                                  subject_revision="sha256:"+package.digest,
                                  file_path=str(package.manifest_path), digest="sha256:"+package.digest),
        environment=dict(snapshot_python_final_code_environment(environment_source)),
        protocol_mode=ProcessProtocolMode.NDJSON_V1,
        timeout_seconds=None, stop_grace_seconds=6.0,
        stdout_limit_bytes=1024*1024, stderr_limit_bytes=1024*1024,
    )
