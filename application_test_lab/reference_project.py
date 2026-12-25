"""The permanent copy of a large markup project used by live tests.

The tracked pin ``reference_project.json`` next to this module names the markup
repository, the commit and the SHA-256 of the canonical project file. The copy
itself is a Git clone of that repository at the pinned commit in ``.tmp/testlab``
of the main Screph checkout: every worktree finds the same copy through the
shared ``.git`` directory, and it stays outside ScrephData, so project storage
does not touch it. When ``.tmp`` is cleaned, the pin recreates the copy
(``scripts/dev/testlab_reference_project.py status --restore``).

Live scenarios never open the copy directly: ``open_project_copy`` verifies its
digest and works on a disposable copy in the run workspace.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

PIN_FORMAT = "screph.testlab-reference-project.v1"
PIN_PATH = Path(__file__).with_name("reference_project.json")
ROOT_ENV = "SCREPH_TESTLAB_ROOT"
REPOSITORY = Path(__file__).resolve().parents[1]


def main_checkout(repository: Path = REPOSITORY) -> Path:
    """The main working tree of this repository, also when running from a worktree."""
    marker = repository / ".git"
    if marker.is_file():
        # A worktree: ".git" holds "gitdir: <main>/.git/worktrees/<name>".
        text = marker.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = Path(text.removeprefix("gitdir:").strip())
            if not gitdir.is_absolute():
                gitdir = (repository / gitdir).resolve()
            if gitdir.parent.name == "worktrees":
                return gitdir.parent.parent.parent
    return repository


def testlab_root() -> Path:
    """``.tmp/testlab`` of the main checkout unless ``SCREPH_TESTLAB_ROOT`` names another folder."""
    override = os.environ.get(ROOT_ENV, "").strip()
    if override:
        return Path(override)
    return main_checkout() / ".tmp" / "testlab"


@dataclass(frozen=True)
class ReferenceProject:
    name: str
    source_repository: Path
    commit: str
    project: str
    project_sha256: str
    # Timeline frames the commit references but does not contain, relative to the
    # repository root, with their SHA-256; taken from the source working tree.
    extra_files: tuple = ()

    @property
    def repository(self) -> Path:
        return testlab_root() / self.name

    @property
    def project_path(self) -> Path:
        return self.repository / self.project

    def to_dict(self) -> dict:
        return {"format": PIN_FORMAT, "name": self.name,
                "source_repository": _portable(self.source_repository), "commit": self.commit,
                "project": self.project, "project_sha256": self.project_sha256,
                "extra_files": {path: digest for path, digest in self.extra_files}}


def _portable(path: Path) -> str:
    """Write the machine's data folder as ``%LOCALAPPDATA%`` so the pin stays readable elsewhere."""
    text = str(path)
    local = os.environ.get("LOCALAPPDATA", "")
    if local and text.lower().startswith(local.lower()):
        return "%LOCALAPPDATA%" + text[len(local):]
    return text


def load_reference_project(path: Path = PIN_PATH) -> ReferenceProject | None:
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("format") != PIN_FORMAT:
        raise ValueError(f"Unknown Test Lab reference pin: {path}")
    return ReferenceProject(
        name=str(payload["name"]),
        source_repository=Path(os.path.expandvars(str(payload["source_repository"]))),
        commit=str(payload["commit"]), project=str(payload["project"]),
        project_sha256=str(payload["project_sha256"]),
        extra_files=tuple(sorted((payload.get("extra_files") or {}).items())))


