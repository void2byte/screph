"""What a pass would do in one declared project; nothing is changed here.

An action is ``Action(path, kind, bytes, area_id, reason)``: ``trash`` moves the image to the
project's trash, ``compress`` re-encodes a run frame as JPEG (its PNG goes to the trash). These two
touch only images: JSON sidecars, receipts, journals and logs stay, so a run stays readable. In an
area that declares ``archive_after_days`` a run older than that goes to the archive as a whole.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import Callable, Iterator

from .archive import returned_at
from .declaration import ProjectStorage, StorageArea
from .policy import StoragePolicy
from .references import References
from .walk import is_image, is_link, walk_files

KEEP_MARKER = "KEEP"
COMPRESSIBLE = frozenset({".png", ".bmp"})
ACTIVE_RUN_S = 2 * 3600
JPEG_RATIO = 0.25  # measured on 16 screen frames 1920x1032: 0.43 MB from 1.76 MB
SCREPH_PROJECT_FOLDER = "SCREPH_SOURCE_PROJECT"


@dataclass(frozen=True)
class Action:
    path: Path
    kind: str
    bytes: int
    area_id: str
    reason: str
    describe: Callable[[], dict | None] | None = None  # see ``archive.pack``


@dataclass
class Plan:
    project: ProjectStorage
    actions: list[Action] = field(default_factory=list)
    protected_files: int = 0
    protected_bytes: int = 0
    managed_files: int = 0
    managed_bytes: int = 0
    kept_bytes: int = 0
    skipped_folders: list[str] = field(default_factory=list)
    reference_sources: int = 0
    unreadable_sources: int = 0
    short_bytes: int = 0  # still missing up to min_free_gb after every allowed action
    live_bytes: int | None = None  # everything outside the archive and the trash, when the planner knows it

    @property
    def complete(self) -> bool:
        return self.unreadable_sources == 0

    def summary(self) -> dict:
        totals: dict[str, list[int]] = {}
        for action in self.actions:
            row = totals.setdefault(f"{action.area_id}:{action.kind}:{action.reason}", [0, 0])
            row[0] += 1
            row[1] += action.bytes
        return dict(project=str(self.project.root), complete=self.complete, managed_files=self.managed_files,
                    managed_bytes=self.managed_bytes, protected_files=self.protected_files,
                    protected_bytes=self.protected_bytes, kept_bytes=self.kept_bytes, short_bytes=self.short_bytes,
                    reference_sources=self.reference_sources, unreadable_sources=self.unreadable_sources,
                    skipped_folders=self.skipped_folders,
                    actions={key: dict(files=count, bytes=size) for key, (count, size) in sorted(totals.items())})


def is_screph_project_file(path: Path) -> bool:
    """A Screph project, its timeline state or its autosaved session."""
    name = path.name.casefold()
    return name.endswith(".json") and (name.endswith(".timeline-state.json") or name == "autosave_session.json"
                                       or SCREPH_PROJECT_FOLDER in path.parts)


def pinned_files(run: Path, index_name: str) -> set[Path]:
    """Files whose last record in a pin index (JSON lines ``{"path", "pinned"}``) says pinned."""
    state: dict[Path, bool] = {}
    for index in run.rglob(index_name):
        try:
            lines = index.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("path"), str) and type(row.get("pinned")) is bool:
                state[(index.parent / row["path"]).resolve()] = row["pinned"]
    return {path for path, pinned in state.items() if pinned}


def folders_named_in(project: ProjectStorage, area: StorageArea) -> set[str]:
    """Child folder names of ``area`` that the project's files matching ``skip_folders_named_in`` mention."""
    if not area.skip_folders_named_in:
        return set()
    # Files name the area as the project's code saw it: ".local" for an archive of a .local.
    parts = (Path(project.citation_prefix) / area.path).parts if project.citation_prefix else Path(area.path).parts
    if not parts:
        return set()
    separator = r"(?:\\\\|\\|/)+"
    joined = r"""['"]\s*\)?\s*/\s*['"]"""  # '.local' / 'name' (pathlib)
    name = r"([A-Za-z0-9_.\-]+)"
    pattern = re.compile(separator.join(re.escape(part) for part in parts) + separator + name + "|"
                         + "['\"]" + joined.join(re.escape(part) for part in parts) + joined + name)
    names = set()
    skip = {project.root / area.path, project.state_path, project.root / "tests", project.root / ".venv",
            project.root / "workspaces"}
    for path, _ in walk_files(project.root, skip=skip):
        if any(path.match(glob) for glob in area.skip_folders_named_in):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for match in pattern.finditer(text):
                names.add((match.group(1) or match.group(2)).casefold())
    return names


