"""Resolve current Selector storage roles from explicit project references."""

from __future__ import annotations

import itertools
import json
import hashlib
import math
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from project_core.paths import (
    FORBIDDEN_PROJECT_NAME_CHARACTERS,
    ProjectNameProblem,
    project_name_problem,
)
from screph_process.messages import translate

from .result_project_adapter import (
    RESULT_PROJECT_JSON_ROLE,
    SOURCE_PROJECT_DIR_NAME,
    SOURCE_PROJECT_MARKER,
    resolve_result_project_source,
)


@dataclass(frozen=True)
class ProjectLocation:
    entry_path: Path
    canonical_path: Path
    workspace_root: Path
    project_name: str

    @property
    def source_root(self) -> Path:
        return self.canonical_path.parent


@dataclass(frozen=True)
class CodeProjectLocation:
    canonical_path: Path
    result_root: Path
    workspace_root: Path


def code_workspace_for_directory(directory: str | Path) -> Path:
    """Reuse the containing result project, including after reopening a subproject.

    Only current, explicit result manifests establish ownership. An arbitrary
    ancestor directory (or a git root) is never a Screph project declaration.
    """
    from .result_project_adapter import RESULT_MANIFEST_VERSION, RESULT_PROJECT_MANIFEST

    result_root = environment_root_for_directory(directory)
    workspace = result_root
    for parent in result_root.parents:
        marker = parent / RESULT_PROJECT_MANIFEST
        if not marker.is_file():
            continue
        declaration = read_project_object(marker)
        if declaration.get("schema_version") != RESULT_MANIFEST_VERSION:
            raise ValueError("Unsupported containing result manifest")
        source_ref = declaration.get("source_project_ref")
        if not isinstance(source_ref, str) or not source_ref:
            raise ValueError("Containing result manifest has no source project")
        source = safe_project_path(parent / source_ref)
        if not source.is_relative_to(parent):
            raise ValueError("Containing result source escapes its project")
        location = resolve_project_location(source)
        if location.workspace_root != parent:
            raise ValueError("Containing result manifest does not identify its source")
        workspace = parent
    return workspace


def resolve_code_project_location(
    entry: str | Path, *, workspace: str | Path | None = None,
) -> CodeProjectLocation:
    location = resolve_project_location(entry)
    return CodeProjectLocation(
        canonical_path=location.canonical_path,
        result_root=location.workspace_root,
        workspace_root=(safe_project_path(workspace) if workspace is not None
                        else code_workspace_for_directory(location.workspace_root)),
    )


def free_project_name(base_dir: str | Path, preferred: str = "") -> str:
    """Return ``preferred`` or the first ``project_N`` with nothing under it yet."""
    root = Path(base_dir)
    numbered = (f"project_{index}" for index in itertools.count(1))
    return next(
        name
        for name in itertools.chain([preferred] if preferred else [], numbered)
        if not (root / name).exists() and not (root / f"{name}.json").exists()
    )


def project_name_refusal(name: str) -> str:
    """Tell the user why a new project cannot get this name; empty when it can."""
    problem = project_name_problem(name)
    if problem is None:
        return ""
    if problem is ProjectNameProblem.EMPTY:
        return translate("SelectorMessages", "Введите имя проекта.")
    if problem is ProjectNameProblem.FORBIDDEN_CHARACTER:
        return translate(
            "SelectorMessages",
            "В имени проекта нельзя использовать знаки {characters} и переносы строк.",
        ).format(characters=" ".join(FORBIDDEN_PROJECT_NAME_CHARACTERS))
    if problem is ProjectNameProblem.BAD_ENDING:
        return translate("SelectorMessages", "Имя проекта не может заканчиваться точкой.")
    if problem is ProjectNameProblem.RESERVED:
        return translate(
            "SelectorMessages", "Имя «{name}» занято системой Windows. Введите другое."
        ).format(name=name)
    return translate("SelectorMessages", "Имя проекта слишком длинное. Сократите его.")


def is_autosave_project(path: str | Path, autosave_file: str | Path) -> bool:
    """Whether this is the recovery copy a window keeps in ``autosave_file``.

    Its place decides, not its name: a user may call a project ``autosave_session``
    too. A project saved over the copy keeps its source file one folder deeper.
    """
    if not path or not autosave_file:
        return False
    opened, own = (
        os.path.normcase(os.path.abspath(value)) for value in (path, autosave_file)
    )
    if opened == own:
        return True
    if os.path.basename(opened) != os.path.basename(own):
        return False  # Ordinary projects are told apart without the disk.
    # A link and a short folder name are other spellings of the same place.
    opened, own = Path(os.path.realpath(opened)), Path(os.path.realpath(own))
    return opened in {own, own.parent / SOURCE_PROJECT_DIR_NAME / own.name}


