from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReader,
)
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    load_sequence_experiment_project_artifact,
)
from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_JSON_ROLE_FOR_AI_AGENT,
    PROJECT_JSON_ROLE_TREE_MODULE,
)

from .history_store import ProjectHistoryStore
from screen_selector.selector.persistence.project_location import (
    is_autosave_project,
    resolve_project_location,
)
from screen_selector.selector.persistence.result_project_adapter import (
    RESULT_PROJECT_JSON_ROLE,
)
from .metadata_store import ProjectMetadataStore
from .models import (
    PROJECT_KIND_AGENT_EXPORT,
    PROJECT_KIND_AUTOSAVE,
    PROJECT_KIND_CANONICAL,
    PROJECT_KIND_INVALID,
    PROJECT_KIND_MISSING,
    PROJECT_KIND_TREE_MODULE,
    PROJECT_KIND_UNKNOWN,
    PROJECT_STATUS_ERROR,
    PROJECT_STATUS_READY,
    PROJECT_STATUS_WARNING,
    ProjectDiagnostic,
    ProjectEntry,
    ProjectMapNode,
    ProjectScanResult,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

PROJECT_SCAN_IGNORED_DIR_NAMES = {
    ".venv",
    ".local",
    ".pytest_cache",
    ".screph",
    ".screph_ai_assistant",
    ".git",
    ".hg",
    ".idea",
    ".svn",
    ".vscode",
    "__pycache__",
    "codex_artifacts",
    "inputemulationlibrary",
    "node_modules",
}
PROJECT_SCAN_IGNORED_FILE_NAMES = {
    "source_project.json",
    ".screph-result.json",
    ".screph_codegen_state.json",
    "bridge_state.json",
    "config_snapshot.json",
    "input_emulation_settings.json",
    "metrics.json",
    "result_manifest.json",
    "settings.json",
}


class ProjectScanner:
    def __init__(
        self,
        default_project_dir: str | Path,
        *,
        metadata_store: ProjectMetadataStore | None = None,
        autosave_file: str | Path = "",
    ) -> None:
        self.autosave_file = autosave_file
        self.default_project_dir = Path(default_project_dir).expanduser()
        self.metadata_store = metadata_store
        self._candidate_paths: tuple[Path, ...] | None = None
        self._next_offset = 0
        self._seen_canonical: set[Path] = set()

    def scan(
        self, *, max_files: int = 2000, max_candidates: int = 2000
    ) -> ProjectScanResult:
        """Start a bounded scan; use ``scan_next`` to continue the same snapshot."""
        root = self.default_project_dir
        self._candidate_paths = None
        self._next_offset = 0
        self._seen_canonical.clear()
        if not root.exists():
            message = translate(
                "SelectorMessages",
                "Папка проектов не найдена: {root}",
            ).format(root=root)
            logger.error("Projects directory not found: %s", root)
            return ProjectScanResult(str(root), (), (message,))
        if not root.is_dir():
            message = translate(
                "SelectorMessages",
                "Путь проектов не является папкой: {root}",
            ).format(root=root)
            logger.error("Projects path is not a directory: %s", root)
            return ProjectScanResult(str(root), (), (message,))
        self._candidate_paths = tuple(
            sorted(
                (
                    path
                    for path in _project_json_paths(root)
                    if _should_scan_project_json_path(path.relative_to(root))
                ),
                key=lambda path: (len(path.parts), str(path).casefold()),
            )
        )
        return self.scan_next(max_files=max_files, max_candidates=max_candidates)

    def scan_next(
        self, *, max_files: int = 2000, max_candidates: int = 2000
    ) -> ProjectScanResult:
        """Read one bounded page of the paths captured by ``scan``."""
        if self._candidate_paths is None:
            raise RuntimeError("Project scan has not started.")
        if max_files < 1 or max_candidates < 1:
            raise ValueError("Project scan page limits must be positive.")
        entries: list[ProjectEntry] = []
        json_paths = self._candidate_paths
        end = min(len(json_paths), self._next_offset + max_candidates)
        seen_canonical = set(self._seen_canonical)
        # Result descriptors are shallower than their sources. Deduplicate only
        # the same resolved source path, never unrelated copies sharing a UUID.
        for index in range(self._next_offset, end):
            path = json_paths[index]
            entry = self.entry_from_path(path, source="scan")
            if entry.kind in {PROJECT_KIND_CANONICAL, PROJECT_KIND_AUTOSAVE}:
                try:
                    canonical = resolve_project_location(path).canonical_path
                except (OSError, ValueError):
                    canonical = path.resolve()
                if canonical in seen_canonical:
                    continue
                seen_canonical.add(canonical)
            if _should_skip_scan_entry(entry):
                logger.debug(
                    "ProjectScanner: skipped non-project JSON without markers: %s",
                    path,
                )
                continue
            entries.append(entry)
            if len(entries) >= max_files:
                self._next_offset = index + 1
                break
        else:
            self._next_offset = end
        self._seen_canonical = seen_canonical
        return ProjectScanResult(
            root_dir=str(self.default_project_dir),
            entries=tuple(sorted(entries, key=_entry_sort_key)),
            next_offset=(
                self._next_offset if self._next_offset < len(json_paths) else None
            ),
            total_candidates=len(json_paths),
        )

    def history_entries(
        self, history_store: ProjectHistoryStore
    ) -> tuple[ProjectEntry, ...]:
        entries: list[ProjectEntry] = []
        for raw in history_store.entries():
            path = str(raw.get("path") or "")
            entry = self.entry_from_path(path, source="history")
            if raw.get("name") and entry.kind == PROJECT_KIND_MISSING:
                entry = ProjectEntry(
                    **{
                        **entry.__dict__,
                        "name": str(raw.get("name") or entry.name),
                    }
                )
            entries.append(entry)
        return tuple(entries)

    def entry_from_path(
        self, path: str | Path, *, source: str = "scan"
    ) -> ProjectEntry:
        project_path = Path(path).expanduser()
        if not project_path.exists():
            return self._missing_entry(project_path, source=source)
        try:
            payload = json.loads(project_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            logger.error("Project JSON decode failed: %s: %s", project_path, exc)
            return self._entry_from_error(
                project_path,
                kind=PROJECT_KIND_INVALID,
                issue=f"json_decode_error: {exc}",
                json_role="",
                diagnostics=(
                    ProjectDiagnostic(
                        severity="error",
                        code="json_decode_error",
                        message=translate("SelectorMessages", "JSON не декодируется."),
                        path=str(project_path),
                        details=str(exc),
                    ),
                ),
                source=source,
            )
        except Exception as exc:
            logger.exception("Project JSON read failed: %s", project_path)
            return self._entry_from_error(
                project_path,
                kind=PROJECT_KIND_INVALID,
                issue=f"json_read_error: {exc}",
                json_role="",
                diagnostics=(
                    ProjectDiagnostic(
                        severity="error",
                        code="json_read_error",
                        message=translate("SelectorMessages", "JSON не удалось прочитать."),
                        path=str(project_path),
                        details=str(exc),
                    ),
                ),
                source=source,
            )
        if not isinstance(payload, dict):
            if source == "scan":
                return self._non_project_entry(
                    project_path, {}, kind=PROJECT_KIND_UNKNOWN,
                    issue="json_without_project_markers", status=PROJECT_STATUS_WARNING,
                    source=source)
            logger.error("Project JSON root is not an object: %s", project_path)
            return self._entry_from_error(
                project_path,
                kind=PROJECT_KIND_INVALID,
                issue="invalid_project_payload",
                json_role="",
                diagnostics=(
                    ProjectDiagnostic(
                        severity="error",
                        code="invalid_project_payload",
                        message=translate("SelectorMessages", "Корень JSON не является object."),
                        path=str(project_path),
                    ),
                ),
                source=source,
            )

        json_role = str(payload.get("json_role") or "").strip()
        if json_role in {PROJECT_JSON_ROLE_CANONICAL, RESULT_PROJECT_JSON_ROLE}:
            return self._canonical_entry(project_path, payload, source=source)
        if json_role == PROJECT_JSON_ROLE_FOR_AI_AGENT:
            return self._agent_export_entry(project_path, payload, source=source)
        if json_role == PROJECT_JSON_ROLE_TREE_MODULE:
            return self._tree_module_entry(project_path, payload, source=source)
        if not json_role and _looks_like_canonical_project_payload(payload):
            return self._canonical_entry(project_path, payload, source=source)
        return self._non_project_entry(
            project_path,
            payload,
            kind=PROJECT_KIND_UNKNOWN,
            issue=(
                f"non_canonical_json_role: {json_role}"
                if json_role
                else "json_without_project_markers"
            ),
            status=PROJECT_STATUS_WARNING,
            source=source,
        )

    def build_project_map(
        self,
        selected: ProjectEntry,
        entries: tuple[ProjectEntry, ...] | list[ProjectEntry],
    ) -> ProjectMapNode:
        root_dir = Path(selected.project_dir or Path(selected.path).parent).resolve()
        canonical_entries = []
        for entry in entries:
            if entry.kind not in {PROJECT_KIND_CANONICAL, PROJECT_KIND_AUTOSAVE}:
                continue
            if not entry.path:
                continue
            canonical_entries.append(entry)
        descendants = [
            entry
            for entry in canonical_entries
            if _is_descendant_or_same(Path(entry.project_dir), root_dir)
        ]
        children_by_parent: dict[str, list[ProjectEntry]] = {}
        root_key = _path_key(root_dir)
        for entry in descendants:
            entry_dir = Path(entry.project_dir).resolve()
            if _path_key(entry_dir) == root_key:
                continue
            parent = _nearest_parent_dir(entry_dir, descendants, root_dir)
            children_by_parent.setdefault(_path_key(parent), []).append(entry)

        def build_entry_node(entry: ProjectEntry) -> ProjectMapNode:
            entry_dir = Path(entry.project_dir).resolve()
            children: list[ProjectMapNode] = []
            for child in sorted(
                children_by_parent.get(_path_key(entry_dir), []),
                key=lambda item: item.name.casefold(),
            ):
                children.append(build_entry_node(child))
            children.extend(_tree_module_nodes(entry))
            return ProjectMapNode(
                title=entry.name or Path(entry.path).stem,
                kind=entry.kind,
                status=entry.status,
                path=entry.path,
                detail=_entry_counts(entry),
                tags=entry.tags,
                notes=entry.notes,
                diagnostics=entry.diagnostics,
                children=tuple(children),
            )

        if selected.kind in {PROJECT_KIND_CANONICAL, PROJECT_KIND_AUTOSAVE}:
            return build_entry_node(selected)
        linked = selected.linked_project_path
        if linked:
            for entry in canonical_entries:
                if _path_key(Path(entry.path)) == _path_key(Path(linked)):
                    return build_entry_node(entry)
        return ProjectMapNode(
            title=selected.name or Path(selected.path).name,
            kind=selected.kind,
            status=selected.status,
            path=selected.path,
            detail=selected.issue,
            tags=selected.tags,
            notes=selected.notes,
            diagnostics=selected.diagnostics,
        )

    def _canonical_entry(
        self,
        path: Path,
        payload: dict[str, Any],
        *,
        source: str,
    ) -> ProjectEntry:
        read_result = ProjectPackageReader().read(str(path))
        if not read_result.ok:
            return self._non_project_entry(
                path,
                payload,
                kind=PROJECT_KIND_CANONICAL,
                issue=read_result.error or "project_package_read_failed",
                status=PROJECT_STATUS_ERROR,
                diagnostics=(
                    ProjectDiagnostic(
                        severity="error",
                        code=read_result.error or "project_package_read_failed",
                        message=translate(
                            "SelectorMessages",
                            "Canonical project не прошел чтение/валидацию.",
                        ),
                        path=str(path),
                    ),
                ),
                source=source,
            )
        data = read_result.payload
        elements_count = _count_list(data.get("gui_elements"))
        edges_count = _count_list(data.get("edges"))
        features_count = _count_list(data.get("image_features"))
        feature_matches_count = _count_list(data.get("feature_matches"))
        domain_count = (
            elements_count + edges_count + features_count + feature_matches_count
        )
        sequence_experiment_load = load_sequence_experiment_project_artifact(
            project_payload=data,
            project_dir=read_result.project_dir,
            artifact_root_rel=read_result.artifact_root_rel,
        )
        sequence_experiments_count = 0
        diagnostics: list[ProjectDiagnostic] = []
        if sequence_experiment_load.error:
            diagnostics.append(
                ProjectDiagnostic(
                    severity="warning",
                    code="sequence_experiment_library_unavailable",
                    message=sequence_experiment_load.error,
                    path=str(path),
                )
            )
        elif sequence_experiment_load.library is not None:
            sequence_experiments_count = len(
                sequence_experiment_load.library.experiments
            )
        kind = (
            PROJECT_KIND_AUTOSAVE
            if is_autosave_project(path, self.autosave_file)
            else PROJECT_KIND_CANONICAL
        )
        if domain_count <= 0 and sequence_experiments_count <= 0:
            diagnostics.append(
                ProjectDiagnostic(
                    severity="warning",
                    code="empty_project_domain",
                    message=translate(
                        "SelectorMessages",
                        "В проекте нет элементов, признаков или связей.",
                    ),
                    path=str(path),
                )
            )
        status = PROJECT_STATUS_WARNING if diagnostics else PROJECT_STATUS_READY
        issue = diagnostics[0].code if diagnostics else ""
        tree_modules = tuple(
            dict(item)
            for item in list(data.get("tree_modules") or [])
            if isinstance(item, dict)
        )
        return self._with_metadata(
            ProjectEntry(
                path=str(path),
                name=_project_name(path, data),
                kind=kind,
                status=status,
                issue=issue,
                json_role=PROJECT_JSON_ROLE_CANONICAL,
                modified_at=_modified_at(path),
                relative_path=_relative_to(path, self.default_project_dir),
                project_dir=str(path.parent),
                elements_count=elements_count,
                edges_count=edges_count,
                features_count=features_count,
                feature_matches_count=feature_matches_count,
                sequence_experiments_count=sequence_experiments_count,
                tree_modules=tree_modules,
                diagnostics=tuple(diagnostics),
                base_screenshot_ref=read_result.base_screenshot_rel_path,
                source=source,
            )
        )

    def _agent_export_entry(
        self,
        path: Path,
        payload: dict[str, Any],
        *,
        source: str,
    ) -> ProjectEntry:
        linked = _resolve_linked_project(path, payload)
        return self._non_project_entry(
            path,
            payload,
            kind=PROJECT_KIND_AGENT_EXPORT,
            issue="for_ai_agent_export_not_openable",
            json_role=PROJECT_JSON_ROLE_FOR_AI_AGENT,
            linked_project_path=str(linked) if linked else "",
            diagnostics=(
                ProjectDiagnostic(
                    severity="warning",
                    code="for_ai_agent_export_not_openable",
                    message=translate(
                        "SelectorMessages",
                        "Это экспорт для агента, а не canonical project.",
                    ),
                    path=str(path),
                    details=(
                        translate(
                            "SelectorMessages",
                            "Откройте canonical project: {linked}",
                        ).format(linked=linked)
                        if linked
                        else translate(
                            "SelectorMessages",
                            "Ссылка на canonical project не найдена.",
                        )
                    ),
                ),
            ),
            source=source,
        )

    def _tree_module_entry(
        self,
        path: Path,
        payload: dict[str, Any],
        *,
        source: str,
    ) -> ProjectEntry:
        module = (
            payload.get("module") if isinstance(payload.get("module"), dict) else {}
        )
        name = str(module.get("name") or payload.get("name") or path.stem)
        return self._with_metadata(
            ProjectEntry(
                path=str(path),
                name=name,
                kind=PROJECT_KIND_TREE_MODULE,
                status=PROJECT_STATUS_WARNING,
                issue="tree_module_not_project",
                json_role=PROJECT_JSON_ROLE_TREE_MODULE,
                modified_at=_modified_at(path),
                relative_path=_relative_to(path, self.default_project_dir),
                project_dir=str(path.parent),
                diagnostics=(
                    ProjectDiagnostic(
                        severity="warning",
                        code="tree_module_not_project",
                        message=translate(
                            "SelectorMessages",
                            "Это JSON tree module, а не canonical project.",
                        ),
                        path=str(path),
                    ),
                ),
                source=source,
            )
        )

    def _non_project_entry(
        self,
        path: Path,
        payload: dict[str, Any],
        *,
        kind: str,
        issue: str,
        source: str,
        status: str = PROJECT_STATUS_ERROR,
        json_role: str | None = None,
        linked_project_path: str = "",
        diagnostics: tuple[ProjectDiagnostic, ...] = (),
    ) -> ProjectEntry:
        if not diagnostics:
            severity = "error" if status == PROJECT_STATUS_ERROR else "warning"
            diagnostics = (
                ProjectDiagnostic(
                    severity=severity,
                    code=issue or "project_io_issue",
                    message=issue or "Project Manager diagnostic.",
                    path=str(path),
                ),
            )
        return self._with_metadata(
            ProjectEntry(
                path=str(path),
                name=_project_name(path, payload),
                kind=kind,
                status=status,
                issue=issue,
                json_role=str(
                    json_role
                    if json_role is not None
                    else payload.get("json_role") or ""
                ),
                modified_at=_modified_at(path),
                relative_path=_relative_to(path, self.default_project_dir),
                project_dir=str(path.parent),
                linked_project_path=linked_project_path,
                diagnostics=diagnostics,
                source=source,
            )
        )

    def _entry_from_error(
        self,
        path: Path,
        *,
        kind: str,
        issue: str,
        json_role: str,
        diagnostics: tuple[ProjectDiagnostic, ...],
        source: str,
    ) -> ProjectEntry:
        return self._with_metadata(
            ProjectEntry(
                path=str(path),
                name=path.stem,
                kind=kind,
                status=PROJECT_STATUS_ERROR,
                issue=issue,
                json_role=json_role,
                diagnostics=diagnostics,
                modified_at=_modified_at(path) if path.exists() else "",
                relative_path=_relative_to(path, self.default_project_dir),
                project_dir=str(path.parent),
                source=source,
            )
        )

    def _missing_entry(self, path: Path, *, source: str) -> ProjectEntry:
        logger.error("Project history entry is missing on disk: %s", path)
        return self._with_metadata(
            ProjectEntry(
                path=str(path),
                name=path.stem or str(path),
                kind=PROJECT_KIND_MISSING,
                status=PROJECT_STATUS_ERROR,
                issue="file_not_found",
                diagnostics=(
                    ProjectDiagnostic(
                        severity="error",
                        code="file_not_found",
                        message=translate("SelectorMessages", "Файл проекта из истории не найден."),
                        path=str(path),
                    ),
                ),
                relative_path=_relative_to(path, self.default_project_dir),
                project_dir=str(path.parent),
                source=source,
            )
        )

    def _with_metadata(self, entry: ProjectEntry) -> ProjectEntry:
        if self.metadata_store is None:
            return entry
        metadata = self.metadata_store.metadata_for(entry.path)
        return ProjectEntry(
            **{
                **entry.__dict__,
                "tags": tuple(metadata.get("tags") or ()),
                "notes": str(metadata.get("notes") or ""),
            }
        )


def _tree_module_nodes(entry: ProjectEntry) -> list[ProjectMapNode]:
    nodes: list[ProjectMapNode] = []
    for module in entry.tree_modules:
        raw_name = module.get("name")
        raw_name = raw_name or module.get("module_slug")
        raw_name = raw_name or module.get("module_id")
        name = str(raw_name or "tree_module")
        status = str(module.get("freshness") or PROJECT_STATUS_READY)
        detail = str(
            module.get("module_json_ref") or module.get("root_element_id") or ""
        )
        nodes.append(
            ProjectMapNode(
                title=name,
                kind=PROJECT_KIND_TREE_MODULE,
                status=status,
                path=str(module.get("module_json_ref") or ""),
                detail=detail,
            )
        )
    return nodes


def _project_json_paths(root: Path):
    # Prune caches, source environments and artifact bundles before traversing.
    # A workspace may contain hundreds of thousands of unrelated files.
    def on_error(error):
        raise error
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=on_error):
        dirs[:] = [name for name in dirs
                   if name.casefold() not in PROJECT_SCAN_IGNORED_DIR_NAMES
                   and not _is_artifact_dir_name(name)
                   and not Path(directory, name).is_symlink()
                   and not Path(directory, name).is_junction()]
        for name in files:
            if name.casefold().endswith(".json"):
                yield Path(directory, name)


def _should_scan_project_json_path(path: Path) -> bool:
    parts = [part.casefold() for part in path.parts]
    if any(part in PROJECT_SCAN_IGNORED_DIR_NAMES for part in parts[:-1]):
        return False
    if any(_is_artifact_dir_name(part) for part in parts[:-1]):
        return False
    file_name = path.name.casefold()
    if file_name.endswith(".timeline-state.json"):
        return False
    if file_name.endswith(".frame-bound-image-series-index.json"):
        return False
    if file_name in PROJECT_SCAN_IGNORED_FILE_NAMES:
        return False
    if file_name.startswith("user_actions_") and file_name.endswith(".json"):
        return False
    return True


def _is_artifact_dir_name(name: str) -> bool:
    lowered = str(name or "").casefold()
    return (
        lowered.endswith("_artifacts")
        or lowered.endswith("_artifacts.__previous")
        or lowered.endswith("_artifacts.__staging")
    )


def _looks_like_canonical_project_payload(payload: dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    # schema_version, edges and capture_context also occur in ordinary code
    # data. Only project-specific evidence admits a missing-role document to
    # canonical validation (which still reports the missing role).
    schema = str(payload.get("$schema") or "")
    return ("screph-project-" in schema
            or ("project_info" in payload and "gui_elements" in payload))


def _should_skip_scan_entry(entry: ProjectEntry) -> bool:
    return (
        entry.source == "scan"
        and entry.kind == PROJECT_KIND_UNKNOWN
        and (entry.issue == "json_without_project_markers"
             or entry.issue.startswith("non_canonical_json_role:"))
    )


def _resolve_linked_project(path: Path, payload: dict[str, Any]) -> Path | None:
    refs: list[str] = []
    source_project = payload.get("source_project")
    if isinstance(source_project, dict):
        refs.extend(
            str(source_project.get(key) or "")
            for key in ("canonical_project_ref", "ref", "path")
        )
    project_documents = payload.get("project_documents")
    if isinstance(project_documents, dict):
        refs.append(str(project_documents.get("canonical_project_ref") or ""))
    for ref in refs:
        text = ref.strip()
        if not text:
            continue
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        try:
            candidate = candidate.resolve(strict=False)
        except Exception:
            pass
        if candidate.exists():
            return candidate
    return None


def _project_name(path: Path, payload: dict[str, Any]) -> str:
    project_info = payload.get("project_info")
    if isinstance(project_info, dict):
        name = str(project_info.get("name") or "").strip()
        if name:
            return name
    source = payload.get("source_project")
    if isinstance(source, dict):
        name = str(source.get("name") or "").strip()
        if name:
            return name
    return path.stem


def _count_list(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _modified_at(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(
            timespec="seconds"
        )
    except Exception:
        logger.exception("Could not read project mtime: %s", path)
        return ""


def _relative_to(path: Path, root: Path) -> str:
    try:
        return str(path.resolve(strict=False).relative_to(root.resolve(strict=False)))
    except Exception:
        return str(path)


def _entry_sort_key(entry: ProjectEntry) -> tuple[int, str, str]:
    priority = {
        PROJECT_KIND_CANONICAL: 0,
        PROJECT_KIND_AUTOSAVE: 1,
        PROJECT_KIND_AGENT_EXPORT: 2,
        PROJECT_KIND_TREE_MODULE: 3,
    }.get(entry.kind, 9)
    return priority, entry.relative_path.casefold(), entry.path.casefold()


def _entry_counts(entry: ProjectEntry) -> str:
    parts = []
    if entry.elements_count:
        parts.append(f"elements={entry.elements_count}")
    if entry.edges_count:
        parts.append(f"edges={entry.edges_count}")
    if entry.features_count:
        parts.append(f"features={entry.features_count}")
    if entry.sequence_experiments_count:
        parts.append(f"sequence_experiments={entry.sequence_experiments_count}")
    if entry.tree_modules:
        parts.append(f"modules={len(entry.tree_modules)}")
    return ", ".join(parts) if parts else entry.issue


def _path_key(path: Path) -> str:
    try:
        return str(path.resolve(strict=False)).casefold()
    except Exception:
        return str(path).casefold()


def _is_descendant_or_same(path: Path, parent: Path) -> bool:
    try:
        path_resolved = path.resolve(strict=False)
        parent_resolved = parent.resolve(strict=False)
        return (
            path_resolved == parent_resolved or parent_resolved in path_resolved.parents
        )
    except Exception:
        return False


def _nearest_parent_dir(
    entry_dir: Path,
    entries: list[ProjectEntry],
    root_dir: Path,
) -> Path:
    candidates: list[Path] = []
    for entry in entries:
        candidate = Path(entry.project_dir).resolve()
        if candidate == entry_dir:
            continue
        if _is_descendant_or_same(entry_dir, candidate):
            candidates.append(candidate)
    if not candidates:
        return root_dir
    return max(candidates, key=lambda item: len(item.parts))
