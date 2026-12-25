"""Git integration of a Selector project folder.

``setup_repository`` makes the project folder a Git repository tuned for
Screph material: byte-exact files, no delta search on images, Screph JSON never
line-merged by Git, a readable diff of the canonical document. Generated Save
outputs next to ``SCREPH_SOURCE_PROJECT`` are ignored; they are rebuilt by Save.

``resolve_merge`` is run by the agent after ``git merge`` stopped on Screph
documents. It merges canonical documents and timeline states by identity from
the merge base, HEAD and MERGE_HEAD, validates the result through the normal
project loader and leaves staging and the commit to the agent.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

from project_core.paths import project_artifact_dir

from .branch_merge import BranchMergeError, merge_project_branches
from .render import FUNCNAME_PATTERN

# Running git from the GUI application must not flash a console window on Windows.
_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
SOURCE_MARKER = "SOURCE_PROJECT.json"
# Written into the Git directory by a successful resolve: which unmerged paths of
# which MERGE_HEAD Screph merged. Commit refuses other unmerged paths, because
# `git add -A` would silently record the current branch's version of them.
RESOLUTION_MARKER = "SCREPH_MERGE_RESOLVED"
TIMELINE_SUFFIX = ".timeline-state.json"
# Save writes a new artifact root next to the active one and swaps them
# (ProjectArtifactStoragePreparer); both names exist only while a Save runs.
STAGING_SUFFIX = "_artifacts.__staging"
PREVIOUS_SUFFIX = "_artifacts.__previous"
# Conflicting files that hold the state of the last Save, not authored content:
# the current canvas frame and the generated CV delivery index. Ours stays.
TAKE_OURS_PARTS = ("/context/base/",)
TAKE_OURS_NAMES = ("cv_delivery.json",)


class ProjectRepositoryError(RuntimeError):
    pass


def git(repo, *args, check=True, binary=False):
    completed = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                               text=not binary, encoding=None if binary else "utf-8",
                               stdin=subprocess.DEVNULL, creationflags=_CREATION_FLAGS)
    if check and completed.returncode != 0:
        error = completed.stderr if not binary else completed.stderr.decode("utf-8", "replace")
        raise ProjectRepositoryError(f"git {' '.join(args)}: {error.strip()}")
    return completed


# --- setup ----------------------------------------------------------------------
def project_layout(path: Path):
    """(repository root, canonical path relative to it) for a project folder or canonical file."""
    path = Path(path).resolve()
    if path.is_dir():
        nested = path / "SCREPH_SOURCE_PROJECT" / SOURCE_MARKER
        marker = nested if nested.exists() else path / SOURCE_MARKER
        if not marker.exists():
            raise ProjectRepositoryError(f"No Screph source project in {path}")
        canonical = marker.parent / json.loads(marker.read_text(encoding="utf-8"))["project_file"]
    else:
        canonical = path
    if not canonical.is_file():
        raise ProjectRepositoryError(f"Canonical project file not found: {canonical}")
    marker = canonical.parent / SOURCE_MARKER
    root = canonical.parent.parent if marker.exists() else canonical.parent
    return root, PurePosixPath(canonical.relative_to(root).as_posix())


def canonical_attributes(canonical: PurePosixPath) -> str:
    """The rule of the project document, whose name may hold spaces and pattern characters."""
    pattern = re.sub(r"^!|[\\*?\[]", r"\\\g<0>", canonical.as_posix())
    if re.search(r'^#|[\s"\\]', pattern):
        pattern = '"' + re.sub(r'["\\]', r"\\\g<0>", pattern) + '"'
    return f"{pattern} -merge diff=screph-project"


def attributes_text(canonical: PurePosixPath):
    source = canonical.parent.as_posix()
    prefix = "" if source == "." else source + "/"
    return "\n".join([
        "# Written by Screph (scripts/screph_project_git.py init).",
        "# Files are byte-exact. Git never line-merges Screph documents: when both branches",
        "# changed one, the merge stops and `screph_project_git.py resolve` merges it by identity.",
        "* -text",
        "*.png binary -delta",
        "*.jpg binary -delta",
        "*.jpeg binary -delta",
        "*.webp binary -delta",
        f"{prefix}*.json -merge",
        canonical_attributes(canonical),
        "",
    ])


def ignore_text(canonical: PurePosixPath):
    lines = ["# Written by Screph (scripts/screph_project_git.py init)."]
    source = canonical.parent.as_posix()
    if source != ".":
        lines += ["# Save rebuilds the generated files next to the source project.",
                  "/*", "!/.gitattributes", "!/.gitignore", f"!/{source}/"]
    # Machine-local state of a running Screph next to the source: locks, agent sessions,
    # and the artifact directories of a Save in progress (rotation of the artifact root).
    lines += [".screph-locks/", ".screph_ai_assistant/", "*.lock", "*.bot-snapshot-*.json",
              f"*{STAGING_SUFFIX}/", f"*{PREVIOUS_SUFFIX}/", ""]
    return "\n".join(lines)


def setup_repository(path: Path, *, textconv_command: str | None) -> dict:
    """``textconv_command=None`` (no Screph sources to run the renderer) keeps raw diffs."""
    root, canonical = project_layout(path)
    inside = git(root, "rev-parse", "--show-toplevel", check=False)
    if inside.returncode != 0 or Path(inside.stdout.strip()).resolve() != root:
        git(root, "-c", "core.longpaths=true", "init", "-q", "-b", "main")
    (root / ".gitattributes").write_bytes(attributes_text(canonical).encode("utf-8"))
    (root / ".gitignore").write_bytes(ignore_text(canonical).encode("utf-8"))
    settings = {
        "core.autocrlf": "false",
        "core.longpaths": "true",
        "core.untrackedCache": "true",
        "feature.manyFiles": "true",
    }
    if textconv_command:
        settings.update({
            "diff.screph-project.textconv": textconv_command,
            "diff.screph-project.cachetextconv": "true",
            "diff.screph-project.xfuncname": FUNCNAME_PATTERN,
        })
    for key, value in settings.items():
        git(root, "config", "--local", key, value)
    return {"repository": str(root), "canonical": str(canonical), "config": settings,
            "readable_diff": bool(textconv_command)}


# --- merge state ------------------------------------------------------------------
def merge_head(repo):
    """Full SHA of MERGE_HEAD, or "" when no merge is in progress."""
    shown = git(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False)
    return shown.stdout.strip() if shown.returncode == 0 else ""


def unmerged_paths(repo):
    listed = git(repo, "-c", "core.quotepath=false", "ls-files", "-u", "-z").stdout
    return sorted({row.split("\t", 1)[1] for row in listed.split("\0") if "\t" in row})


def _resolution_marker(repo) -> Path:
    return Path(git(repo, "rev-parse", "--absolute-git-dir").stdout.strip()) / RESOLUTION_MARKER


def record_resolution(repo, head, paths):
    _resolution_marker(repo).write_text(
        json.dumps({"merge_head": head, "paths": sorted(set(paths))}, ensure_ascii=False), encoding="utf-8")


def clear_resolution(repo):
    _resolution_marker(repo).unlink(missing_ok=True)


def unresolved_merge_paths(repo):
    """Unmerged paths of the current merge that no Screph resolve has written."""
    head = merge_head(repo)
    if not head:
        return []
    remaining = unmerged_paths(repo)
    try:
        marker = json.loads(_resolution_marker(repo).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return remaining
    covered = set(marker.get("paths") or ()) if marker.get("merge_head") == head else set()
    return [path for path in remaining if path not in covered]


# --- commit ---------------------------------------------------------------------
def _save_in_progress(source_dir: Path):
    return any(p.name.endswith((STAGING_SUFFIX, PREVIOUS_SUFFIX)) for p in source_dir.iterdir())


def _fingerprint(repo: Path, canonical: PurePosixPath):
    rows = []
    for path in (repo / canonical, repo / timeline_path(canonical.as_posix()),
                 project_artifact_dir(repo / canonical)):
        try:
            stat = path.stat()
            rows.append((path.name, stat.st_mtime_ns, stat.st_size, stat.st_ino))
        except FileNotFoundError:
            rows.append((path.name, None, None, None))
    return tuple(rows)


def _unstage(repo):
    if git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode == 0:
        git(repo, "reset", "-q")
    else:
        git(repo, "rm", "-r", "-q", "--cached", "--ignore-unmatch", ".")


def _missing_from_index(repo: Path, canonical: PurePosixPath):
    """Material files the staged document names that exist on disk but are not staged."""
    indexed = set(git(repo, "ls-files", "-z").stdout.split("\0"))
    source = canonical.parent
    names = []
    for rel, field_names in ((canonical.as_posix(), ("source_images",)),
                             (timeline_path(canonical.as_posix()), ("sources",))):
        document = _show(repo, "", rel) if rel in indexed else None
        for section in field_names:
            for row in (document or {}).get(section, []):
                path = str(row.get("path") or "")
                if path and not Path(path).is_absolute():
                    names.append((source / path).as_posix())
    return [name for name in dict.fromkeys(names) if name not in indexed and (repo / name).exists()]


def commit_project(repo: Path, message: str, *, timeout=180.0, settle=2.0, sleep=None, clock=None) -> dict:
    """``git add -A`` + ``git commit`` between two Saves of a running Screph.

    Waits while a Save rotates the artifact root, stages, and re-stages when the
    canonical, the timeline or the artifact root changed meanwhile. Refuses a
    stage whose document names material files that did not get staged.
    """
    import time
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    repo = Path(git(Path(repo), "rev-parse", "--show-toplevel").stdout.strip())
    _, canonical = project_layout(repo)
    pending = unresolved_merge_paths(repo)
    if pending:
        # `git add -A` would record the current branch's bytes of an unmerged
        # Screph document (Git leaves "ours" for -merge files) as the merge result.
        raise ProjectRepositoryError(
            f"The merge is not resolved: {len(pending)} unmerged paths, first: {pending[0]}. "
            "Run resolve for Screph documents and stage other resolutions yourself")
    source_dir = (repo / canonical).parent
    deadline = clock() + timeout
    attempts = 0
    while True:
        if clock() > deadline:
            raise ProjectRepositoryError("Screph kept saving the project; commit again after its Save")
        if _save_in_progress(source_dir):
            sleep(1.0)
            continue
        before = _fingerprint(repo, canonical)
        sleep(settle)
        if _fingerprint(repo, canonical) != before:
            continue
        attempts += 1
        git(repo, "add", "-A")
        if _fingerprint(repo, canonical) == before and not _save_in_progress(source_dir):
            break
        _unstage(repo)
    missing = _missing_from_index(repo, canonical)
    if missing:
        _unstage(repo)
        raise ProjectRepositoryError(f"{len(missing)} material files are not staged, first: {missing[0]}")
    merging = bool(merge_head(repo))
    if not merging and git(repo, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return {"committed": False, "reason": "nothing to commit", "attempts": attempts}
    git(repo, "commit", "-q", "-m", message)
    clear_resolution(repo)
    head = git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    return {"committed": True, "commit": head, "attempts": attempts, "merge_commit": merging}


# --- resolve --------------------------------------------------------------------
def _show(repo, revision, path):
    # Without "--" Git takes a missing path with pattern characters for a pathspec and prints the commit.
    shown = git(repo, "show", f"{revision}:{path}", "--", check=False, binary=True)
    if shown.returncode != 0:
        return None
    return json.loads(shown.stdout.decode("utf-8-sig"))


def _canonical_paths(repo):
    listed = git(repo, "ls-files", "--", f"*{SOURCE_MARKER}", SOURCE_MARKER).stdout.split("\n")
    paths = []
    for marker in filter(None, listed):
        payload = json.loads((repo / marker).read_text(encoding="utf-8"))
        paths.append((PurePosixPath(marker).parent / payload["project_file"]).as_posix())
    return paths


def timeline_path(canonical: str) -> str:
    path = PurePosixPath(canonical)
    return path.with_name(path.stem + TIMELINE_SUFFIX).as_posix()


def serialize_canonical(payload: dict) -> bytes:
    """Byte format of the Selector canonical writer: compact UTF-8 JSON."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def resolve_merge(repo: Path, *, resolutions=None, dry_run=False, validate=True) -> dict:
    repo = Path(git(Path(repo), "rev-parse", "--show-toplevel").stdout.strip())
    head = merge_head(repo)
    if not head:
        raise ProjectRepositoryError("No merge in progress: run `git merge <branch>` first")
    bases = git(repo, "merge-base", "--all", "HEAD", "MERGE_HEAD").stdout.split()
    if len(bases) != 1:
        raise ProjectRepositoryError("Several merge bases: merge the branches step by step")
    base = bases[0]
    unmerged = unmerged_paths(repo)
    report = {"repository": str(repo), "projects": [], "take_ours": [], "unresolved": []}
    resolutions = dict(resolutions or {})
    writes = []
    handled = set()
    for canonical in _canonical_paths(repo):
        timeline = timeline_path(canonical)
        if canonical not in unmerged and timeline not in unmerged:
            continue
        handled |= {canonical, timeline}
        docs = [_show(repo, rev, canonical) for rev in (base, "HEAD", "MERGE_HEAD")]
        if any(doc is None for doc in docs):
            raise ProjectRepositoryError(f"{canonical} is missing in the merge base or a branch")
        timelines = tuple(_show(repo, rev, timeline) for rev in (base, "HEAD", "MERGE_HEAD"))
        try:
            outcome = merge_project_branches(*docs, timelines=timelines, resolutions=resolutions)
        except BranchMergeError as exc:
            raise ProjectRepositoryError(f"{canonical}: {exc}") from exc
        resolutions = {}  # one canonical project per repository in practice; leftovers were reported
        report["projects"].append({"canonical": canonical, **outcome.report})
        if outcome.ok:
            writes.append((canonical, timeline, outcome))
    for path in unmerged:
        if path in handled:
            continue
        name = PurePosixPath(path).name
        if any(part in "/" + path for part in TAKE_OURS_PARTS) or name in TAKE_OURS_NAMES:
            report["take_ours"].append(path)
        else:
            report["unresolved"].append(path)
    blocked = any(project["conflicts"] for project in report["projects"]) or report["unresolved"]
    report["written"] = False
    if blocked or dry_run:
        return report
    for canonical, timeline, outcome in writes:
        _write_project(repo, canonical, timeline, outcome, validate=validate)
    for path in report["take_ours"]:
        git(repo, "checkout", "--ours", "--", path)
    record_resolution(repo, head, [path for path in unmerged if path in handled] + report["take_ours"])
    report["written"] = True
    return report


