from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import ide_interaction.codegen as codegen_package


EXPECTED_EXPORTS = {
    "CODEGEN_CONTEXT_PATH_ENV_NAME",
    "CODEGEN_SESSION_ID_ENV_NAME",
    "CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME",
    "CodegenInstance",
    "CodegenSessionPaths",
    "CodegenSettings",
    "CodegenShutdownRequest",
    "CodegenTargetProfile",
    "FinalCodeRuntimeTargetProvider",
    "FinalCodeLaunchSpecError",
    "FinalCodeExecutionService",
    "build_python_final_code_launch_spec",
    "snapshot_python_final_code_environment",
    "snapshot_runtime_dependency_settings",
    "build_codegen_session_env",
    "build_codegen_session_paths",
    "build_codegen_shutdown_request",
    "ensure_codegen_session",
    "ensure_current_process_codegen_session",
    "get_codegen_session_from_env",
    "get_codegen_sessions_root",
    "get_codegen_settings",
    "get_codegen_shutdown_request_from_path",
    "guard_codegen_workspace_writes",
    "iter_codegen_target_candidates",
    "launch_codegen_gui",
    "list_codegen_instances",
    "open_codegen_context_task",
    "open_codegen_plugin_task",
    "open_codegen_workspace_file",
    "register_codegen_instance",
    "create_codegen_instance",
    "resolve_codegen_context_path",
    "resolve_codegen_gui_entry_command",
    "resolve_codegen_primary_target_path",
    "resolve_codegen_project_dir",
    "resolve_codegen_target_profile",
    "save_codegen_settings",
    "terminate_codegen_instances",
    "unregister_codegen_instance",
    "write_codegen_shutdown_request_file",
}

LEGACY_EXPORTS = {
    "BoundingBox",
    "CodeCleaner",
    "CodeGenerationModule",
    "CodeValidator",
    "CodegenAgent",
    "ErrorHandler",
    "GuiElement",
    "ProjectAnalyzer",
    "ProjectExporter",
    "ProjectSpec",
    "SandboxConfig",
    "SandboxedFS",
    "TemplateManager",
    "format_code_for_display",
    "get_prompt_for_project",
    "load_input_emulation_context",
    "load_project_spec",
    "load_project_spec_from_any_format",
    "prompt_templates",
    "scan_projects_directory",
    "validate_project_spec",
}


def test_codegen_package_boundary_exports_only_integration_surface():
    assert set(codegen_package.__all__) == EXPECTED_EXPORTS

    for name in EXPECTED_EXPORTS:
        assert getattr(codegen_package, name) is not None


def test_codegen_package_boundary_drops_legacy_generation_exports():
    for name in LEGACY_EXPORTS:
        assert not hasattr(codegen_package, name), name

    assert codegen_package.__version__ == "2.0.0"


def test_workspace_entry_guard_does_not_load_gui_or_agent_runtime(tmp_path):
    probe = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from ide_interaction.codegen.workspace_entry import (
    guard_codegen_workspace_writes,
    open_codegen_workspace_file,
)
import ide_interaction.codegen as public_api

assert public_api.guard_codegen_workspace_writes is guard_codegen_workspace_writes
assert public_api.open_codegen_workspace_file is open_codegen_workspace_file
with guard_codegen_workspace_writes((Path(sys.argv[2]) / "generated.py",)):
    pass

forbidden = (
    "PySide6",
    "ide_interaction.codegen.gui",
    "ide_interaction.codegen.agent_core",
    "ide_interaction.codegen.agent_runtime",
)
loaded = [
    name for name in sys.modules
    if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden)
]
assert not loaded, loaded
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe, str(Path(__file__).resolve().parents[1]), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr
