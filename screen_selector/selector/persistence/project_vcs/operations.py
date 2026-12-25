"""Branch operations on one Selector project repository for application control.

The same owner functions as ``scripts/screph_project_git.py`` (init, commit,
resolve), plus a read-only status, a merge preview that writes nothing, the
merge step itself and its abort. No Qt here: application control decides
document admission on the GUI thread and runs these on a worker thread.

``fetch`` and ``push`` are deliberately absent: they talk to other machines and
stay with ``git`` in the author's shell.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import re
import shutil

from .branch_merge import BranchMergeError, merge_project_branches
from .repository import (
    ProjectRepositoryError, TAKE_OURS_NAMES, TAKE_OURS_PARTS, _canonical_paths, _save_in_progress,
    _show, canonical_attributes, clear_resolution, commit_project, git, merge_head, project_layout,
    resolve_merge, setup_repository, timeline_path, unmerged_paths, unresolved_merge_paths,
)

# Branch names, remote branches, tags and commit IDs; never an option or a range.
REF_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/@+-]{0,254}")
LIST_LIMIT = 200
MAX_RESOLUTIONS = 256


class ProjectVcsError(RuntimeError):
    """``code`` is a stable application-control error code; ``started`` tells
    whether a repository mutation may have begun (outcome then unknown)."""

    def __init__(self, code: str, message: str = "", *, started: bool = False):
        super().__init__(message or code)
        self.code = code
        self.message = message
        self.started = started


def git_available() -> bool:
    return shutil.which("git") is not None


def source_textconv_command() -> str | None:
    """Readable-diff driver of a source checkout; an installed build has no renderer script."""
    import sys
    script = Path(__file__).resolve().parents[4] / "scripts" / "screph_project_git.py"
    if getattr(sys, "frozen", False) or not script.is_file():
        return None
    return f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}" textconv'


def locate(path) -> tuple[Path, PurePosixPath]:
    """Project root (= repository root) and canonical path of a folder or canonical file."""
    if not git_available():
        raise ProjectVcsError("agent.control.vcs_git_unavailable", "git is not installed or not on PATH")
    candidate = Path(str(path))
    if not candidate.is_absolute():
        raise ProjectVcsError("agent.control.vcs_path_not_absolute", "Pass an absolute project folder")
    try:
        return project_layout(candidate)
    except (ProjectRepositoryError, OSError, ValueError, KeyError, TypeError) as exc:
        raise ProjectVcsError("agent.control.vcs_project_unknown", str(exc)[:500]) from exc


def _toplevel(root: Path):
    shown = git(root, "rev-parse", "--show-toplevel", check=False)
    return Path(shown.stdout.strip()).resolve() if shown.returncode == 0 else None


def repository(path) -> tuple[Path, PurePosixPath]:
    root, canonical = locate(path)
    if _toplevel(root) != root:
        raise ProjectVcsError("agent.control.vcs_not_repository",
                              "The project folder is not its own Git repository: run init first")
    return root, canonical


def contains(root: Path, document_path: str) -> bool:
    if not document_path:
        return False
    try:
        Path(document_path).resolve().relative_to(root)
    except (ValueError, OSError):
        return False
    return True


def _ref(value) -> str:
    ref = str(value or "")
    if REF_PATTERN.fullmatch(ref) is None or ".." in ref:
        raise ProjectVcsError("agent.control.vcs_ref_invalid", "Name one branch, tag or commit")
    return ref


def _commit_of(root, ref):
    shown = git(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False)
    if shown.returncode != 0:
        raise ProjectVcsError("agent.control.vcs_ref_unknown", f"{ref} is not a commit here; fetch it first")
    return shown.stdout.strip()


def _head(root):
    shown = git(root, "rev-parse", "-q", "--verify", "HEAD", check=False)
    return shown.stdout.strip() if shown.returncode == 0 else ""


def _identity_configured(root) -> bool:
    return git(root, "var", "GIT_COMMITTER_IDENT", check=False).returncode == 0


def _require_identity(root):
    if not _identity_configured(root):
        raise ProjectVcsError("agent.control.vcs_identity_missing",
                              "Set user.name and user.email in this clone (git config)")


def _worktree(root):
    """Changed and untracked paths, ignored files excluded."""
    listed = git(root, "-c", "core.quotepath=false", "status", "--porcelain=v1", "-z",
                 "--untracked-files=normal").stdout
    rows = [row for row in listed.split("\0") if row]
    changed, untracked, skip = [], [], False
    for row in rows:
        if skip:  # the second path of a rename/copy record
            skip = False
            continue
        code, path = row[:2], row[3:]
        if code[0] in "RC":
            skip = True
        (untracked if code == "??" else changed).append(path)
    return changed, untracked


def _bounded(value, path="", truncated=None):
    if isinstance(value, dict):
        return {key: _bounded(item, f"{path}.{key}" if path else str(key), truncated)
                for key, item in value.items()}
    if isinstance(value, list):
        if len(value) > LIST_LIMIT and truncated is not None:
            truncated.append({"path": path, "total": len(value)})
        return [_bounded(item, path, truncated) for item in value[:LIST_LIMIT]]
    return value


def bounded_report(report: dict) -> dict:
    truncated = []
    result = _bounded(report, "", truncated)
    if truncated:
        result["truncated_lists"] = truncated
    return result


def _resolutions(value):
    resolutions = dict(value or {})
    if len(resolutions) > MAX_RESOLUTIONS or any(
            not isinstance(key, str) or not key or len(key) > 200 or choice not in ("ours", "theirs")
            for key, choice in resolutions.items()):
        raise ProjectVcsError("agent.control.vcs_resolutions_invalid",
                              'Map subjects such as "element 1173" to "ours" or "theirs"')
    return resolutions


# --- read-only ---------------------------------------------------------------------
def project_status(path, *, document_path: str = "", document_dirty: bool = False) -> dict:
    root, canonical = locate(path)
    open_here = contains(root, document_path)
    result = {"project_root": str(root), "canonical": canonical.as_posix(), "git_available": True,
              "document": {"open_here": open_here, "dirty": bool(document_dirty and open_here)}}
    top = _toplevel(root)
    result["is_repository"] = top == root
    if top != root:
        result["enclosing_repository"] = str(top) if top else None
        result["next"] = "init makes the project folder a repository tuned for Screph."
        return result
    attributes = root / ".gitattributes"
    attributes_text = attributes.read_text(encoding="utf-8") if attributes.is_file() else ""
    autocrlf = git(root, "config", "--local", "--get", "core.autocrlf", check=False).stdout.strip()
    textconv = git(root, "config", "--local", "--get", "diff.screph-project.textconv", check=False).stdout.strip()
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD", check=False).stdout.strip()
    upstream = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False)
    tracking = None
    if upstream.returncode == 0 and _head(root):
        counts = git(root, "rev-list", "--left-right", "--count", "HEAD...@{u}", check=False).stdout.split()
        tracking = {"upstream": upstream.stdout.strip(),
                    "ahead": int(counts[0]) if len(counts) == 2 else None,
                    "behind": int(counts[1]) if len(counts) == 2 else None,
                    "note": "Counted from local refs; git fetch updates them."}
    refs = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes").stdout.split()
    changed, untracked = _worktree(root)
    head = merge_head(root)
    merge = None
    if head:
        remaining = unresolved_merge_paths(root)
        merge = {"merge_head": head, "unmerged": unmerged_paths(root)[:LIST_LIMIT],
                 "unresolved": remaining[:LIST_LIMIT], "ready_to_commit": not remaining}
    result.update({
        "configured_for_screph": (canonical_attributes(canonical) in attributes_text.splitlines()
                                  and autocrlf == "false"),
        "readable_diff": bool(textconv),
        "branch": branch or None, "head": _head(root)[:12] or None, "tracking": tracking,
        "refs": refs[:LIST_LIMIT], "refs_total": len(refs),
        "identity_configured": _identity_configured(root),
        "merge": merge,
        "worktree": {"clean": not changed and not untracked, "changed": len(changed),
                     "untracked": len(untracked), "paths": (changed + untracked)[:LIST_LIMIT]},
        "save_in_progress": _save_in_progress((root / canonical).parent),
    })
    return result


def _expected_unresolved(path: str, screph_paths: set[str]) -> bool:
    if path in screph_paths:
        return False
    name = PurePosixPath(path).name
    return not (any(part in "/" + path for part in TAKE_OURS_PARTS) or name in TAKE_OURS_NAMES)


def preview_merge(path, ref) -> dict:
    """What merging ``ref`` into HEAD would do; reads Git objects, writes nothing."""
    root, _canonical = repository(path)
    ref = _ref(ref)
    theirs = _commit_of(root, ref)
    ours = _head(root)
    if not ours:
        raise ProjectVcsError("agent.control.vcs_no_commit", "Commit the project first")
    bases = git(root, "merge-base", "--all", "HEAD", theirs, check=False).stdout.split()
    if not bases:
        raise ProjectVcsError("agent.control.vcs_unrelated_histories", f"{ref} shares no history with HEAD")
    counts = git(root, "rev-list", "--left-right", "--count", f"HEAD...{theirs}").stdout.split()
    result = {"ref": ref, "commit": theirs, "head": ours, "merge_bases": bases,
              "ahead": int(counts[0]), "behind": int(counts[1]), "projects": []}
    if git(root, "merge-base", "--is-ancestor", theirs, "HEAD", check=False).returncode == 0:
        return {**result, "state": "up_to_date"}
    if len(bases) != 1:
        return {**result, "state": "several_merge_bases",
                "next": "Merge the branches step by step; resolve needs one merge base."}
    base = bases[0]
    if base == ours:
        result["state"] = "fast_forward"
    else:
        result["state"] = "merge"
    ours_changed = set(filter(None, git(root, "-c", "core.quotepath=false", "diff", "--name-only", "-z",
                                        base, "HEAD").stdout.split("\0")))
    theirs_changed = set(filter(None, git(root, "-c", "core.quotepath=false", "diff", "--name-only", "-z",
                                          base, theirs).stdout.split("\0")))
    screph_paths = set()
    for canonical in _canonical_paths(root):
        timeline = timeline_path(canonical)
        screph_paths |= {canonical, timeline}
        if canonical not in theirs_changed and timeline not in theirs_changed:
            continue
        docs = [_show(root, revision, canonical) for revision in (base, "HEAD", theirs)]
        if any(doc is None for doc in docs):
            result["projects"].append({"canonical": canonical, "missing_in": [
                name for name, doc in zip(("merge_base", "HEAD", ref), docs) if doc is None]})
            continue
        timelines = tuple(_show(root, revision, timeline) for revision in (base, "HEAD", theirs))
        try:
            outcome = merge_project_branches(*docs, timelines=timelines)
        except BranchMergeError as exc:
            result["projects"].append({"canonical": canonical, "refused": str(exc)[:500]})
            continue
        result["projects"].append({"canonical": canonical, "changed_on_both": canonical in ours_changed,
                                   **bounded_report(outcome.report)})
    both = sorted(ours_changed & theirs_changed)
    other = [p for p in both if _expected_unresolved(p, screph_paths)]
    result["changed_on_both"] = both[:LIST_LIMIT]
    result["expected_unresolved"] = other[:LIST_LIMIT]
    result["would_conflict"] = bool(other) or any(row.get("conflicts") or row.get("refused") or row.get("missing_in")
                                                  for row in result["projects"])
    return result


# --- mutations ---------------------------------------------------------------------
def initialize(path, *, textconv_command: str | None) -> dict:
    root, _canonical = locate(path)
    try:
        setup = setup_repository(root, textconv_command=textconv_command)
    except ProjectRepositoryError as exc:
        raise ProjectVcsError("agent.control.vcs_init_failed", str(exc)[:1000], started=True) from exc
    return {"state": "initialized", **setup, "committed": True,
            "next": "Set user.name/user.email, then commit with operation=commit."}


def commit(path, message: str) -> dict:
    root, _canonical = repository(path)
    _require_identity(root)
    if not isinstance(message, str) or not message.strip():
        raise ProjectVcsError("agent.control.vcs_message_required", "A commit message is required")
    pending = unresolved_merge_paths(root)
    if pending:
        raise ProjectVcsError("agent.control.vcs_merge_unresolved",
                              f"{len(pending)} unmerged paths, first: {pending[0]}; run resolve or stage them")
    try:
        result = commit_project(root, message)
    except ProjectRepositoryError as exc:
        raise ProjectVcsError("agent.control.vcs_commit_failed", str(exc)[:1000], started=True) from exc
    return {"state": "committed" if result["committed"] else "nothing_to_commit", **result}


def merge(path, ref, *, resolutions=None, validate=True) -> dict:
    """``git merge`` and, when it stops on Screph documents, the identity resolve."""
    root, _canonical = repository(path)
    ref = _ref(ref)
    resolutions = _resolutions(resolutions)
    if merge_head(root):
        raise ProjectVcsError("agent.control.vcs_merge_in_progress",
                              "A merge is in progress: resolve, commit or abort_merge it")
    _require_identity(root)
    _commit_of(root, ref)
    changed, untracked = _worktree(root)
    if changed or untracked:
        first = (changed + untracked)[0]
        raise ProjectVcsError("agent.control.vcs_worktree_dirty",
                              f"{len(changed) + len(untracked)} uncommitted paths, first: {first}; commit first")
    if _save_in_progress((root / _canonical).parent):
        raise ProjectVcsError("agent.control.vcs_save_in_progress", "A Save is rotating the artifact root")
    before = _head(root)
    completed = git(root, "merge", "--no-edit", ref, check=False)
    if completed.returncode == 0:
        after = _head(root)
        return {"state": "up_to_date" if after == before else "merged", "previous_head": before, "head": after,
                "committed": after != before, "message": completed.stdout.strip()[-1000:]}
    if not merge_head(root):
        raise ProjectVcsError("agent.control.vcs_merge_failed",
                              (completed.stderr or completed.stdout).strip()[-1000:], started=True)
    try:
        report = resolve_merge(root, resolutions=resolutions, validate=validate)
    except ProjectRepositoryError as exc:
        raise ProjectVcsError("agent.control.vcs_resolve_failed",
                              f"{str(exc)[:1000]} The merge stays in progress: resolve with choices or "
                              "abort_merge.", started=True) from exc
    return _resolve_result(report, previous_head=before, merge_head=merge_head(root))


def resolve(path, *, resolutions=None, dry_run=False, validate=True) -> dict:
    root, _canonical = repository(path)
    resolutions = _resolutions(resolutions)
    if not merge_head(root):
        raise ProjectVcsError("agent.control.vcs_no_merge", "No merge in progress")
    try:
        report = resolve_merge(root, resolutions=resolutions, dry_run=dry_run, validate=validate)
    except ProjectRepositoryError as exc:
        raise ProjectVcsError("agent.control.vcs_resolve_failed", str(exc)[:1000], started=not dry_run) from exc
    return _resolve_result(report, merge_head=merge_head(root), dry_run=dry_run)


def _resolve_result(report, *, merge_head="", previous_head="", dry_run=False):
    conflicts = any(project["conflicts"] for project in report["projects"])
    if report["written"]:
        state, next_step = "resolved", ("Open the project in Screph (screph_app_inspect_project, then "
                                        "screph_app_open_document), check it, Save, then operation=commit.")
    elif dry_run and not conflicts and not report["unresolved"]:
        state, next_step = "preview", "Run resolve without dry_run to write the merge."
    elif conflicts:
        state, next_step = "conflicts", ('Nothing written. Choose a side per subject with resolutions '
                                         '{"element 1173": "theirs"} and resolve again, or abort_merge.')
    else:
        state, next_step = "unresolved_files", ("Nothing written. Resolve the listed files with git and "
                                                "git add, then resolve again, or abort_merge.")
    return {"state": state, "merge_head": merge_head, "previous_head": previous_head or None,
            "committed": bool(report["written"]), "report": bounded_report(report), "next": next_step}


def abort_merge(path) -> dict:
    root, _canonical = repository(path)
    if not merge_head(root):
        raise ProjectVcsError("agent.control.vcs_no_merge", "No merge in progress")
    completed = git(root, "merge", "--abort", check=False)
    if completed.returncode != 0:
        raise ProjectVcsError("agent.control.vcs_abort_failed",
                              (completed.stderr or completed.stdout).strip()[-1000:], started=True)
    clear_resolution(root)
    return {"state": "aborted", "head": _head(root), "committed": True}
