"""Configured project locations shared by the project browser and local MCP.

A code workspace is a folder to browse, never a fabricated Canvas document.
The immutable location snapshot can be used outside the GUI thread.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
from pathlib import Path

from .models import PROJECT_KIND_WORKSPACE, PROJECT_STATUS_READY, ProjectEntry
from .scanner import ProjectScanner, PROJECT_SCAN_IGNORED_DIR_NAMES


@dataclass(frozen=True)
class ProjectLibrary:
    projects_root: str
    workspace_root: str = ""
    autosave_file: str = ""  # The recovery copy; every other file is a project.

    def scanner(self, root: str | Path, *, metadata_store=None) -> ProjectScanner:
        return ProjectScanner(
            root, metadata_store=metadata_store, autosave_file=self.autosave_file)

    def workspace_entries(self) -> tuple[ProjectEntry, ...]:
        if not self.workspace_root:
            return ()
        root = Path(self.workspace_root)
        if not root.exists():
            return ()
        return tuple(
            ProjectEntry(path=str(path), name=path.name, kind=PROJECT_KIND_WORKSPACE,
                         status=PROJECT_STATUS_READY, project_dir=str(path),
                         relative_path=str(path), source="workspace")
            for path in sorted(root.iterdir(), key=lambda p: p.name.casefold())
            if (path.is_dir() and not path.name.startswith(".")
                and path.name.casefold() not in PROJECT_SCAN_IGNORED_DIR_NAMES
                and not path.is_symlink() and not path.is_junction())
        )

    def include_workspaces(self, result):
        if Path(result.root_dir).resolve() == Path(self.projects_root).resolve():
            existing = {Path(entry.path).resolve() for entry in result.entries}
            workspaces = tuple(entry for entry in self.workspace_entries()
                               if Path(entry.path).resolve() not in existing)
            return replace(result, entries=(*workspaces, *result.entries))
        return result

    def list_projects(self, *, root: str = "", limit: int = 200) -> dict:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("agent.control.project_limit_invalid")
        target = self._path(root or self.projects_root)
        result = self.include_workspaces(self.scanner(target).scan(
            max_files=limit, max_candidates=2000))
        return {"root": str(target), "projects_root": self.projects_root,
                "workspace_root": self.workspace_root,
                "entries": [entry_summary(entry) for entry in result.entries],
                "errors": list(result.errors), "has_more": result.has_more,
                "total_candidates": result.total_candidates,
                "continuation": "Choose a narrower root or use the project browser." if result.has_more else ""}

    def inspect_project(self, *, path: str) -> dict:
        target = self._path(path)
        if target.is_dir():
            return {"path": str(target), "kind": PROJECT_KIND_WORKSPACE,
                    "can_open": False, "can_browse": True}
        entry = self.scanner(target.parent).entry_from_path(target)
        result = entry_summary(entry)
        if entry.can_open:
            with target.open("rb") as stream:
                result["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        return result

    @staticmethod
    def _path(value: str) -> Path:
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise ValueError("agent.control.project_absolute_path_required")
        return path.resolve()


def entry_summary(entry: ProjectEntry) -> dict:
    return {**asdict(entry), "can_open": entry.can_open,
            "can_browse": entry.kind == PROJECT_KIND_WORKSPACE,
            "open_path": entry.open_path}