def _is_failure(path: Path, words: tuple[str, ...]) -> bool:
    name = path.stem.casefold()
    return any(word in name for word in words)


def _child_directories(folder: Path) -> list[Path]:
    """List only real directories, including on Windows volumes with junctions."""
    children = []
    try:
        if is_link(os.lstat(folder)):
            return children
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode) and not is_link(info):
                    children.append(Path(entry.path))
    except OSError:
        return []
    return sorted(children)


def _group_protected(folder: Path) -> bool:
    """An explicit KEEP or a project at a group level protects its descendants."""
    try:
        return (folder / KEEP_MARKER).exists() or any(
            path.name == SCREPH_PROJECT_FOLDER or is_screph_project_file(path)
            for path in folder.iterdir())
    except OSError:
        return True


def _run_folders(area_root: Path, area: StorageArea) -> Iterator[tuple[Path, bool]]:
    """One run per directory, with optional grouping by owner."""
    groups = {name.casefold() for name in area.run_groups}
    for child in _child_directories(area_root):
        if child.name.casefold() not in groups:
            yield child, False
            continue
        group_protected = _group_protected(child)
        for owner in _child_directories(child):
            protected = group_protected or _group_protected(owner)
            for run in _child_directories(owner):
                yield run, protected


def _still_unneeded(run: Path, area_root: Path, newest: float) -> dict | None:
    """Asked right before a run is packed, for ``archive.pack``: the plan can be minutes old."""
    folder = run
    while folder != area_root:
        if (folder / KEEP_MARKER).exists():
            return None
        folder = folder.parent
    return None if any(info.st_mtime > newest for _, info in walk_files(run)) else {}


