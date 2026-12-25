"""Storage policy and the machine's storage settings file.

One policy per machine, edited on the Screph settings page "Project storage" or by the CLI;
machines without the Screph GUI use the defaults or the same file. The reasons for the values:
- frames younger than ``fresh_hours`` stay untouched PNG: markup is cut from them and receipts hold
  their hashes;
- ``jpeg_quality`` 95 with 4:4:4 sampling: 24 % of a level-1 PNG of a 1920x1032 screen frame, encoded
  in 0.13 s instead of 0.29 s; a template cut from it matches the PNG at >= 0.995. Lossless options
  gave 86 % (PNG 9, 4.3 s) and 62 % (WebP, 4.0 s); 4:2:0 JPEG ruins coloured text;
- nothing is deleted at once: it waits ``trash_days`` in the project's own trash, at least
  ``trash_min_days`` even when the disk has less than ``min_free_gb`` free.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from .paths import data_dir, settings_file_path

SETTINGS_SCHEMA = "screph.storage-settings.v1"


@dataclass(frozen=True)
class StoragePolicy:
    fresh_hours: float = 24.0
    full_days: float = 7.0
    tail_frames: int = 8
    tail_days: float = 30.0
    scratch_days: float = 14.0
    runs_budget_gb: float = 15.0
    trash_days: float = 10.0
    trash_min_days: float = 2.0
    min_free_gb: float = 10.0
    jpeg_quality: int = 95
    interval_hours: float = 6.0
    max_minutes: float = 20.0

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if type(value) not in (int, float) or value < 0:
                raise ValueError(f"Storage policy {item.name} must be a non-negative number.")
        if not 50 <= self.jpeg_quality <= 100:
            raise ValueError("Storage policy jpeg_quality must be within 50..100.")
        if self.trash_min_days > self.trash_days:
            raise ValueError("Storage policy trash_min_days cannot exceed trash_days.")
        if self.fresh_hours / 24 > self.full_days or self.full_days > self.tail_days:
            raise ValueError("Storage policy tiers must grow: fresh_hours <= full_days <= tail_days.")

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> "StoragePolicy":
        values = dict(values or {})
        known = {item.name: item for item in fields(cls)}
        unknown = sorted(set(values) - set(known))
        if unknown:
            raise ValueError(f"Unknown storage policy settings: {', '.join(unknown)}.")
        typed = {}
        for name, value in values.items():
            if type(value) not in (int, float):
                raise ValueError(f"Storage policy {name} must be a number.")
            typed[name] = int(value) if known[name].type in (int, "int") else float(value)
        return cls(**typed)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StorageSettings:
    """``auto_cleanup``: passes run by themselves (app timer, script launcher, hooks).
    ``disabled_projects``: absolute project paths that are inventoried but never cleaned.
    ``projects``: project folders outside the default projects folder.
    ``data_dirs``: other Screph data folders whose projects and timelines cite files (a source
    checkout's ``ScrephData``); the default data folder is always read.
    ``temp_root``: absolute folder for temporary output (``temporary.py``); empty: the usual places."""

    def __post_init__(self) -> None:
        if not isinstance(self.temp_root, str) or (self.temp_root and not Path(self.temp_root).is_absolute()):
            raise ValueError("temp_root must be an absolute path.")


    policy: StoragePolicy = StoragePolicy()
    auto_cleanup: bool = True
    disabled_projects: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    data_dirs: tuple[str, ...] = ()
    revision: int = 0
    temp_root: str = ""

    def reference_data_dirs(self) -> tuple[Path, ...]:
        """The default data folder and every listed one, each once."""
        found, seen = [], set()
        for value in (str(data_dir()), *self.data_dirs):
            key = _project_key(value)
            if key not in seen:
                seen.add(key)
                found.append(Path(value))
        return tuple(found)

    def with_data_dir(self, folder: str | Path) -> "StorageSettings":
        if any(_project_key(item) == _project_key(folder) for item in (str(data_dir()), *self.data_dirs)):
            return self
        return replace(self, data_dirs=(*self.data_dirs, str(Path(folder).absolute())))

    def with_extra_project(self, folder: str | Path, present: bool = True) -> "StorageSettings":
        kept = tuple(item for item in self.projects if _project_key(item) != _project_key(folder))
        return replace(self, projects=(*kept, str(Path(folder).absolute())) if present else kept)

    def project_enabled(self, project: str | Path) -> bool:
        key = _project_key(project)
        return all(_project_key(item) != key for item in self.disabled_projects)

    def with_project(self, project: str | Path, enabled: bool) -> "StorageSettings":
        key = _project_key(project)
        kept = tuple(item for item in self.disabled_projects if _project_key(item) != key)
        return replace(self, disabled_projects=kept if enabled else (*kept, str(Path(project).absolute())))

    def to_dict(self) -> dict[str, Any]:
        return dict(schema=SETTINGS_SCHEMA, revision=self.revision, policy=self.policy.to_dict(),
                    auto_cleanup=self.auto_cleanup, disabled_projects=list(self.disabled_projects),
                    projects=list(self.projects), data_dirs=list(self.data_dirs), temp_root=self.temp_root)


def load_settings(path: Path | None = None) -> StorageSettings:
    """Defaults when the file is missing; a broken file raises (nothing is cleaned then)."""
    path = settings_file_path() if path is None else Path(path)
    if not path.exists():
        return StorageSettings()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != SETTINGS_SCHEMA:
        raise ValueError(f"{path} is not a {SETTINGS_SCHEMA} file.")
    if type(payload.get("auto_cleanup", True)) is not bool:
        raise ValueError("auto_cleanup must be true or false.")
    lists = {}
    for name in ("disabled_projects", "projects", "data_dirs"):
        value = payload.get(name, [])
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f"{name} must be a list of paths.")
        lists[name] = tuple(value)
    return StorageSettings(policy=StoragePolicy.from_mapping(payload.get("policy")),
                           auto_cleanup=payload.get("auto_cleanup", True), revision=int(payload.get("revision", 0)),
                           temp_root=payload.get("temp_root", ""),
                           **lists)


def save_settings(settings: StorageSettings, path: Path | None = None) -> StorageSettings:
    """Atomic write with the next revision; returns the saved settings."""
    path = settings_file_path() if path is None else Path(path)
    saved = replace(settings, revision=settings.revision + 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".settings-", suffix=".json", dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(saved.to_dict(), stream, ensure_ascii=False, indent=1)
    os.replace(temporary, path)
    return saved


def _project_key(project: str | Path) -> str:
    return os.path.normcase(str(Path(project).absolute()))
