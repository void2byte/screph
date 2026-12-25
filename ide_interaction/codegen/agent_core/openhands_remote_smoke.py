from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from llm.core.profiles import read_profile_secret

from .openhands_probe import load_openhands_runtime_primitives
from .openhands_workspace_runtime import (
    create_remote_shared_workspace,
    load_openhands_workspace_configuration,
    verify_remote_shared_workspace,
)


def run_configured_remote_workspace_smoke(
    *,
    local_workspace_root: Path,
    settings_manager: Any,
    secret_reader: Callable[[str, str], str] = read_profile_secret,
) -> dict[str, Any]:
    """Verify the configured production remote workspace without local fallback."""

    local_root = Path(local_workspace_root).expanduser().resolve()
    configuration = load_openhands_workspace_configuration(
        settings_manager=settings_manager
    )
    if configuration.mode != "remote_shared":
        raise RuntimeError(
            "Configured OpenHands workspace mode is not remote_shared."
        )
    primitives = load_openhands_runtime_primitives()
    workspace = create_remote_shared_workspace(
        primitives=primitives,
        configuration=configuration,
        secret_reader=secret_reader,
    )
    try:
        diagnostics = verify_remote_shared_workspace(
            workspace=workspace,
            local_workspace_root=local_root,
        )
    finally:
        workspace.reset_client()
    return {
        "smoke": "codegen-openhands-remote-shared",
        "runtime_ready": True,
        "remote_ready": True,
        "host": diagnostics.host,
        "working_dir": diagnostics.working_dir,
        "local_workspace_root": str(local_root),
        "shared_mount_verified": diagnostics.shared_mount_verified,
        "local_to_remote_verified": diagnostics.local_to_remote_verified,
        "remote_to_local_verified": diagnostics.remote_to_local_verified,
        "screph_tools_importable": diagnostics.screph_tools_importable,
        "server_info": dict(diagnostics.server_info),
    }


def run_configured_remote_workspace_smoke_cli(
    local_workspace_root: str | Path,
    *,
    settings_manager: Any,
) -> int:
    try:
        result = run_configured_remote_workspace_smoke(
            local_workspace_root=Path(local_workspace_root),
            settings_manager=settings_manager,
        )
    except Exception as exc:
        print(
            json.dumps(
                {
                    "smoke": "codegen-openhands-remote-shared",
                    "runtime_ready": False,
                    "remote_ready": False,
                    "error": f"{type(exc).__name__}: {exc}",
                },
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


__all__ = [
    "run_configured_remote_workspace_smoke",
    "run_configured_remote_workspace_smoke_cli",
]