def plan(project: ProjectStorage, policy: StoragePolicy, references: References, *,
         now: float | None = None, shortage_bytes: int = 0) -> Plan:
    """``shortage_bytes``: what the disk misses up to ``min_free_gb`` (``engine.disk_shortage``)."""
    now = time.time() if now is None else now
    result = Plan(project=project, reference_sources=references.sources,
                  unreadable_sources=len(references.unreadable))
    if not references.complete:
        # A source we could not read may cite any file: touch nothing.
        return result
    root = project.root

    def cited(path: Path) -> bool:
        return references.cites(path.relative_to(root).as_posix().casefold())

    runs_areas = [area for area in project.areas if area.kind == "runs"]
    remaining = []  # (age_s, [(path, bytes after this pass, bytes now)]) for the budget
    for area in runs_areas:
        area_root = project.area_path(area)
        if not area_root.is_dir():
            continue
        for run, group_protected in _run_folders(area_root, area):
            if os.name == "nt" and run.name[-1] in ". ":
                # Windows drops such an ending from an ordinary path and would open another folder.
                result.skipped_folders.append(run.name)
                continue
            files = list(walk_files(run))
            images = [(path, info) for path, info in files if is_image(path)]
            newest = max((info.st_mtime for _, info in files), default=run.stat().st_mtime)
            result.managed_files += len(images)
            result.managed_bytes += sum(info.st_size for _, info in images)
            archived = (area.archive_after_days is not None
                        and now - newest >= max(area.archive_after_days * 86400, ACTIVE_RUN_S)
                        and now - returned_at(project, run.relative_to(root).as_posix())
                        >= area.archive_after_days * 86400)
            if not images and not archived:
                continue
            if (group_protected or (run / KEEP_MARKER).exists()
                    or any(is_screph_project_file(path) for path, _ in files)):
                result.protected_files += len(images)
                result.protected_bytes += sum(info.st_size for _, info in images)
                continue
            pins = pinned_files(run, project.pin_index) if project.pin_index and any(
                path.name == project.pin_index for path, _ in files) else set()
            free = []
            for path, info in images:
                if (pins and path.resolve() in pins) or cited(path):
                    result.protected_files += 1
                    result.protected_bytes += info.st_size
                else:
                    free.append((path, info))
            archived = (archived and bool(files) and len(free) == len(images)
                        and not any(cited(path) for path, _ in files))
            if archived:
                result.actions.append(Action(run, "archive", sum(info.st_size for _, info in files),
                                             area.area_id, "archived",
                                             partial(_still_unneeded, run, area_root, newest)))
            free.sort(key=lambda item: item[1].st_mtime)
            age_s = now - newest
            kept = []
            if age_s < policy.fresh_hours * 3600:
                kept = [(path, info.st_size, info.st_size) for path, info in free]
            elif age_s < policy.tail_days * 86400:
                keep = free
                if age_s >= policy.full_days * 86400:
                    count = int(policy.tail_frames)
                    failures = [item for item in free if _is_failure(item[0], area.failure_words)]
                    chosen = ({item[0] for item in free[-count:]} | {item[0] for item in failures[-count:]}
                              if count else set())
                    keep = [item for item in free if item[0] in chosen]
                    result.actions += [Action(path, "trash", info.st_size, area.area_id, "tail")
                                       for path, info in free if path not in chosen]
                for path, info in keep:
                    if path.suffix.lower() in COMPRESSIBLE:
                        result.actions.append(Action(path, "compress", info.st_size, area.area_id, "aged"))
                        kept.append((path, int(info.st_size * JPEG_RATIO), info.st_size))
                    else:
                        kept.append((path, info.st_size, info.st_size))
            else:
                result.actions += [Action(path, "trash", info.st_size, area.area_id, "expired")
                                   for path, info in free]
            if not archived:  # its remaining frames leave with it
                remaining.append((age_s, area.area_id, kept))
    # The budget of all runs areas and a disk running low: the oldest runs lose their frames first,
    # active runs never.
    budget = policy.runs_budget_gb * 2**30
    total = sum(after for _, _, kept in remaining for _, after, _ in kept)
    freed = dict(trash=1.0, compress=1 - JPEG_RATIO, archive=0.0)
    short = shortage_bytes - sum(int(action.bytes * freed[action.kind]) for action in result.actions)
    for age_s, area_id, kept in sorted(remaining, key=lambda row: -row[0]):
        over_budget = total > budget
        if not over_budget and short <= 0:
            break
        if age_s < ACTIVE_RUN_S or not kept:
            continue
        dropped = {path for path, *_ in kept}
        result.actions = [action for action in result.actions if action.path not in dropped]
        for path, after, size in kept:
            result.actions.append(Action(path, "trash", size, area_id,
                                         "budget" if over_budget else "low_disk"))
            total -= after
            short -= after
    result.kept_bytes = int(total)
    result.short_bytes = max(0, int(short))
    # Scratch areas: old images of folders nothing else owns.
    limit = now - policy.scratch_days * 86400
    managed_roots = {project.area_path(area) for area in runs_areas} | {project.state_path} | {
        project.area_path(area) for area in project.areas if area.kind == "temp"}
    for area in project.areas:
        if area.kind != "scratch":
            continue
        area_root = project.area_path(area)
        if not area_root.is_dir():
            continue
        skip_names = {name.casefold() for name in area.skip} | folders_named_in(project, area)
        for entry in sorted(area_root.iterdir()):
            name = entry.name.casefold()
            if entry.is_symlink() or name in skip_names or entry in managed_roots:
                continue
            if entry.is_dir():
                if ((entry / ".git").exists() or (entry / KEEP_MARKER).exists()
                        or any(part.casefold() in name for part in area.skip_name_contains)):
                    result.skipped_folders.append(entry.name)
                    continue
                files = list(walk_files(entry, skip_worktrees=True, skip=managed_roots))
                if any(is_screph_project_file(path) for path, _ in files):
                    result.skipped_folders.append(entry.name)
                    continue
            else:
                files = [(entry, entry.stat())]
            for path, info in files:
                if not is_image(path):
                    continue
                result.managed_files += 1
                result.managed_bytes += info.st_size
                if info.st_mtime >= limit:
                    continue
                if cited(path):
                    result.protected_files += 1
                    result.protected_bytes += info.st_size
                    continue
                result.actions.append(Action(path, "trash", info.st_size, area.area_id, "old"))
    return result
