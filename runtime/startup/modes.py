"""What the program does without its main window: servers, workers, installer and build commands."""

import os
from pathlib import Path
import sys

from runtime.startup import packaged_checks
from utils.dev_server_launcher import start_dev_server_if_needed
from utils.runtime_mode import setup_environment_mode

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Ending such a process, also by force, does not mean that a received change broke the start.
_WITHOUT_MAIN_WINDOW = (
    "application_demo_helper", "application_test_lab", "codegen_gui", "codegen_python_lsp",
    "codegen_remote_workspace_smoke", "codegen_terminal_worker", "oauth_callback", "packaged_app_contract_smoke",
    "packaged_codegen_lsp_smoke", "packaged_codegen_openhands_smoke", "packaged_linux_native_smoke",
    "packaged_llm_smoke", "packaged_runtime_import_smoke", "pro_agent", "runtime_dependencies", "server_only",
)


def is_without_main_window(args) -> bool:
    return any(getattr(args, name, None) for name in _WITHOUT_MAIN_WINDOW)


def is_automation_manager_command(extra_args: list[str]) -> bool:
    """A project of the automation manager is started by the path of its script."""
    if not extra_args:
        return False
    script = Path(extra_args[0])
    return (
        script.name in {"main.py", "manager.py"}
        and "automation_manager" in script.parts
        and script.exists()
    )


def run_pro_agent_server() -> int:
    from ide_interaction.codegen.pro_agent_server import main as pro_agent_main

    return int(pro_agent_main())


def run_codegen_gui() -> int:
    from ide_interaction.codegen.gui_entry import main as codegen_gui_main

    return int(codegen_gui_main())


def run_codegen_python_lsp() -> int:
    from ide_interaction.codegen.language_server_entry import main as lsp_main

    return int(lsp_main())


def run_codegen_remote_workspace_smoke(workspace_root: str) -> int:
    from settings_modules.settings_manager import SettingsManager
    from ide_interaction.codegen.agent_core.openhands_remote_smoke import (
        run_configured_remote_workspace_smoke_cli,
    )

    return int(run_configured_remote_workspace_smoke_cli(
        workspace_root, settings_manager=SettingsManager.instance()
    ))


def run_automation_manager(command: list[str]) -> int:
    sys.argv = [str(Path(command[0])), *command[1:]]
    from automation_runtime.manager_gui.automation_manager.main import main as am_main

    am_main()
    return 0


def run_server_only(args) -> int:
    if args.mode != "dev":
        print("ERROR: --server-only can only be used with --mode dev")
        return 1

    print("Starting development server only...")
    # Configure the mode without starting the server: it is started below, and its result is returned.
    setup_environment_mode(args.mode, start_server=False)
    return 0 if start_dev_server_if_needed() else 1


def _requested(args, name: str):
    return getattr(args, name, None)


def run_without_main_window(args, extra_args: list[str], *, test_session: bool) -> int | None:
    """Run the requested mode and return its exit code; ``None`` asks for a window.

    The order matters: some modes must run before the data folder, the budget of a test
    session or the model caches are prepared.
    """
    if _requested(args, "application_demo_helper"):
        from application_test_lab.runtime_commands import run_helper

        return run_helper(args.application_demo_helper, args.application_demo_arguments) or 0
    if args.config_dir:
        os.environ["SCREPH_CONFIG_DIR"] = args.config_dir
    if _requested(args, "packaged_linux_native_smoke"):
        from runtime.linux_native_smoke import main as linux_native_smoke_main

        return linux_native_smoke_main() or 0
    if test_session:
        from application_test_lab.model_budget import install_test_model_budget

        install_test_model_budget()
        from application_test_lab.model_access import initialize_model_access

        initialize_model_access()
    if _requested(args, "application_test_lab"):
        from application_test_lab.window import run_application_test_lab

        return run_application_test_lab(project_root=PROJECT_ROOT) or 0

    from utils.ml_cache_environment import configure_managed_ml_cache_environment

    configure_managed_ml_cache_environment()
    if _requested(args, "runtime_dependencies"):
        from runtime.dependencies.cli import run_from_main_args

        return run_from_main_args(args) or 0
    if extra_args:
        return run_automation_manager(extra_args)
    if _requested(args, "pro_agent"):
        return run_pro_agent_server()
    if _requested(args, "codegen_python_lsp"):
        return run_codegen_python_lsp()
    if _requested(args, "codegen_terminal_worker"):
        from ide_interaction.codegen.terminal.worker import main as terminal_worker_main

        return terminal_worker_main(args.codegen_terminal_worker) or 0
    if _requested(args, "codegen_remote_workspace_smoke"):
        return run_codegen_remote_workspace_smoke(args.codegen_remote_workspace_smoke)
    if _requested(args, "packaged_llm_smoke"):
        return packaged_checks.run_packaged_llm_smoke()
    if _requested(args, "packaged_app_contract_smoke"):
        return packaged_checks.run_packaged_app_contract_smoke()
    if _requested(args, "packaged_runtime_import_smoke"):
        return packaged_checks.run_packaged_runtime_import_smoke(
            getattr(args, "packaged_runtime_import_manifest", None)
        )
    if _requested(args, "packaged_codegen_openhands_smoke"):
        return packaged_checks.run_packaged_codegen_openhands_smoke()
    if _requested(args, "packaged_codegen_lsp_smoke"):
        return packaged_checks.run_packaged_codegen_lsp_smoke()
    if args.server_only:
        return run_server_only(args)
    return None
