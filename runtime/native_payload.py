"""Verified native implementations for explicitly selected external runtimes.

This is a delivery boundary, not a Python environment selector. The consumer
must check the external interpreter ABI before importing these extensions.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import struct
import sys

from utils.app_paths import get_resource_root
from utils.runtime_detection import is_packaged_runtime

GROUPS = frozenset({"cv-worker", "depth-worker", "cnc-runtime", "cv-export",
                    "ros-export", "ros-bridge", "demo-worker", "tour-detector"})
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024
MANIFEST = "native-payload.json"
MODULES = {
    "cv-worker": ("code_worker", "wire", "process_limits"), "depth-worker": ("vision",),
    "cnc-runtime": ("cnc_runtime",), "cv-export": ("algorithms", "_runtime", "_trace"),
    "ros-export": ("input_contract",), "ros-bridge": ("bridge_worker",), "demo-worker": ("cv_workflow_runner",),
    "tour-detector": ("tour_detector",),
}
SUFFIX = ".cpython-312-x86_64-linux-gnu.so"
CNC_EXAMPLE = "cnc_runtime/assets/examples/screph-generated/cv_354dcb7ec777f1df/"
CNC_SCAFFOLDS = {CNC_EXAMPLE + name for name in ("__init__.py", "pipeline.py", "verify_candidate.py")}
ABI_GUARD_SOURCE = (
    "import sys as _sys, sysconfig as _sysconfig, platform as _platform\n"
    "if (_sys.implementation.name != 'cpython' or _sys.version_info[:2] != (3, 12) "
    "or _sys.platform != 'linux' or _platform.machine().lower() != 'x86_64' "
    "or _sysconfig.get_config_var('SOABI') != 'cpython-312-x86_64-linux-gnu'):\n"
    "    raise RuntimeError('This Screph native export requires CPython 3.12 / "
    "Linux x86_64 (cpython-312-x86_64-linux-gnu); the selected interpreter is incompatible.')\n"
).encode("utf-8")


class NativePayloadError(ValueError):
    """An installed native implementation is missing or does not match its receipt."""


def payload_files(group: str) -> dict[str, bytes] | None:
    if group not in GROUPS:
        raise NativePayloadError(f"Unknown native payload group: {group}")
    base = get_resource_root() / "private-runtime" / group
    receipt = base / MANIFEST
    packaged_linux = sys.platform == "linux" and is_packaged_runtime(module_globals=globals())
    if any(p.is_symlink() for p in (base, *base.parents)):
        raise NativePayloadError(f"Linked native payload directory: {group}")
    if not receipt.exists():
        if packaged_linux or base.exists() or receipt.is_symlink():
            raise NativePayloadError(f"Missing native payload receipt: {group}")
        return None
    try:
        if receipt.is_symlink() or receipt.stat().st_size > 1024 * 1024:
            raise ValueError("invalid receipt file")
        metadata = json.loads(receipt.read_text("utf-8"))
        if (not isinstance(metadata, dict) or metadata.get("schema") != "screph.native-payload.v1"
                or metadata.get("group") != group
                or metadata.get("abi") != "cpython-312-x86_64-linux-gnu"):
            raise ValueError("unsupported payload schema, group or ABI")
        records = metadata["files"]
        if not isinstance(records, dict) or not records or len(records) > 512:
            raise ValueError("invalid payload inventory")
        expected_modules = {n + SUFFIX for n in MODULES[group]}
        if group == "cnc-runtime":
            expected_modules.update(CNC_EXAMPLE + n + SUFFIX for n in ("algorithms", "_runtime", "_trace"))
        if {n for n in records if n.endswith(".so")} != expected_modules:
            raise ValueError("native module inventory does not match the selected capability")
        if group == "cv-export" and "provenance.json" not in records:
            raise ValueError("native CV provenance is missing")
        result: dict[str, bytes] = {}
        total = 0
        for name, row in records.items():
            if not isinstance(name, str) or not isinstance(row, dict):
                raise ValueError("invalid payload member record")
            relative = PurePosixPath(name)
            if (not relative.parts or relative.is_absolute() or ".." in relative.parts
                    or "\\" in name or ":" in name or str(relative) != name
                    or name == MANIFEST):
                raise ValueError("invalid payload member path")
            source = base / relative
            if (any(parent.is_symlink() for parent in (source, *source.parents))
                    or not source.is_file() or not source.resolve().is_relative_to(base.resolve())):
                raise ValueError(f"missing or linked payload member: {name}")
            size = row["size"]
            if type(size) is not int or size < 0 or size > MAX_PAYLOAD_BYTES:
                raise ValueError(f"invalid payload size: {name}")
            total += size
            if total > MAX_PAYLOAD_BYTES or source.stat().st_size != size:
                raise ValueError(f"payload size mismatch: {name}")
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                raise ValueError(f"payload digest mismatch: {name}")
            if name.endswith(".so") and not (len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01"
                    and struct.unpack_from("<HHI", data, 16) == (3, 62, 1)
                    and struct.unpack_from("<H", data, 52)[0] == 64):
                raise ValueError(f"payload module is not ELF64 x86_64 ET_DYN: {name}")
            if relative.suffix in {".py", ".pyc", ".pyo", ".pyi"} and not (group == "cnc-runtime" and name in CNC_SCAFFOLDS):
                raise ValueError(f"source or bytecode in native payload: {name}")
            result[name] = data
        members = list(base.rglob("*"))
        if any(p.is_symlink() for p in members):
            raise ValueError("native payload contains an unrecorded link")
        actual = {p.relative_to(base).as_posix() for p in members if p.is_file()}
        if actual != set(records) | {MANIFEST}:
            raise ValueError("native payload contains unrecorded files")
        if not any(name.endswith(".so") for name in result):
            raise ValueError("native payload has no compiled implementation")
        return result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise NativePayloadError(f"Invalid native payload {group}: {exc}") from exc


def stage_payload(group: str, destination: Path) -> Path | None:
    files = payload_files(group)
    if files is None:
        return None
    destination = Path(destination)
    if destination.is_symlink():
        raise NativePayloadError("Native payload destination must not be a symlink")
    try:
        # Validate every target before writing, preserving unrelated caller files.
        for name in files:
            target = destination / name
            if (target.exists() or target.is_symlink()
                    or any(p.is_symlink() or p.exists() and not p.is_dir() for p in target.parents)):
                raise NativePayloadError(f"Native payload target already exists or is linked: {name}")
        destination.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
    except OSError as exc:
        raise NativePayloadError(f"Cannot stage native payload {group}: {exc}") from exc
    return destination
