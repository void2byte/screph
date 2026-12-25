"""Codex VS Code bridge request helpers for Screph tree modules."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from .codex_vscode_launcher import CodexVSCodeInteraction


TREE_MODULE_CODEX_KIND = "tree_module_agent_task"


@dataclass(frozen=True)
class TreeModuleCodexRequest:
    workspace: Path
    message: str
    composer_message: str
    attachments: tuple[Path, ...]
    kind: str = TREE_MODULE_CODEX_KIND


def build_tree_module_codex_request(
    *,
    project_root: Path,
    project_json_path: Path,
    module_json_path: Path,
    agent_task_path: Path,
    class_file_path: Optional[Path],
    entry: Mapping[str, Any],
    context_prompt: str,
) -> TreeModuleCodexRequest:
    workspace = _require_dir(project_root, "project_root")
    project_json = _require_scoped_file(
        project_json_path,
        workspace,
        "project_json",
    )
    module_json = _require_scoped_file(
        module_json_path,
        workspace,
        "module_json",
    )
    agent_task = _require_scoped_file(
        agent_task_path,
        workspace,
        "agent_task",
    )
    helper_class = (
        _require_scoped_file(class_file_path, workspace, "helper_class")
        if class_file_path is not None
        else None
    )

    attachments = [agent_task, module_json, project_json]
    if helper_class is not None:
        attachments.append(helper_class)

    class_name = str(entry.get("class_name") or "").strip()
    root_element_id = str(entry.get("root_element_id") or "").strip()
    module_id = str(entry.get("module_id") or "").strip()
    freshness = str(entry.get("freshness") or "unknown").strip()
    asset_mode = str(entry.get("asset_mode") or "refs_only").strip()
    composer_message = (
        "Изучи `agent_task.md`, `module.json` и canonical project JSON. "
        "Работай из корня проекта Screph; tree module используй как компактный "
        "контекст выбранной ветки."
    )
    lines = [
        "# Screph Tree Module Codex Request",
        "",
        "Use the attached files as the working context for this tree module.",
        "Work from the full project root, not from the module folder.",
        "",
        "## Workspace",
        "",
        f"- project_root: `{workspace}`",
        "- canonical_project_json: resolve transport.documents.canonical_ref",
        "",
        "## Module",
        "",
        f"- module_json project_ref: `{module_json.relative_to(workspace).as_posix()}`",
        f"- agent_task project_ref: `{agent_task.relative_to(workspace).as_posix()}`",
        f"- module_id: `{module_id}`",
        f"- root_element_id: `{root_element_id}`",
        f"- class_name: `{class_name}`",
        f"- freshness: `{freshness}`",
        f"- asset_mode: `{asset_mode}`",
    ]
    if helper_class is not None:
        lines.append(f"- helper_class project_ref: `{helper_class.relative_to(workspace).as_posix()}`")
    lines.extend(
        [
            "",
            "## Rules",
            "",
            "- Resolve selected files through transport resources/project_ref; do not bypass copied files by opening their original project paths.",
            "- Treat `module.json` as a derived read-only context artifact.",
            "- Apply source changes through canonical project data or normal source files.",
            "- You may inspect dependencies and edit other project modules when needed.",
            "- If freshness is not `fresh`, ask Screph/user to regenerate the module before relying on it.",
        ]
    )
    normalized_prompt = str(context_prompt or "").strip()
    if normalized_prompt:
        lines.extend(["", "## Screph Context Prompt", "", normalized_prompt])

    return TreeModuleCodexRequest(
        workspace=workspace,
        message="\n".join(lines).strip(),
        composer_message=composer_message,
        attachments=tuple(attachments),
    )


def send_tree_module_to_codex_vscode(
    *,
    settings_manager: Any,
    project_root: Path,
    project_json_path: Path,
    module_json_path: Path,
    agent_task_path: Path,
    class_file_path: Optional[Path],
    entry: Mapping[str, Any],
    context_prompt: str,
    project_file_policy: dict,
    interaction: Optional[CodexVSCodeInteraction] = None,
) -> Path | None:
    request = build_tree_module_codex_request(
        project_root=project_root,
        project_json_path=project_json_path,
        module_json_path=module_json_path,
        agent_task_path=agent_task_path,
        class_file_path=class_file_path,
        entry=entry,
        context_prompt=context_prompt,
    )
    from ide_interaction.agent_handoff_v2.adapters.delivery_resources import DeliveryResource
    from screen_selector.selector.persistence.project_location import resolve_project_location
    canonical = resolve_project_location(project_json_path).canonical_path
    role_by_path = {
        Path(module_json_path).resolve(): ("tree_module_context", "application/json"),
        Path(agent_task_path).resolve(): ("tree_module_agent_task", "text/markdown"),
    }
    if class_file_path is not None:
        role_by_path[Path(class_file_path).resolve()] = ("tree_module_helper", "text/x-python")
    resources = tuple(DeliveryResource.from_file(
        source_path=source, semantic_role=role, media_type=media,
        entity_kind="tree_module", entity_id=str(entry.get("module_id") or "") + ":" + source.name,
        original_name=source.name, availability="startup",
        project_ref=source.relative_to(canonical.parent).as_posix() if source.is_relative_to(canonical.parent) else "",
    ) for source, (role, media) in role_by_path.items())
    codex = interaction or CodexVSCodeInteraction(settings_manager=settings_manager)
    request_path = codex.send_generation_request(
        request.workspace, canonical, None,
        objective=request.composer_message + "\n\n" + request.message,
        delivery_resources=resources, project_file_policy=project_file_policy,
        request_kind=request.kind,
    )
    return Path(request_path) if request_path is not None else None


def _require_dir(path: Path, label: str) -> Path:
    resolved = Path(path).resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(
            f"{label} does not exist or is not a directory: {resolved}"
        )
    return resolved


def _require_scoped_file(path: Path, root: Path, label: str) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise ValueError(f"{label} must not be a symlink: {candidate}")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"{label} must stay inside project_root: {resolved}"
        ) from exc
    if not resolved.is_file():
        raise FileNotFoundError(
            f"{label} does not exist or is not a file: {resolved}"
        )
    return resolved