def _write_project(repo, canonical, timeline, outcome, *, validate):
    canonical_path = repo / canonical
    previous = {path: (repo / path).read_bytes() if (repo / path).exists() else None
                for path in (canonical, timeline)}
    try:
        canonical_path.write_bytes(serialize_canonical(outcome.payload))
        if outcome.timeline is not None:
            # The merged state is in stored form (paths relative to the project), as in the
            # branch files; the Capture writer expects live absolute paths, so write the
            # stored form with the same publication helper and validate it on read.
            from screen_selector.capture.domain.project_timeline_state import project_timeline_state_path
            from utils.file_publication import write_json_atomic
            write_json_atomic(project_timeline_state_path(canonical_path), outcome.timeline, overwrite=True)
        if validate:
            validate_project(canonical_path, outcome.payload)
    except Exception:
        for path, data in previous.items():  # leave the branch version, as before resolve
            if data is not None:
                (repo / path).write_bytes(data)
        raise


def validate_project(canonical_path: Path, payload: dict):
    """Open the written project through the Selector loader, as Screph does."""
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state
    from screen_selector.selector.persistence.project_load_preparation import (
        ProjectLoadPreparationError, prepare_project_load,
    )
    try:
        prepared = prepare_project_load(str(canonical_path), attempt_id="project-branch-merge")
    except ProjectLoadPreparationError as exc:
        errors = (getattr(exc, "report", None) or {}).get("errors") or []
        detail = "; ".join(f"{e.get('error') or e.get('message')}: {e.get('error_detail', '')}" for e in errors)
        raise ProjectRepositoryError(f"Merged project does not load in Screph: {detail or exc}") from exc
    if not prepared.read_result.ok:
        raise ProjectRepositoryError(f"Merged project does not load: {prepared.read_result.error} "
                                     f"{prepared.read_result.error_detail}")
    elements = len(prepared.domain.graph_manager.elements)
    if elements != len(payload.get("gui_elements", [])):
        raise ProjectRepositoryError(f"Reopened {elements} elements, merged {len(payload['gui_elements'])}")
    validate_timeline(canonical_path)


def validate_timeline(canonical_path: Path):
    """The stored timeline reads back through Capture and every source file exists."""
    from screen_selector.capture.domain.project_timeline_state import (
        missing_project_timeline_source_paths, project_timeline_state_path, read_project_timeline_state,
    )
    if not project_timeline_state_path(canonical_path).exists():
        return
    missing = missing_project_timeline_source_paths(read_project_timeline_state(canonical_path))
    if missing:
        raise ProjectRepositoryError(f"Merged timeline sources are missing, first: {missing[0]}")
