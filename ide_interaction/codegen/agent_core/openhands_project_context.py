from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping


logger = logging.getLogger(__name__)

_BUILTIN_SKILL_NAME = "screph-code-runtime"
_BUILTIN_AGENT_NAMES = (
    "screph-code-explorer",
    "screph-test-runner",
)


@dataclass(frozen=True)
class OpenHandsProjectContextDiagnostics:
    workspace_root: Path
    skill_names: tuple[str, ...]
    skill_sources: tuple[str, ...]


@dataclass(frozen=True)
class OpenHandsSubagentDiagnostics:
    workspace_root: Path
    builtin_agent_names: tuple[str, ...]
    project_agent_names: tuple[str, ...]


def _assets_root() -> Path:
    return Path(__file__).resolve().parents[1] / "agent_assets"


def _required_asset(path: Path) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f"Required Screph Code OpenHands asset is missing: {path}")
    return path


def _source_uses_modern_agents_convention(source: object, *, kind: str) -> bool:
    value = str(source or "").strip()
    if not value:
        return False
    path = Path(value)
    if kind == "skill" and path.name.lower() == "agents.md":
        return True
    parts = tuple(part.lower() for part in path.parts)
    expected_leaf = "skills" if kind == "skill" else "agents"
    return any(
        parts[index : index + 2] == (".agents", expected_leaf)
        for index in range(max(0, len(parts) - 1))
    )


def build_openhands_agent_context(
    *,
    primitives: Mapping[str, Any],
    workspace_root: Path,
    system_prompt: str,
    remote_working_dir: str | None = None,
) -> tuple[Any, OpenHandsProjectContextDiagnostics]:
    """Keep mandatory AGENTS guidance and packaged rules in the SDK context.

    External SKILL.md files belong to the enabled shared skill catalog. Loading
    them into SDK Skill objects would bypass settings and render shell expansions.
    """

    root = Path(workspace_root).resolve()
    discovered_skills = list(primitives["load_project_skills"](root))
    project_skills = [
        skill
        for skill in discovered_skills
        if Path(str(skill.source or "")).name.lower() == "agents.md"
    ]
    ignored_sources = tuple(
        str(skill.source or "")
        for skill in discovered_skills
        if skill not in project_skills
    )
    if ignored_sources:
        logger.info(
            "codegen.openhands.project_context.ignored_legacy_sources sources=%s",
            ignored_sources,
        )
    if remote_working_dir is not None:
        remote_root = PurePosixPath(str(remote_working_dir))
        remapped_skills = []
        for skill in project_skills:
            source = Path(str(skill.source or "")).resolve()
            try:
                relative_source = source.relative_to(root)
            except ValueError as exc:
                raise ValueError(
                    "Remote OpenHands project skill is outside the shared "
                    f"workspace mount: {source}"
                ) from exc
            remote_source = str(
                remote_root.joinpath(*relative_source.parts)
            )
            update: dict[str, Any] = {"source": remote_source}
            resources = getattr(skill, "resources", None)
            if resources is not None:
                source_parent = relative_source.parent
                update["resources"] = resources.model_copy(
                    update={
                        "skill_root": str(
                            remote_root.joinpath(*source_parent.parts)
                        )
                    }
                )
            remapped_skills.append(skill.model_copy(update=update))
        project_skills = remapped_skills

    names = {str(skill.name) for skill in project_skills}
    if _BUILTIN_SKILL_NAME in names:
        raise ValueError(
            "Project skill uses reserved Screph Code name: "
            f"{_BUILTIN_SKILL_NAME}"
        )

    builtin_path = _required_asset(
        _assets_root() / "skills" / "screph-code-runtime.md"
    )
    builtin_skill = primitives["Skill"].load(builtin_path)
    if str(builtin_skill.name) != _BUILTIN_SKILL_NAME:
        raise ValueError(
            "Bundled Screph Code skill identity does not match its reserved name."
        )
    if remote_working_dir is not None:
        builtin_skill = builtin_skill.model_copy(update={"source": None})

    skills = [*project_skills, builtin_skill]
    context = primitives["AgentContext"](
        skills=skills,
        system_message_suffix=str(system_prompt or "").strip() or None,
        load_user_skills=False,
        load_public_skills=False,
        load_project_skills=False,
    )
    diagnostics = OpenHandsProjectContextDiagnostics(
        workspace_root=root,
        skill_names=tuple(str(skill.name) for skill in skills),
        skill_sources=tuple(str(skill.source or "") for skill in skills),
    )
    logger.info(
        "codegen.openhands.project_context.ready workspace=%s skills=%s",
        root,
        diagnostics.skill_names,
    )
    return context, diagnostics


def register_openhands_full_mode_subagents(
    *,
    primitives: Mapping[str, Any],
    workspace_root: Path,
) -> OpenHandsSubagentDiagnostics:
    """Register packaged and project agents before a full-mode conversation."""

    root = Path(workspace_root).resolve()
    agents_root = _assets_root() / "agents"
    definitions = []
    for name in _BUILTIN_AGENT_NAMES:
        definition = primitives["AgentDefinition"].load(
            _required_asset(agents_root / f"{name}.md")
        )
        if str(definition.name) != name:
            raise ValueError(
                "Bundled Screph Code subagent identity does not match filename: "
                f"{name}"
            )
        definitions.append(definition)

    primitives["register_plugin_agents"](
        agents=definitions,
        work_dir=root,
    )
    discovered_project_agents = list(primitives["load_project_agents"](root))
    project_agents = [
        definition
        for definition in discovered_project_agents
        if _source_uses_modern_agents_convention(
            definition.source,
            kind="agent",
        )
    ]
    reserved_collisions = sorted(
        str(definition.name)
        for definition in project_agents
        if str(definition.name) in _BUILTIN_AGENT_NAMES
    )
    if reserved_collisions:
        raise ValueError(
            "Project subagent uses reserved Screph Code name: "
            + ", ".join(reserved_collisions)
        )
    primitives["register_plugin_agents"](
        agents=project_agents,
        work_dir=root,
    )
    registered_definitions = {
        str(definition.name): definition
        for definition in primitives["get_registered_agent_definitions"]()
    }
    for name, expected in zip(_BUILTIN_AGENT_NAMES, definitions, strict=True):
        actual = registered_definitions.get(name)
        if actual is None or Path(str(actual.source or "")).resolve() != Path(
            str(expected.source or "")
        ).resolve():
            raise RuntimeError(
                "Reserved Screph Code subagent registration was shadowed: "
                f"{name}"
            )
    diagnostics = OpenHandsSubagentDiagnostics(
        workspace_root=root,
        builtin_agent_names=_BUILTIN_AGENT_NAMES,
        project_agent_names=tuple(str(item.name) for item in project_agents),
    )
    logger.info(
        "codegen.openhands.subagents.ready workspace=%s builtin=%s project=%s",
        root,
        diagnostics.builtin_agent_names,
        diagnostics.project_agent_names,
    )
    return diagnostics
__all__ = [
    "OpenHandsProjectContextDiagnostics",
    "OpenHandsSubagentDiagnostics",
    "build_openhands_agent_context",
    "register_openhands_full_mode_subagents",
]
