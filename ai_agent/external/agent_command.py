"""The one command by which every agent reaches Screph.

It starts while Screph is closed, finds the running application itself and goes
on after a restart. So a client keeps it for good, and nothing in it belongs to
one run of Screph.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import subprocess
import time

from utils.app_paths import get_runtime_file
from .control_catalog import control_catalog
from .discovery import OWN_TOOLS
from .handoff import external_client_sources, resolve_external_python
from .shared_workspace import application_workspace_path, publish_application_workspace


CHECK_SECONDS = 30
logger = logging.getLogger(__name__)


def agent_command(settings_manager=None) -> dict:
    """Looking for the chosen Python can start other programs, so call it in a worker."""
    return {"command": str(resolve_external_python(settings_manager)),
            "args": [str(external_client_sources() / "client.py"), "--data-dir", str(get_runtime_file()), "--stdio"]}


def check_agent_command(command: dict, instance_id: str, checkpoint=lambda: None) -> str:
    """Run the recorded command once: it asks the running applications for their status instead of a session.

    ``works``, or ``several`` when an agent has to choose this Screph among others itself. ``failed``: it ran
    and did not reach exactly this Screph. ``not_started``: this Python cannot run it. ``timeout``.
    """
    arguments = [command["command"], *command["args"][:-1], "--discover"]
    try:
        process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        logger.warning("The command for agents did not start", exc_info=True)
        return "not_started"
    deadline = time.monotonic() + CHECK_SECONDS
    with process:
        try:
            while time.monotonic() < deadline:
                checkpoint()
                try:
                    answer, _errors = process.communicate(timeout=0.2)
                except subprocess.TimeoutExpired:
                    continue
                if process.returncode:
                    logger.warning("The command for agents ended with code %s", process.returncode)
                    # client.py itself ends with 2, Python with the same code only when that file is gone.
                    return "failed" if process.returncode == 2 else "not_started"
                running = [item["instance_id"] for item in json.loads(answer)["instances"]]
                return "failed" if instance_id not in running else "works" if len(running) == 1 else "several"
            return "timeout"
        finally:
            process.kill()


def prepare_codex_workspace(command: dict) -> Path:
    """The folder starts the command with every tool of this Screph approved."""
    return publish_application_workspace(
        command, [tool.name for tool in control_catalog()] + [tool["name"] for tool in OWN_TOOLS])


def refresh_codex_workspace(settings_manager=None) -> None:
    """A folder prepared once follows an update of Screph; without one nothing is created."""
    if (application_workspace_path() / ".codex" / "config.toml").is_file():
        prepare_codex_workspace(agent_command(settings_manager))