def project_file_is_occupied(project_file: str | Path) -> bool:
    """Whether saving to this entry would replace a project already stored there.

    A folder holds one source project: another file name inside it still
    belongs to that project, while an ordinary folder is free to use.
    """
    entry = Path(project_file)
    return entry.exists() or (entry.parent / SOURCE_PROJECT_DIR_NAME).exists()


def safe_project_path(value: str | Path) -> Path:
    candidate = Path(value).expanduser().absolute()
    for part in (candidate, *candidate.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"Project path traverses a link: {part}")
    return candidate.resolve()


MAX_PROJECT_JSON_BYTES = 32 * 1024 * 1024


def _finite_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Project JSON numbers must be finite")
    return number


def _reject_json_constant(value: str):
    raise ValueError(f"Non-finite project JSON constant: {value}")


def read_project_object(path: Path) -> dict:
    return read_project_document(path)[0]


def read_project_document(path: Path) -> tuple[dict, str]:
    """Return the parsed object and digest of the exact bytes validated here."""
    safe_project_path(path)
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_PROJECT_JSON_BYTES:
            raise ValueError(f"Project reference is not a bounded regular file: {path}")
        data = stream.read(MAX_PROJECT_JSON_BYTES + 1)
        after = os.fstat(stream.fileno())
    if len(data) > MAX_PROJECT_JSON_BYTES:
        raise ValueError(f"Project reference exceeds the read limit: {path}")
    identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
    if identity(before) != identity(after) or identity(after) != identity(path.stat()) or len(data) != after.st_size:
        raise ValueError(f"Project reference changed while reading: {path}")
    try:
        payload = json.loads(
            data.decode("utf-8"), parse_float=_finite_json_float,
            parse_constant=_reject_json_constant,
        )
    except RecursionError as error:
        raise ValueError("Project JSON is too deeply nested") from error
    if not isinstance(payload, dict):
        raise ValueError(f"Project reference must be an object: {path}")
    return payload, hashlib.sha256(data).hexdigest()


def resolve_project_location(entry: str | Path) -> ProjectLocation:
    entry_path = safe_project_path(entry)
    payload = read_project_object(entry_path)
    if payload.get("json_role") == RESULT_PROJECT_JSON_ROLE:
        if payload.get("schema_version") != "1.0.0":
            raise ValueError("Unsupported result project descriptor")
        canonical = resolve_result_project_source(entry_path, payload)
        source = read_project_object(canonical)
        if source.get("json_role", "canonical_project") != "canonical_project":
            raise ValueError("Result descriptor does not reference a canonical project")
        return ProjectLocation(
            entry_path,
            canonical,
            entry_path.parent,
            _project_name(source, canonical.stem),
        )
    if payload.get("json_role", "canonical_project") != "canonical_project":
        raise ValueError("Entry is not a canonical project or result descriptor")
    marker = entry_path.parent / SOURCE_PROJECT_MARKER
    if marker.exists():
        declaration = read_project_object(marker)
        if (
            declaration.get("role") != "canonical_source_project"
            or declaration.get("project_file") != entry_path.name
        ):
            raise ValueError("Source project marker does not identify this project")
        return ProjectLocation(
            entry_path,
            entry_path,
            entry_path.parent.parent,
            _project_name(payload, entry_path.stem),
        )
    return ProjectLocation(
        entry_path,
        entry_path,
        entry_path.parent,
        _project_name(payload, entry_path.stem),
    )


def _project_name(payload: dict, default: str) -> str:
    info = payload.get("project_info", {})
    return str(info.get("name") or default) if isinstance(info, dict) else default


def environment_root_for_directory(directory: str | Path) -> Path:
    root = safe_project_path(directory)
    marker = root / SOURCE_PROJECT_MARKER
    if not marker.exists():
        return root
    declaration = read_project_object(marker)
    name = declaration.get("project_file")
    if (
        not isinstance(name, str)
        or Path(name).name != name
        or "/" in name
        or "\\" in name
    ):
        raise ValueError("Source marker has an unsafe project file")
    return resolve_project_location(root / name).workspace_root
