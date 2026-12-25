"""Discover, launch or connect to one exact local Screph application."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .client import ScrephClient, ClientError, run_stdio
from .connection import ConnectionError


def launch(config_dir, control_dir, *, timeout=120, agent_name=""):
    """Create a fresh exact control directory; never discover a current/latest app.

    ``agent_name`` (the agent's chat) is shown in the instance's window titles;
    without it the titles use the name its MCP client reports first.
    """
    if not 1 <= timeout <= 600:
        raise ValueError("Readiness timeout must be between 1 and 600 seconds.")
    from utils.launch_identity import agent_label

    agent_name = agent_label(agent_name)
    directory = Path(control_dir).absolute()
    if directory.exists():
        raise ValueError("Control directory must be a new exact path.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    config = Path(config_dir).absolute()
    config.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[2]
    from utils.runtime_detection import is_packaged_runtime
    entry = [sys.executable] if is_packaged_runtime(module_globals=globals()) else [sys.executable, str(project / "main.py")]
    command = [*entry, "--mode", "prod",
               "--config-dir", str(config), "--agent-control-dir", str(directory)]
    if agent_name:
        command += ["--agent-name", agent_name]
    # No visible shell and no inherited pipe can tie the launched application to
    # a caller's terminal lifetime. Logs remain in the normal runtime config.
    with (directory / "launch.log").open("wb") as log:
        process = subprocess.Popen(command, cwd=project, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + timeout
    metadata = directory / "application.json"
    while time.monotonic() < deadline:
        if metadata.is_file():
            value = json.loads(metadata.read_text(encoding="utf-8"))
            client = ScrephClient(directory / "connection.json", timeout=min(35, max(1, deadline - time.monotonic())))
            result = client.tool("screph_app_status")
            if result.get("isError"):
                raise RuntimeError("Screph control readiness was rejected.")
            current = json.loads(result["content"][0]["text"])
            if current.get("instance_id") != value["instance_id"]:
                raise RuntimeError("Screph control readiness identity changed.")
            return current
        if process.poll() is not None:
            raise RuntimeError("Screph exited before readiness; inspect the exact control directory launch.log.")
        time.sleep(.1)
    raise RuntimeError("Screph readiness timed out; process remains available in the exact control directory.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("launch")
    start.add_argument("--config-dir", required=True)
    start.add_argument("--control-dir", required=True)
    start.add_argument("--timeout", type=float, default=120)
    start.add_argument("--agent-name", default="",
                       help="The agent's chat name shown in the window titles of this instance.")
    discover = sub.add_parser("discover")
    discover.add_argument("--config-dir")
    discover.add_argument("--timeout", type=float, default=2)
    connect = sub.add_parser("connect")
    location = connect.add_mutually_exclusive_group()
    location.add_argument("--connection")
    location.add_argument("--config-dir")
    connect.add_argument("--instance-id")
    connect.add_argument("--stdio", action="store_true")
    connect.add_argument("--tool")
    connect.add_argument("--arguments", default="{}")
    connect.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    try:
        if args.command == "launch":
            output = launch(args.config_dir, args.control_dir, timeout=args.timeout,
                            agent_name=args.agent_name)
        elif args.command == "discover":
            from .discovery import discover_applications
            from utils.app_paths import get_runtime_file
            root = args.config_dir or get_runtime_file()
            output = {"instances": [item.summary() for item in
                                    discover_applications(root, timeout=args.timeout)]}
        else:
            if args.stdio and args.tool:
                parser.error("--stdio and --tool are mutually exclusive")
            if args.connection:
                if args.instance_id:
                    parser.error("--instance-id requires application discovery, not --connection")
                descriptor = Path(args.connection).absolute()
            else:
                from .discovery import ApplicationRelay, select_application
                from utils.app_paths import get_runtime_file
                root = args.config_dir or get_runtime_file()
                if args.stdio:
                    return run_stdio(ApplicationRelay(root, instance_id=args.instance_id, timeout=args.timeout))
                descriptor = select_application(root, instance_id=args.instance_id).descriptor
            client = ScrephClient(descriptor, timeout=args.timeout)
            if args.stdio:
                return run_stdio(client)
            if not args.tool:
                parser.error("connect requires --tool or --stdio")
            arguments = json.loads(args.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("Arguments must be an object.")
            output = client.tool(args.tool, arguments)
        print(json.dumps(output, ensure_ascii=True))
        return 0
    except (ValueError, RuntimeError, OSError, ConnectionError, ClientError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
