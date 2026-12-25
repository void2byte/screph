#!/usr/bin/env python3
"""Prepare and inspect the Linux/macOS source environment.

This entry point deliberately does not build a native application bundle.
"""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    # `python scripts/portable_source.py` otherwise searches scripts/, not the checkout.
    sys.path.insert(0, str(ROOT))
# Exact versions with the SHA-256 of every file. See requirements/README.md.
TOOLS_LOCK = "requirements/locks/packaging_tools.lock.txt"
PACKAGES_LOCK = "requirements/locks/portable.lock.txt"
SUPPORTED_PLATFORMS = {"linux": "Linux", "macos": "Darwin"}
PROBE_MODULES = (
    "PySide6.QtWidgets",
    "numpy",
    "PIL.Image",
    "cv2",
    "jsonschema",
    "networkx",
    "mss",
    "psutil",
    "schemas.project_validation",
    "project_core",
    "screen_selector.selector.domain.graph",
    "gui.app",
)


def host_platform() -> str:
    for name, system in SUPPORTED_PLATFORMS.items():
        if platform.system() == system:
            return name
    raise ValueError(
        f"Unsupported host {platform.system()!r}; source setup supports Linux and macOS. "
        "The existing Windows setup uses setup.cmd."
    )


def source_plan(
    target: str, *, python: str = "python3.12", venv: Path | None = None
) -> dict[str, object]:
    if target not in SUPPORTED_PLATFORMS:
        raise ValueError(f"Unsupported target {target!r}; choose linux or macos")
    venv = venv or Path(".venv-portable")
    venv_python = venv / "bin" / "python"
    # pip chooses nothing itself: it refuses a package that is not listed or has another hash.
    # Without isolation a listed source archive is built with the locked setuptools; otherwise
    # pip would download an unchecked one for the build.
    install = [venv_python.as_posix(), "-m", "pip", "install", "--require-hashes", "--no-deps",
               "--only-binary", ":all:", "--no-build-isolation", "-r"]
    return {
        "target": target,
        "scope": "source environment for files, annotation, and basic CV",
        "requirements": PACKAGES_LOCK,
        "venv": venv.as_posix(),
        "commands": [
            [python, "-m", "venv", venv.as_posix()],
            [*install, TOOLS_LOCK],
            [*install, PACKAGES_LOCK],
            [venv_python.as_posix(), "scripts/portable_source.py", "preflight"],
            [venv_python.as_posix(), "main.py", "--mode", "prod"],
        ],
        "check_copy": [venv_python.as_posix(), "-m", "runtime.program_changes", "check"],
        "native_bundle": False,
    }


def check_host() -> str:
    target = host_platform()
    if sys.version_info[:2] != (3, 12):
        raise ValueError("The portable source profile currently requires Python 3.12")
    if target == "macos" and platform.machine() == "x86_64":
        # cryptography has no wheel for them since version 50, and nothing is built from source here.
        raise ValueError("The portable source profile does not support Macs with an Intel processor")
    for name in (TOOLS_LOCK, PACKAGES_LOCK):
        if not (ROOT / name).is_file():
            raise ValueError(f"Missing list of packages: {name}")
    return target


def validate_venv_target(venv: Path) -> None:
    target = (ROOT / venv).resolve()
    if target == ROOT or target in ROOT.parents:
        raise ValueError(f"Refusing to use repository root or its parent as a venv: {target}")
    if not target.exists():
        return
    config = target / "pyvenv.cfg"
    interpreter = target / "bin" / "python"
    if not target.is_dir() or not config.is_file() or not interpreter.is_file():
        raise ValueError(f"Existing path is not a Linux/macOS virtual environment: {target}")
    version_line = next(
        (line for line in config.read_text("utf-8").splitlines() if line.lower().startswith("version =")),
        "",
    )
    if not version_line.partition("=")[2].strip().startswith("3.12."):
        raise ValueError(f"Existing virtual environment does not use Python 3.12: {target}")


def preflight() -> dict[str, object]:
    target = check_host()
    failures: dict[str, str] = {}
    for module in PROBE_MODULES:
        try:
            importlib.import_module(module)
        except Exception as exc:
            failures[module] = f"{type(exc).__name__}: {exc}"
    return {
        "target": target,
        "python": sys.executable,
        "requirements": PACKAGES_LOCK,
        "probed": list(PROBE_MODULES),
        "failures": failures,
        "ok": not failures,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    plan = subcommands.add_parser("plan", help="Print source setup commands as JSON")
    plan.add_argument("--target", choices=sorted(SUPPORTED_PLATFORMS))
    plan.add_argument("--venv", type=Path)
    setup = subcommands.add_parser("setup", help="Create a venv and install source dependencies")
    setup.add_argument("--venv", type=Path)
    setup.add_argument("--dry-run", action="store_true")
    subcommands.add_parser("preflight", help="Check source environment imports")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "plan":
            target = args.target or host_platform()
            result = source_plan(target, venv=args.venv)
        elif args.command == "setup":
            target = check_host()
            venv = args.venv or Path(".venv-portable")
            validate_venv_target(venv)
            result = source_plan(target, python=sys.executable, venv=venv)
            if not args.dry_run:
                for command in result["commands"][:3]:
                    subprocess.run(command, cwd=ROOT, check=True)
        else:
            result = preflight()
            print(json.dumps(result, indent=2))
            return 0 if result["ok"] else 1
    except (ValueError, subprocess.CalledProcessError) as exc:
        print(f"portable source: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
