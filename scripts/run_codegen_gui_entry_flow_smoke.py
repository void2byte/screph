from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke-test standalone Screph Code GUI editor flow.")
    parser.add_argument(
        "--enable-monaco",
        action="store_true",
        help="Deprecated no-op. Monaco is now mandatory.",
    )
    parser.add_argument(
        "--autoclose-ms",
        type=int,
        default=1800,
        help="Auto-close delay for the child Codegen window.",
    )
    parser.add_argument(
        "--flow-delay-ms",
        type=int,
        default=250,
        help="Delay before the in-window flow smoke runs.",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=30000,
        help="Process timeout in milliseconds.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    env = dict(os.environ)
    env["SCREPH_CODEGEN_SMOKE_AUTOCLOSE_MS"] = str(max(0, int(args.autoclose_ms)))
    env["SCREPH_CODEGEN_FLOW_SMOKE_STDOUT"] = "1"
    env["SCREPH_CODEGEN_FLOW_SMOKE_DELAY_MS"] = str(max(0, int(args.flow_delay_ms)))
    env.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    chromium_flags = str(env.get("QTWEBENGINE_CHROMIUM_FLAGS", "") or "").strip()
    if "--no-sandbox" not in chromium_flags:
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = (
            (chromium_flags + " --no-sandbox").strip() if chromium_flags else "--no-sandbox"
        )

    command = [sys.executable, "-m", "ide_interaction.codegen.gui_entry"]
    completed = None
    stdout = ""
    stderr = ""
    try:
        completed = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=max(1, int(args.timeout_ms)) / 1000.0,
            encoding="utf-8",
            errors="replace",
        )
        stdout = str(completed.stdout or "").strip()
        stderr = str(completed.stderr or "").strip()
    except subprocess.TimeoutExpired as exc:
        stdout = str(exc.stdout or "").strip()
        stderr = str(exc.stderr or "").strip()
    if stdout:
        print(stdout)
    if stderr:
        print(stderr, file=sys.stderr)

    diagnostics = _parse_last_json_line(stdout)
    if completed is None:
        if diagnostics.get("editor_type") == "MonacoEditorWidget":
            return _validate_flow_payload(diagnostics)
        raise subprocess.TimeoutExpired(command, max(1, int(args.timeout_ms)) / 1000.0)
    if completed.returncode != 0:
        return int(completed.returncode)
    return _validate_flow_payload(diagnostics)


def _validate_flow_payload(diagnostics: dict[str, object]) -> int:
    if diagnostics.get("editor_type") != "MonacoEditorWidget":
        return 2
    if diagnostics.get("saved_file_matches") is not True:
        return 3
    if diagnostics.get("dirty") is not False:
        return 4
    if diagnostics.get("selected_text") != "print":
        return 5
    if diagnostics.get("current_text") != "print('window changed')\n":
        return 6
    if diagnostics.get("flow_error_type"):
        return 7
    return 0


def _parse_last_json_line(stdout: str) -> dict[str, object]:
    for line in reversed([item.strip() for item in str(stdout or "").splitlines()]):
        if not line:
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload
    return {}


if __name__ == "__main__":
    raise SystemExit(main())
