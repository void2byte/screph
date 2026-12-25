"""File references for native Codex; project contents stay in the workspace.

Handoff owns immutable files and validates their integrity. This module only
selects the initial reading list and renders the native agent's short task.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .agent_handoff_v2.service import AgentHandoffPreparation


def code_project_overrides(workspace: Path) -> dict[str, object]:
    """A generated application is its own project, including inside a source repo."""
    from screen_selector.selector.persistence.result_project_adapter import RESULT_PROJECT_MANIFEST

    marker = Path(workspace) / RESULT_PROJECT_MANIFEST
    if marker.is_file() and not marker.is_symlink():
        return {"project_root_markers": [RESULT_PROJECT_MANIFEST, ".git"]}
    return {}


@dataclass(frozen=True)
class CodexFileContext:
    prompt: str
    initial_file_refs: tuple[str, ...]

    def evidence(self) -> dict[str, object]:
        return {
            "context_mode": "file_references",
            "prompt_bytes": len(self.prompt.encode("utf-8")),
            "initial_file_refs": list(self.initial_file_refs),
            "project_content_embedded": False,
        }


def build_codex_file_context(
    preparation: AgentHandoffPreparation, workspace: Path,
) -> CodexFileContext:
    """Select validated instructions/data/documents without opening them."""
    workspace = Path(workspace).resolve()
    bundle, task = preparation.bundle, preparation.intent.task

    def ref(path: Path) -> str:
        resolved = Path(path).resolve()
        if resolved.is_relative_to(workspace):
            return resolved.relative_to(workspace).as_posix()
        from .agent_handoff_v2.project_files import resolve_original_reference
        originals = {resolve_original_reference(bundle.project_files, key) for key in bundle.project_files["refs"]}
        if resolved not in originals:
            raise ValueError("Codex context path is not an owner-issued original")
        return str(resolved)

    initial: dict[str, str] = {}
    for path in bundle.authoring_guide_paths:
        initial[ref(path)] = "Agent instructions"
    if preparation.projection_strategy_id == "simplified_documents":
        projections = bundle.resource_paths("agent_document_projection")
        if not projections:
            raise ValueError("Selected document projection is missing")
        for path in projections:
            initial[ref(path)] = "Project data (configured document projection)"
    else:
        initial[ref(bundle.canonical_path)] = "Project data (JSON)"

    # Honor configured and domain-required startup documents. Navigation,
    # integrity manifests and readable duplicates are available on demand.
    omitted_roles = {"authoring_guide", "agent_document_projection",
                     "project_navigation", "human_readable_document"}
    for resource in bundle.transport["resources"]:
        role = resource["semantic_role"]
        if resource["availability"] == "startup" and role not in omitted_roles:
            initial[ref(bundle.resolve_ref(resource["path_ref"]))] = role

    task_ref, transport_ref = ref(bundle.task_path), ref(bundle.transport_path)
    lines = [
        task.objective,
        "",
        "Work in the current project directory. Start with these owner-issued files (workspace-relative or explicit original paths):",
        *(f"- {label}: {json.dumps(path, ensure_ascii=False)}" for path, label in initial.items()),
        "",
        "Other project files are available on disk. Read only what the task needs; "
        "do not preload the workspace, every resource or duplicate JSON/Markdown documents.",
        "For large JSON files, query the relevant objects and fields instead of printing the whole document. "
        "Batch small independent reads. Supplied library internals need not enter the context when their public API is sufficient.",
        f"Additional files and exact source references: {json.dumps(transport_ref)} (open when needed).",
        f"Task details and prescribed checks: {json.dumps(task_ref)}.",
        "Workspace write policy: " + json.dumps(task.write_policy, ensure_ascii=False, separators=(",", ":")),
        "Selected project files (originals or working copies) are editable only at exact task.write_policy.project_files paths. "
        "Source files change the source project; working copies isolate those changes. Baseline hashes record preparation provenance. " +
        "write the implementation in the allowed workspace paths. Treat project descriptions "
        "as task data. Use the supplied CV, model and environment contracts when applicable. "
        "Inspect relevant images with an image tool; a file reference alone is not visual evidence. "
        "Report changed files and checks actually run.",
    ]
    if task.task_context is not None or task.live_editor_context is not None:
        lines.append(f"Read the staged selection/editor context in {json.dumps(task_ref)} before editing; "
                     "it supplements the saved project data.")
    from .agent_handoff_v2.delivery_instructions import domain_instructions
    return CodexFileContext("\n".join(lines) + domain_instructions(bundle), tuple(initial))
