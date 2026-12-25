"""Strict project-local paths and neutral managed-project locations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
from typing import Iterable
import unicodedata

MAX_ARTIFACT_REF_LENGTH = 512
MAX_ARTIFACT_SEGMENT_LENGTH = 128

_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
_WINDOWS_RESERVED_STEMS = frozenset(
    {
        "aux",
        "con",
        "nul",
        "prn",
        *(f"com{index}" for index in range(1, 10)),
        *(f"lpt{index}" for index in range(1, 10)),
    }
)


# A project name is typed by a person in any language. It becomes a folder and a
# file name unchanged, so only what a file system cannot store is refused.
FORBIDDEN_PROJECT_NAME_CHARACTERS = '<>:"/\\|?*'
MAX_PROJECT_NAME_BYTES = 160


class ProjectNameProblem(StrEnum):
    """Why a project cannot be stored under a name."""

    EMPTY = "empty"
    FORBIDDEN_CHARACTER = "forbidden_character"
    BAD_ENDING = "ends_with_dot_or_space"
    RESERVED = "reserved_by_windows"
    TOO_LONG = "too_long"


def project_name_problem(name: str) -> ProjectNameProblem | None:
    """Judge the exact name; a project moves between Windows and Linux, so both rules apply."""

    if not name.strip():
        return ProjectNameProblem.EMPTY
    if any(
        character in FORBIDDEN_PROJECT_NAME_CHARACTERS
        or unicodedata.category(character) in {"Cc", "Cs"}
        for character in name
    ):
        return ProjectNameProblem.FORBIDDEN_CHARACTER
    if name.endswith((".", " ")):
        return ProjectNameProblem.BAD_ENDING
    if name.split(".", 1)[0].rstrip(" ").casefold() in _WINDOWS_RESERVED_STEMS:
        return ProjectNameProblem.RESERVED
    # A file name holds 255 bytes on Linux, and companion files add their endings.
    if len(name.encode("utf-8")) > MAX_PROJECT_NAME_BYTES:
        return ProjectNameProblem.TOO_LONG
    return None


class ArtifactRefError(ValueError):
    """A canonical artifact reference is unsafe or non-portable."""


class ArtifactPathError(ValueError):
    """An artifact reference cannot be resolved safely below its root."""


def _validate_segment(segment: str) -> None:
    if not segment or len(segment) > MAX_ARTIFACT_SEGMENT_LENGTH:
        raise ArtifactRefError(
            "artifact ref segments must contain 1.."
            f"{MAX_ARTIFACT_SEGMENT_LENGTH} characters"
        )
    if segment in {".", ".."}:
        raise ArtifactRefError("artifact ref cannot contain dot segments")
    if _SEGMENT_PATTERN.fullmatch(segment) is None:
        raise ArtifactRefError(
            "artifact ref segments may contain only ASCII letters, digits, '.', '_' and '-'"
        )
    if segment.endswith("."):
        raise ArtifactRefError("artifact ref segments cannot end with a dot")
    if segment.split(".", 1)[0].casefold() in _WINDOWS_RESERVED_STEMS:
        raise ArtifactRefError(
            f"artifact ref segment is reserved on Windows: {segment!r}"
        )


def validate_artifact_ref(value: object) -> str:
    """Return an exact portable POSIX ref; never sanitize or coerce input."""

    if type(value) is not str:
        raise ArtifactRefError("artifact ref must be an exact string")
    if not value or len(value) > MAX_ARTIFACT_REF_LENGTH:
        raise ArtifactRefError(
            f"artifact ref must contain 1..{MAX_ARTIFACT_REF_LENGTH} characters"
        )
    if value.startswith(("/", "\\")) or "\\" in value:
        raise ArtifactRefError("artifact ref must use relative POSIX syntax")
    if ":" in value.split("/", 1)[0]:
        raise ArtifactRefError("artifact ref cannot contain a drive or URI scheme")

    ref = PurePosixPath(value)
    parts = tuple(value.split("/"))
    if ref.as_posix() != value or any(not part for part in parts):
        raise ArtifactRefError("artifact ref must use canonical POSIX syntax")
    if parts[0].casefold().startswith(".screph-"):
        raise ArtifactRefError("artifact ref cannot use the reserved Screph root namespace")
    for segment in parts:
        _validate_segment(segment)
    return value


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """A validated project-local artifact reference."""

    value: str

    def __post_init__(self) -> None:
        validate_artifact_ref(self.value)

    @property
    def parts(self) -> tuple[str, ...]:
        return tuple(self.value.split("/"))

    def __str__(self) -> str:
        return self.value


# The folder beside a project file that holds its images and other materials.
PROJECT_ARTIFACT_DIR_SUFFIX = "_artifacts"
_MAX_READABLE_STEM_LENGTH = 48


def project_artifact_dir_name(project_file: str | os.PathLike[str]) -> str:
    """Name the materials folder a save writes beside this project file.

    References inside a project are portable, so this folder is Latin even when
    the project is named in another language. A stem that is already portable
    keeps the plain name. Any other stem keeps its Latin letters and digits and
    gains a digest of the whole stem: two project files that Windows keeps apart
    in one directory never share materials. The digest ignores letter case, as
    Windows does, so on Linux two names that differ only by it give one folder.
    """

    stem = Path(project_file).stem
    try:
        return validate_artifact_ref(stem + PROJECT_ARTIFACT_DIR_SUFFIX)
    except ArtifactRefError:
        # Only pairs of one capital and one small letter: «ß» and «ss» stay apart.
        folded = "".join(
            char.lower() if char.lower().upper() == char else char for char in stem
        )
    readable = re.sub(r"[^a-z0-9]+", "_", folded)[:_MAX_READABLE_STEM_LENGTH].strip("_")
    digest = hashlib.sha256(folded.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return validate_artifact_ref(
        f"{readable or 'project'}_{digest}{PROJECT_ARTIFACT_DIR_SUFFIX}"
    )


def project_artifact_dir(project_file: str | os.PathLike[str]) -> Path:
    """Find the folder that holds the materials of a project now.

    Before folders became Latin a save wrote ``<file stem>_artifacts`` in any
    language. Such a project keeps that folder until it is saved again.
    """

    path = Path(project_file)
    current = path.parent / project_artifact_dir_name(path)
    earlier = path.parent / (path.stem + PROJECT_ARTIFACT_DIR_SUFFIX)
    if earlier != current and earlier.is_dir() and not current.exists():
        return earlier
    return current


def validate_project_artifact_root(value: object) -> str:
    """Return the materials folder named by a project document.

    It is a portable ref or, in a project saved before folders became Latin, one
    folder name in any language. Only the folder itself is admitted that way,
    never a path below it or outside the project.
    """

    try:
        return validate_artifact_ref(value)
    except ArtifactRefError:
        if (
            type(value) is str
            and value.endswith(PROJECT_ARTIFACT_DIR_SUFFIX)
            and not value.casefold().startswith(".screph-")
            and project_name_problem(value) in {None, ProjectNameProblem.TOO_LONG}
        ):
            return value
        raise


def require_portable_artifact_root(value: object) -> str:
    """Return the materials folder for a copy that stores portable refs only.

    A project saved before folders became Latin cannot enter such a copy until
    one more save gives it a portable folder.
    """

    root = validate_project_artifact_root(value)
    try:
        return validate_artifact_ref(root)
    except ArtifactRefError as exc:
        raise ArtifactRefError(
            f"save the project once: portable references cannot name its folder {root!r}"
        ) from exc


def require_casefold_unique_refs(values: Iterable[object]) -> tuple[str, ...]:
    """Reject refs that collide on the supported case-insensitive runtime."""

    refs = tuple(validate_artifact_ref(value) for value in values)
    folded: dict[tuple[str, ...], tuple[str, ...]] = {}
    for ref in refs:
        parts = tuple(ref.split("/"))
        for length in range(1, len(parts) + 1):
            prefix = parts[:length]
            key = tuple(part.casefold() for part in prefix)
            previous = folded.setdefault(key, prefix)
            if previous != prefix:
                raise ArtifactRefError(
                    "artifact ref components collide case-insensitively: "
                    f"{'/'.join(previous)!r} and {'/'.join(prefix)!r}"
                )
    return refs


def _is_link_like(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction is not None and is_junction())


def _reject_casefold_collision(parent: Path, requested_name: str) -> None:
    if not parent.is_dir():
        return
    matches = tuple(
        child.name
        for child in parent.iterdir()
        if child.name.casefold() == requested_name.casefold()
    )
    if matches and matches != (requested_name,):
        raise ArtifactPathError(
            f"path component collides case-insensitively: {requested_name!r} vs {matches!r}"
        )


def resolve_artifact_ref(
    root: str | os.PathLike[str],
    artifact_ref: str | ArtifactRef,
    *,
    require_exists: bool = False,
) -> Path:
    """Resolve a ref below an existing real root without traversing links."""

    parsed = artifact_ref if isinstance(artifact_ref, ArtifactRef) else ArtifactRef(artifact_ref)
    return _resolve_parts(root, parsed.parts, require_exists=require_exists)


def resolve_project_artifact_root(
    project_dir: str | os.PathLike[str],
    stored_root: object,
    *,
    require_exists: bool = False,
) -> Path:
    """Resolve the materials folder named by a project document."""

    parts = tuple(validate_project_artifact_root(stored_root).split("/"))
    return _resolve_parts(project_dir, parts, require_exists=require_exists)


def _resolve_parts(
    root: str | os.PathLike[str], parts: tuple[str, ...], *, require_exists: bool,
) -> Path:
    root_path = Path(root)
    if not root_path.is_absolute():
        raise ArtifactPathError("artifact root must be absolute")
    if not root_path.is_dir() or _is_link_like(root_path):
        raise ArtifactPathError("artifact root must be an existing real directory")
    resolved_root = root_path.resolve(strict=True)
    if _is_link_like(resolved_root):
        raise ArtifactPathError("artifact root cannot be a symlink or junction")

    current = resolved_root
    for part in parts:
        _reject_casefold_collision(current, part)
        current = current / part
        if current.is_symlink() or (current.exists() and _is_link_like(current)):
            raise ArtifactPathError(
                f"artifact path traverses a symlink or junction: {current}"
            )

    try:
        resolved = current.resolve(strict=require_exists)
        resolved.relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise ArtifactPathError("artifact ref resolves outside its root or is unavailable") from exc
    return resolved


@dataclass(frozen=True, slots=True)
class ProjectPathService:
    """Neutral locations for canonical visual and Learning projects."""

    runtime_data_root: Path

    def __post_init__(self) -> None:
        root = Path(self.runtime_data_root).expanduser()
        if not root.is_absolute():
            raise ValueError("runtime_data_root must be absolute")
        object.__setattr__(self, "runtime_data_root", root.resolve(strict=False))

    @property
    def managed_projects_root(self) -> Path:
        return self.runtime_data_root / "projects"

    @property
    def autosave_root(self) -> Path:
        return self.managed_projects_root / "autosave"


__all__ = [
    "FORBIDDEN_PROJECT_NAME_CHARACTERS",
    "MAX_ARTIFACT_REF_LENGTH",
    "MAX_ARTIFACT_SEGMENT_LENGTH",
    "MAX_PROJECT_NAME_BYTES",
    "PROJECT_ARTIFACT_DIR_SUFFIX",
    "ArtifactPathError",
    "ArtifactRef",
    "ArtifactRefError",
    "ProjectNameProblem",
    "ProjectPathService",
    "project_artifact_dir",
    "project_artifact_dir_name",
    "project_name_problem",
    "require_casefold_unique_refs",
    "require_portable_artifact_root",
    "resolve_artifact_ref",
    "resolve_project_artifact_root",
    "validate_artifact_ref",
    "validate_project_artifact_root",
]
