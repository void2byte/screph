"""Version-qualified Codex configuration; consumer permissions are per thread."""

from __future__ import annotations

import json
import os
from pathlib import Path

from screph_process.platform_support import current_platform


BASE_CONFIG = {
    "forced_login_method": "chatgpt",
    "cli_auth_credentials_store": "keyring",
    "model_provider": "openai",
    "web_search": "disabled",
    "project_doc_max_bytes": 0,
    "history.persistence": "none",
    "analytics.enabled": False,
    "tools.update_plan.enabled": False,
    # Model-selected Code Mode uses a process-scoped host. A thread override
    # cannot start it after launch; disabling it makes modern models' exec
    # calls fail even when that thread's application tools are available.
    # The host only orchestrates the thread's tools; permissions remain below.
    "features.code_mode_host": True,
    **{f"features.{name}": False for name in (
        "shell_tool", "unified_exec", "apply_patch_freeform", "code_mode",
        "apps", "plugins", "hooks", "multi_agent", "multi_agent_v2", "computer_use", "browser_use",
        "image_generation", "view_image", "memories", "goals", "skill_search", "remote_plugin",
        "skill_mcp_dependency_install", "tool_suggest", "workspace_dependencies", "shell_snapshot",
        "realtime_conversation",
    )},
    "features.skip_host_skill_discovery": True,
}


def base_launch_config() -> dict:
    config = dict(BASE_CONFIG)
    if current_platform() == "windows":
        config["windows.sandbox"] = "elevated"
    elif current_platform() == "linux":
        # Inherited profiles must not select the legacy Linux sandbox path.
        # Process containment remains separate from native FS/network policy.
        config["features.use_legacy_landlock"] = False
    return config


def thread_policy(role: str) -> dict:
    if role not in {"agent", "coding", "codegen", "inference", "voice"}:
        raise ValueError("Unknown Codex conversation role")
    # Restate the restrictive baseline on resume as well: runtime defaults or
    # another conversation must not expand this consumer's authority.
    config = {key: value for key, value in base_launch_config().items()
              if key.startswith(("features.", "tools.", "web_search", "project_doc_"))}
    if role in {"agent", "coding", "codegen"}:
        config["model_reasoning_effort"] = "low"
    if role == "coding":
        config.update({"features.shell_tool": True, "features.unified_exec": True,
                       "features.apply_patch_freeform": True, "project_doc_max_bytes": 32768,
                       "tools.update_plan.enabled": True})
    if role == "voice":
        config["features.realtime_conversation"] = True
    return config


def child_environment(home: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("CODEX_", "OPENAI_", "CHATGPT_", "OPENCODEX_", "SCREPH_OPENCODEX_"))}
    env["CODEX_HOME"] = str(home)
    return env


def account_launch_config(*, inherit_user_config: bool = False) -> dict:
    config = base_launch_config()
    if inherit_user_config:
        # Let Codex read the user's credential-store and history preferences.
        # These overrides are process-local; config.toml is never rewritten.
        config.pop("cli_auth_credentials_store")
        config.pop("history.persistence")
    return config


def profile_reading_config() -> dict:
    """For a short look into the person's own profile, without the account and without a conversation.

    No ``forced_login_method`` here: Codex signs a profile with another kind of sign-in out because of it.
    """
    return {"analytics.enabled": False, **{f"features.{name}": False for name in (
        "plugins", "remote_plugin", "apps", "hooks", "shell_snapshot")}}


def launch_command(executable: str, config: dict | None = None) -> list[str]:
    command = [executable, "app-server", "--listen", "stdio://"]
    for key, value in (base_launch_config() if config is None else config).items():
        # Launch overrides are scalar TOML values. Nested provider/MCP objects
        # belong to the JSON thread config, never JSON masquerading as TOML.
        if isinstance(value, dict):
            raise ValueError("Codex launch overrides must be scalar values")
        command.extend(["-c", f"{key}={json.dumps(value, ensure_ascii=False)}"])
    return command
