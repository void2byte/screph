"""One source/packaged entry point and backend mode for desktop URI handlers."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys

from utils.runtime_detection import is_packaged_runtime


@dataclass(frozen=True)
class OAuthLaunchSpec:
    executable: str
    source_main: Path | None
    mode: str


def resolve_oauth_launch(*, module_globals) -> OAuthLaunchSpec:
    packaged = is_packaged_runtime(module_globals=module_globals)
    selected_mode = os.environ.get("SCREPH_MODE", "").strip().lower()
    mode = {"development": "dev", "production": "prod"}.get(
        selected_mode, selected_mode or ("prod" if packaged else "dev"),
    )
    if mode not in {"dev", "prod"}:
        raise ValueError("oauth_handler_invalid_mode")
    return OAuthLaunchSpec(sys.executable,
                           None if packaged else Path(__file__).resolve().parent.parent / "main.py",
                           mode)


def windows_oauth_command(spec: OAuthLaunchSpec) -> str:
    arguments = [spec.executable]
    if spec.source_main is not None:
        arguments.append(str(spec.source_main))
    if spec.mode not in {"dev", "prod"} or any(
            not value or '"' in value or any(ord(character) < 32 for character in value)
            for value in arguments):
        raise ValueError("oauth_handler_invalid_command")
    arguments.extend(("--mode", spec.mode, "--oauth-callback"))
    return subprocess.list2cmdline(arguments) + ' "%1"'
