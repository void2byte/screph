"""Ownership-aware working-copy publication; immutable archive remains elsewhere."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Mapping
import uuid

from .contracts import CVCodeBundle, CVCodeError, canonical_bytes, digest


def _relative_path(name: str) -> str:
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise CVCodeError("unsafe_code_path", "CV working source path must be relative POSIX text.")
    path = PurePosixPath(name)
    parts = name.split("/")
    if (path.is_absolute() or any(part in {"", ".", ".."} or part[-1:] in {".", " "}
            or any(ord(c) < 32 or c in '<>"|?*' for c in part)
            or PureWindowsPath(part).is_reserved()
            or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.IGNORECASE)
            for part in parts)):
        raise CVCodeError("unsafe_code_path", f"Unsafe CV source path: {name}.")
    return path.as_posix()


def _regular_target(root: Path, relative: str) -> Path:
    path = root / _relative_path(relative)
    if not path.resolve().is_relative_to(root):
        raise CVCodeError("unsafe_code_path", "CV working source path escapes the workspace.")
    for ancestor in [path, *path.parents]:
        if ancestor == root:
            break
        if ancestor.is_symlink() or (hasattr(ancestor, "is_junction") and ancestor.is_junction()):
            raise CVCodeError("unsafe_code_path", "CV source path traverses a link or junction.")
    if path.exists() and not path.is_file():
        raise CVCodeError("unsafe_code_path", "CV source target is not a regular file.")
    if path.exists() and path.stat().st_nlink != 1:
        raise CVCodeError("unsafe_code_path", "CV source target has hard links.")
    return path


def _bounded_read(path: Path, limit: int = 64 * 1024 * 1024):
    if not path.exists():
        return None
    if path.stat().st_size > limit:
        raise CVCodeError("code_files_limit", "Existing CV working source exceeds its read limit.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise CVCodeError("code_files_limit", "CV working source grew beyond its read limit.")
    return data


def materialize_code_files(files: Mapping[str, bytes], workspace_root: str | Path, owner_id: str,
                           *, publish_last: tuple[str, ...] = ()) -> dict:
    """Publish declared sources with prior hashes; preserve edited retired sources.

    Empty files retires only unchanged owned projections. Unknown neighbours and
    edited files are never overwritten/deleted. Returns absolute file paths.
    """
    from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes

    if not isinstance(owner_id, str) or not owner_id or len(owner_id) > 512:
        raise CVCodeError("invalid_code_owner", "CV source publication needs a stable owner ID.")
    if not isinstance(files, Mapping) or any(not isinstance(v, bytes) for v in files.values()):
        raise CVCodeError("invalid_code_files", "CV code files must contain exact bytes.")
    if len(files) > 512 or sum(map(len, files.values())) > 64 * 1024 * 1024:
        raise CVCodeError("code_files_limit", "CV working source package exceeds 512 files / 64 MiB.")
    candidate_root = Path(workspace_root).absolute()
    if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
           for p in [candidate_root, *candidate_root.parents]):
        raise CVCodeError("unsafe_code_path", "CV workspace traverses a link or junction.")
    root = candidate_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    normalized = {_relative_path(k): v for k, v in files.items()}
    if not isinstance(publish_last, tuple) or len(set(publish_last)) != len(publish_last) or any(name not in normalized for name in publish_last):
        raise CVCodeError("invalid_code_publication_order", "publish_last must name distinct declared source files.")
    if len({name.casefold() for name in normalized}) != len(normalized):
        raise CVCodeError("code_path_collision", "CV source paths collide on the target filesystem.")
    ownership_relative = ".screph/cv_source_ownership/" + digest(owner_id.encode()) + ".json"
    names_folded = {n.casefold() for n in normalized}
    if any(n.casefold().startswith(".screph/") for n in normalized) or any(
            parent.as_posix().casefold() in names_folded
            for name in normalized for parent in PurePosixPath(name).parents if str(parent) != "."):
        raise CVCodeError("code_path_collision", "CV paths collide with a directory or ownership metadata.")
    ownership = _regular_target(root, ownership_relative)
    before = _bounded_read(ownership, 256 * 1024)
    try:
        previous = json.loads(before) if before else {"schema_version": 1, "owner_id": owner_id, "files": {}}
    except (ValueError, UnicodeError) as exc:
        raise CVCodeError("invalid_code_ownership", "CV source ownership record is invalid JSON.") from exc
    if not isinstance(previous, dict) or previous.get("schema_version") != 1 or previous.get("owner_id") != owner_id or not isinstance(previous.get("files"), dict):
        raise CVCodeError("invalid_code_ownership", "CV source ownership record is invalid.")
    previous_files = previous["files"]
    if len(previous_files) > 512 or any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)
                                       for v in previous_files.values()):
        raise CVCodeError("invalid_code_ownership", "CV source ownership digests are invalid.")
    if any(n.casefold().startswith(".screph/") for n in previous_files):
        raise CVCodeError("invalid_code_ownership", "CV source ownership cannot own its own metadata.")
    all_names = set(normalized) | set(previous_files)
    if len({name.casefold() for name in all_names}) != len(all_names):
        raise CVCodeError("code_path_collision", "CV source paths alias an existing owned path.")
    paths = {name: _regular_target(root, name) for name in all_names}
    changed = {}
    preserved = []
    current_bytes = 0
    for name, path in paths.items():
        current = _bounded_read(path)
        current_bytes += len(current) if current is not None else 0
        if current_bytes > 64 * 1024 * 1024:
            raise CVCodeError("code_files_limit", "Existing CV source files exceed the 64 MiB working-copy limit.")
        expected = previous_files.get(name)
        if name in normalized:
            if current is not None and (not expected or digest(current) != expected):
                raise CVCodeError("code_working_copy_conflict", f"Working CV source has changes or another owner: {name}.")
            changed[name] = (current, normalized[name])
        elif current is not None:
            if digest(current) == expected:
                changed[name] = (current, None)
            else:
                preserved.append(name)
    new_record = canonical_bytes({"schema_version": 1, "owner_id": owner_id,
                                  "files": {name: digest(data) for name, data in sorted(normalized.items())}}) + b"\n"
    with guard_codegen_workspace_writes([ownership, *(paths[name] for name in changed)]):
        if _bounded_read(_regular_target(root, ownership_relative), 256 * 1024) != before:
            raise CVCodeError("stale_code_ownership", "CV source ownership changed before publication.")
        for name, (old, _new) in changed.items():
            if _bounded_read(_regular_target(root, name)) != old:
                raise CVCodeError("code_working_copy_conflict", f"CV source changed before publication: {name}.")
        completed = []
        try:
            for name, (_old, new) in sorted(changed.items(), key=lambda item: (item[0] in publish_last, item[0])):
                path = paths[name]
                if new is None:
                    path.unlink()
                else:
                    _atomic_bytes(path, new)
                completed.append(name)
            _atomic_bytes(ownership, new_record)
        except OSError:
            for name in reversed(completed):
                old, new = changed[name]
                path = paths[name]
                if (path.read_bytes() if path.exists() else None) != new:
                    continue  # A concurrent external editor owns the newer bytes.
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_bytes(path, old)
            raise
    return {"owner_id": owner_id, "workspace_root": str(root), "ownership_ref": ownership_relative,
            "paths": {name: str(root / name) for name in sorted(normalized)},
            "files": {name: digest(data) for name, data in sorted(normalized.items())},
            "preserved_paths": [str(root / name) for name in preserved]}


def _atomic_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the sibling temporary name short on Windows (the owner name is a hash).
    temp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def materialize_bundle(bundle: CVCodeBundle, workspace_root: str | Path, *, preserve_edits: bool = False) -> dict:
    if not bundle.ready:
        raise CVCodeError("unsupported_bundle", "Cannot materialize an incomplete CV bundle.")
    owner_id = "cv-subject:" + bundle.subject_id
    if preserve_edits:
        candidate = Path(workspace_root).absolute()
        if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
               for p in [candidate, *candidate.parents]):
            raise CVCodeError("unsafe_code_path", "CV workspace traverses a link or junction.")
        root = candidate.resolve()
        ownership_relative = ".screph/cv_source_ownership/" + digest(owner_id.encode()) + ".json"
        data = _bounded_read(_regular_target(root, ownership_relative), 256 * 1024)
        if data:
            expected = {"schema_version": 1, "owner_id": owner_id,
                        "files": {name: digest(source) for name, source in sorted(bundle.files.items())}}
            try:
                matches = json.loads(data) == expected
            except (ValueError, UnicodeError):
                matches = False
            if not matches:
                raise CVCodeError("code_working_copy_conflict", "The existing CV working copy belongs to another source snapshot.")
            paths = {name: _regular_target(root, name) for name in bundle.files}
            if not all(path.is_file() for path in paths.values()):
                raise CVCodeError("code_working_copy_conflict", "An owned CV source is missing; inspect the working copy in Screph Code.")
            return {"owner_id": owner_id, "workspace_root": str(root), "ownership_ref": ownership_relative,
                    "paths": {name: str(path) for name, path in paths.items()}, "files": expected["files"],
                    "preserved_paths": [str(path) for path in paths.values()]}
    return materialize_code_files(bundle.files, workspace_root, owner_id)
