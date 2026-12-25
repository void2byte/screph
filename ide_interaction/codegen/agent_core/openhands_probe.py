from __future__ import annotations

import importlib
import importlib.util
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from runtime.agent_hosts.openhands.sdk import load_core_primitives


# Minimal module set for the local SDK + task-tracker path.
MINIMAL_RUNTIME_IMPORTS = (
    "deprecation",
    "fastmcp",
    "frontmatter",
    "httpx",
    "litellm",
    "lmnr",
    "pydantic",
    "pythonjsonlogger",
    "tenacity",
    "websockets",
    "cachetools",
)

OPTIONAL_RUNTIME_IMPORTS = (
    "browser_use",
    "tom_swe",
)


@dataclass(frozen=True)
class VendoredOpenHandsLayout:
    repo_root: Path
    source_roots: tuple[Path, ...]
    present: bool
    source: str = "vendored"


OpenHandsRuntimeLayout = VendoredOpenHandsLayout


@dataclass(frozen=True)
class OpenHandsRuntimeProbe:
    layout: VendoredOpenHandsLayout
    missing_required_imports: tuple[str, ...]
    missing_optional_imports: tuple[str, ...]
    import_error: str
    runtime_ready: bool
    reasons: tuple[str, ...]


def openhands_agent_core_requested() -> bool:
    return True


def discover_vendored_openhands_layout(
    *,
    repo_root: Path | None = None,
) -> VendoredOpenHandsLayout:
    codegen_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[1]
    vendored_root = codegen_root / "vendor" / "OpenHands-sdk"
    sdk_root = vendored_root / "openhands-sdk"
    tools_root = vendored_root / "openhands-tools"
    workspace_root = vendored_root / "openhands-workspace"
    source_roots = tuple(
        path for path in (sdk_root, tools_root, workspace_root) if path.exists()
    )
    present = sdk_root.exists() and tools_root.exists()
    return VendoredOpenHandsLayout(
        repo_root=vendored_root,
        source_roots=source_roots,
        present=present,
        source="vendored",
    )


def _module_available(name: str) -> bool:
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _installed_openhands_runtime_available() -> bool:
    return _module_available("openhands.sdk") and _module_available("openhands.tools")


def discover_openhands_runtime_layout(
    *,
    repo_root: Path | None = None,
) -> OpenHandsRuntimeLayout:
    if _installed_openhands_runtime_available():
        return OpenHandsRuntimeLayout(
            repo_root=Path(""),
            source_roots=(),
            present=True,
            source="installed",
        )
    return discover_vendored_openhands_layout(repo_root=repo_root)


@contextmanager
def prepend_openhands_source_roots(
    *,
    layout: OpenHandsRuntimeLayout | None = None,
) -> Iterator[OpenHandsRuntimeLayout]:
    actual_layout = layout or discover_openhands_runtime_layout()
    previous = list(sys.path)
    try:
        for raw_path in reversed(actual_layout.source_roots):
            path_text = str(raw_path)
            if path_text not in sys.path:
                sys.path.insert(0, path_text)
        yield actual_layout
    finally:
        sys.path[:] = previous