def write_reference_project(reference: ReferenceProject, path: Path = PIN_PATH) -> Path:
    path.write_text(json.dumps(reference.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def file_sha256(path: Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()


def _git(repository: Path, *arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(repository), *arguments], capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(arguments)}: {(result.stderr or result.stdout).strip()[:400]}")
    return result.stdout.strip()


def inspect_copy(reference: ReferenceProject) -> dict:
    """Facts about the copy; ``ok`` only for the pinned commit, a clean tree and the pinned digest."""
    report = {"repository": str(reference.repository), "project_path": str(reference.project_path),
              "commit": reference.commit, "project_sha256": reference.project_sha256}
    if not (reference.repository / ".git").exists():
        return {**report, "ok": False, "issue": "missing"}
    head = _git(reference.repository, "rev-parse", "HEAD")
    dirty = _git(reference.repository, "status", "--porcelain", "--untracked-files=no")
    digest = file_sha256(reference.project_path) if reference.project_path.is_file() else ""
    extra = [path for path, expected in reference.extra_files
             if not (reference.repository / path).is_file()
             or file_sha256(reference.repository / path) != expected]
    issue = ("wrong_commit" if head != reference.commit else "modified" if dirty
             else "digest_mismatch" if digest != reference.project_sha256
             else "extra_files" if extra else "")
    return {**report, "head": head, "digest": digest, "extra_files": len(reference.extra_files),
            "extra_missing": extra[:10], "ok": not issue, "issue": issue}


def missing_referenced_files(repository: Path, project: str, source: Path) -> list[str]:
    """Files the project JSON documents name that the commit lacks but the source tree holds.

    A markup repository may keep part of its images in a separate asset store
    (``asset-store-images.json``) and leave some CV runs out of Git. Every
    JSON document under the project folder is scanned for relative paths (from
    the project folder, the document or the project's artifact root) and for CV
    reference images (``screph-cv-reference:<sha>``); newly found JSON files
    are scanned too.
    """
    from project_core.paths import project_artifact_dir_name
    from screen_selector.cv.reference_assets import PREFIX, artifact_ref

    base = (repository / project).parent
    try:
        root = json.loads((repository / project).read_text(encoding="utf-8")).get("artifact_root")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        root = None
    artifacts = base / str(root or project_artifact_dir_name(project))
    found, queue, seen = set(), [p for p in base.rglob("*.json") if ".git" not in p.parts], set()

    def candidates(document: Path, value: str):
        text = value.replace("\\", "/")
        if text.startswith(PREFIX):
            try:
                return (artifacts / artifact_ref(text),)
            except ValueError:
                return ()
        if "/" not in text or Path(text).is_absolute() or ":" in text or "." not in text.rsplit("/", 1)[-1]:
            return ()
        return (base / text, document.parent / text, artifacts / text)

    def walk(node, document):
        if isinstance(node, dict):
            for value in node.values():
                yield from walk(value, document)
        elif isinstance(node, list):
            for value in node:
                yield from walk(value, document)
        elif isinstance(node, str) and len(node) < 400:
            yield from candidates(document, node)

    while queue:
        document = queue.pop()
        if document in seen:
            continue
        seen.add(document)
        try:
            payload = json.loads(document.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        for candidate in walk(payload, document):
            try:
                relative = candidate.resolve().relative_to(repository.resolve())
            except ValueError:
                continue
            if candidate.exists() or (source / relative).is_file() is False:
                continue
            key = relative.as_posix()
            if key not in found:
                found.add(key)
                if key.endswith(".json"):
                    queue.append(source / relative)
    return sorted(found)


def missing_timeline_sources(repository: Path, project: str) -> list[str]:
    """Relative timeline sources the checked-out project references but the tree lacks."""
    state_path = (repository / project).with_suffix(".timeline-state.json")
    if not state_path.is_file():
        return []
    state = json.loads(state_path.read_text(encoding="utf-8"))
    base = state_path.parent
    rows = []
    for source in state.get("sources") or ():
        raw = str(source.get("path") or "")
        if raw and not Path(raw).is_absolute() and not (base / raw).exists():
            rows.append((base / raw).relative_to(repository).as_posix())
    return sorted(set(rows))


def _copy_extra_files(reference: ReferenceProject) -> None:
    import shutil

    for path, expected in reference.extra_files:
        target = reference.repository / path
        if target.is_file() and file_sha256(target) == expected:
            continue
        origin = reference.source_repository / path
        if not origin.is_file() or file_sha256(origin) != expected:
            raise RuntimeError(f"Source working tree lacks the pinned frame: {path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target)


def restore_copy(reference: ReferenceProject) -> dict:
    """Clone the source repository at the pinned commit, or move a clean clone back to it."""
    if not (reference.repository / ".git").exists():
        if reference.repository.exists() and any(reference.repository.iterdir()):
            raise RuntimeError(f"Not a clone, refusing to overwrite: {reference.repository}")
        reference.repository.parent.mkdir(parents=True, exist_ok=True)
        _git(reference.repository.parent, "clone", "--no-checkout",
             str(reference.source_repository), reference.repository.name)
    elif _git(reference.repository, "status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError(f"The copy has local changes, refusing to reset it: {reference.repository}")
    try:
        _git(reference.repository, "cat-file", "-e", reference.commit + "^{commit}")
    except RuntimeError:
        _git(reference.repository, "fetch", "--quiet", "origin")
    _git(reference.repository, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach",
         reference.commit)
    _copy_extra_files(reference)
    return inspect_copy(reference)


def resolve_project_parameters(parameters: dict) -> tuple[str, str, ReferenceProject | None]:
    """Explicit ``project_path``/``project_sha256`` win; both empty mean the reference copy."""
    path = str(parameters.get("project_path") or "").strip()
    digest = str(parameters.get("project_sha256") or "").strip()
    if path or digest:
        return path, digest, None
    reference = load_reference_project()
    if reference is None:
        return "", "", None
    return str(reference.project_path), reference.project_sha256, reference
