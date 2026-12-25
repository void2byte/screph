"""
Public Screph Code package boundary.

This package no longer re-exports the legacy generation stack. The package root
is intentionally limited to launch/runtime/settings/target-files integration
surfaces that the rest of Screph is allowed to depend on.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


_EXPORTS: dict[str, tuple[str, str]] = {
    "open_codegen_workspace_file": (".workspace_entry", "open_codegen_workspace_file"),
    "open_codegen_plugin_task": (".workspace_entry", "open_codegen_plugin_task"),
    "open_codegen_context_task": (".workspace_entry", "open_codegen_context_task"),
    "guard_codegen_workspace_writes": (".workspace_entry", "guard_codegen_workspace_writes"),
    # GUI entry boundary
    "launch_codegen_gui": (".gui_entry", "launch_codegen_gui"),
    "resolve_codegen_gui_entry_command": (
        ".gui_entry",
        "resolve_codegen_gui_entry_command",
    ),
    # Runtime registry / shutdown boundary
    "create_codegen_instance": (".agent_runtime", "create_codegen_instance"),
    "CodegenInstance": (".agent_runtime", "CodegenInstance"),
    "CodegenShutdownRequest": (".agent_runtime", "CodegenShutdownRequest"),
    "build_codegen_shutdown_request": (
        ".agent_runtime",
        "build_codegen_shutdown_request",
    ),
    "get_codegen_shutdown_request_from_path": (
        ".agent_runtime",
        "get_codegen_shutdown_request_from_path",
    ),
    "list_codegen_instances": (".agent_runtime", "list_codegen_instances"),
    "register_codegen_instance": (".agent_runtime", "register_codegen_instance"),
    "terminate_codegen_instances": (
        ".agent_runtime",
        "terminate_codegen_instances",
    ),
    "unregister_codegen_instance": (
        ".agent_runtime",
        "unregister_codegen_instance",
    ),
    "write_codegen_shutdown_request_file": (
        ".agent_runtime",
        "write_codegen_shutdown_request_file",
    ),
    # Session/runtime path boundary
    "CODEGEN_CONTEXT_PATH_ENV_NAME": (
        ".session_runtime",
        "CODEGEN_CONTEXT_PATH_ENV_NAME",
    ),
    "CODEGEN_SESSION_ID_ENV_NAME": (
        ".session_runtime",
        "CODEGEN_SESSION_ID_ENV_NAME",
    ),
    "CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME": (
        ".session_runtime",
        "CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME",
    ),
    "CodegenSessionPaths": (".session_runtime", "CodegenSessionPaths"),
    "build_codegen_session_env": (
        ".session_runtime",
        "build_codegen_session_env",
    ),
    "build_codegen_session_paths": (
        ".session_runtime",
        "build_codegen_session_paths",
    ),
    "ensure_codegen_session": (".session_runtime", "ensure_codegen_session"),
    "ensure_current_process_codegen_session": (
        ".session_runtime",
        "ensure_current_process_codegen_session",
    ),
    "get_codegen_session_from_env": (
        ".session_runtime",
        "get_codegen_session_from_env",
    ),
    "get_codegen_sessions_root": (
        ".session_runtime",
        "get_codegen_sessions_root",
    ),
    "resolve_codegen_context_path": (
        ".session_runtime",
        "resolve_codegen_context_path",
    ),
    # Settings boundary
    "CodegenSettings": (".settings", "CodegenSettings"),
    "get_codegen_settings": (".settings", "get_codegen_settings"),
    "save_codegen_settings": (".settings", "save_codegen_settings"),
    # Target-file boundary
    "CodegenTargetProfile": (
        ".target_files",
        "CodegenTargetProfile",
    ),
    "iter_codegen_target_candidates": (
        ".target_files",
        "iter_codegen_target_candidates",
    ),
    "resolve_codegen_primary_target_path": (
        ".target_files",
        "resolve_codegen_primary_target_path",
    ),
    "resolve_codegen_project_dir": (
        ".target_files",
        "resolve_codegen_project_dir",
    ),
    "resolve_codegen_target_profile": (
        ".target_files",
        "resolve_codegen_target_profile",
    ),
    # Run and inspect final-code target boundary
    "FinalCodeRuntimeTargetProvider": (
        ".runtime_target",
        "FinalCodeRuntimeTargetProvider",
    ),
    "FinalCodeLaunchSpecError": (
        ".runtime_launch",
        "FinalCodeLaunchSpecError",
    ),
    "build_python_final_code_launch_spec": (
        ".runtime_launch",
        "build_python_final_code_launch_spec",
    ),
    "snapshot_python_final_code_environment": (
        ".runtime_launch",
        "snapshot_python_final_code_environment",
    ),
    "snapshot_runtime_dependency_settings": (
        ".runtime_launch",
        "snapshot_runtime_dependency_settings",
    ),
    "FinalCodeExecutionService": (
        ".final_code_execution",
        "FinalCodeExecutionService",
    ),
}

__all__ = sorted(_EXPORTS)

__version__ = "2.0.0"
__author__ = "Screph Development Team"


def __getattr__(name: str) -> Any:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    module = import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