def load_openhands_runtime_primitives(
    *,
    layout: OpenHandsRuntimeLayout | None = None,
) -> dict[str, Any]:
    with prepend_openhands_source_roots(layout=layout):
        core = load_core_primitives()
        from runtime.agent_hosts.openhands.agent import ExplicitToolsAgent
        core["Agent"] = ExplicitToolsAgent
        agent_base_module = importlib.import_module("openhands.sdk.agent.base")
        skills_module = importlib.import_module("openhands.sdk.skills")
        subagent_schema_module = importlib.import_module(
            "openhands.sdk.subagent.schema"
        )
        subagent_registry_module = importlib.import_module(
            "openhands.sdk.subagent.registry"
        )
        subagent_load_module = importlib.import_module("openhands.sdk.subagent.load")
        conversation_factory_module = importlib.import_module(
            "openhands.sdk.conversation.conversation"
        )
        remote_conversation_module = importlib.import_module(
            "openhands.sdk.conversation.impl.remote_conversation"
        )
        security_module = importlib.import_module("openhands.sdk.security")
        workspace_module = importlib.import_module("openhands.sdk.workspace.workspace")
        remote_workspace_module = importlib.import_module(
            "openhands.sdk.workspace.remote.base"
        )
        task_tracker_module = importlib.import_module(
            "openhands.tools.task_tracker.definition"
        )
        task_module = importlib.import_module("openhands.tools.task.definition")
    return {
        **core,
        "AgentBase": agent_base_module.AgentBase,
        "Skill": skills_module.Skill,
        "load_project_skills": skills_module.load_project_skills,
        "AgentDefinition": subagent_schema_module.AgentDefinition,
        "register_plugin_agents": subagent_registry_module.register_plugin_agents,
        "get_registered_agent_definitions": (
            subagent_registry_module.get_registered_agent_definitions
        ),
        "load_project_agents": subagent_load_module.load_project_agents,
        "Conversation": conversation_factory_module.Conversation,
        "RemoteConversation": remote_conversation_module.RemoteConversation,
        "RemoteWorkspace": remote_workspace_module.RemoteWorkspace,
        "ConfirmRisky": security_module.ConfirmRisky,
        "NeverConfirm": security_module.NeverConfirm,
        "SecurityRisk": security_module.SecurityRisk,
        "PatternSecurityAnalyzer": security_module.PatternSecurityAnalyzer,
        "PolicyRailSecurityAnalyzer": security_module.PolicyRailSecurityAnalyzer,
        "EnsembleSecurityAnalyzer": security_module.EnsembleSecurityAnalyzer,
        "Workspace": workspace_module.Workspace,
        "TaskTrackerTool": task_tracker_module.TaskTrackerTool,
        "TaskToolSet": task_module.TaskToolSet,
    }


def probe_openhands_runtime(
    *,
    try_import: bool = True,
    layout: OpenHandsRuntimeLayout | None = None,
) -> OpenHandsRuntimeProbe:
    actual_layout = layout or discover_openhands_runtime_layout()
    reasons: list[str] = []
    if not actual_layout.present:
        reasons.append("openhands_runtime_missing")
        return OpenHandsRuntimeProbe(
            layout=actual_layout,
            missing_required_imports=(),
            missing_optional_imports=(),
            import_error="",
            runtime_ready=False,
            reasons=tuple(reasons),
        )

    missing_required = tuple(
        name for name in MINIMAL_RUNTIME_IMPORTS if not _module_available(name)
    )
    missing_optional = tuple(
        name for name in OPTIONAL_RUNTIME_IMPORTS if not _module_available(name)
    )

    if missing_required:
        reasons.append("missing_dependencies")
        return OpenHandsRuntimeProbe(
            layout=actual_layout,
            missing_required_imports=missing_required,
            missing_optional_imports=missing_optional,
            import_error="",
            runtime_ready=False,
            reasons=tuple(reasons),
        )

    if not try_import:
        reasons.append("dependencies_ready")
        return OpenHandsRuntimeProbe(
            layout=actual_layout,
            missing_required_imports=(),
            missing_optional_imports=missing_optional,
            import_error="",
            runtime_ready=True,
            reasons=tuple(reasons),
        )

    import_error = ""
    try:
        load_openhands_runtime_primitives(layout=actual_layout)
    except Exception as exc:
        import_error = f"{type(exc).__name__}: {exc}"
        reasons.append("runtime_import_failed")
        runtime_ready = False
    else:
        reasons.append("openhands_runtime_ready")
        runtime_ready = True

    return OpenHandsRuntimeProbe(
        layout=actual_layout,
        missing_required_imports=(),
        missing_optional_imports=missing_optional,
        import_error=import_error,
        runtime_ready=runtime_ready,
        reasons=tuple(reasons),
    )
