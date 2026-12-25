#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Launch the fullscreen event logger and verify a double click is recorded."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from screph_input.input_controller import click_in_area
from .event_logger_window import DEFAULT_LOG_PATH


READY_TIMEOUT_SECONDS = 10.0
START_DELAY_SECONDS = 2.0


def _wait_for_ready(process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise RuntimeError(
                f"Event logger exited before it became ready, code={process.returncode}. "
                f"stdout={output!r}"
            )
        line = process.stdout.readline() if process.stdout else ""
        if "EVENT_LOGGER_READY" in line:
            return
    raise TimeoutError("Timed out waiting for the event logger window to become ready")


def _read_log_records(log_path: Path) -> list[dict]:
    if not log_path.exists():
        raise FileNotFoundError(f"Event log was not created: {log_path}")
    records = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _primary_screen_click_area() -> tuple[int, int, int, int]:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    screen = app.primaryScreen()
    if screen is None:
        raise RuntimeError("Qt did not report a primary screen")
    geometry = screen.geometry()
    return (
        geometry.x() + geometry.width() // 2 - 12,
        geometry.y() + geometry.height() // 2 - 12,
        24,
        24,
    )


def verify_double_click(log_path: Path = DEFAULT_LOG_PATH) -> list[dict]:
    command = [
        sys.executable,
        "-m",
        "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.test_window.event_logger_window",
        "--log-path",
        str(log_path),
        "--auto-close-ms",
        "10000",
    ]
    process = subprocess.Popen(
        command,
        cwd=Path(__file__).resolve().parents[5],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        _wait_for_ready(process)
        time.sleep(START_DELAY_SECONDS)
        click_point = click_in_area(
            _primary_screen_click_area(),
            button="left",
            clicks=2,
            interval=0.12,
            pause_before=0.1,
            pause_after=0.4,
        )
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    finally:
        stderr = process.stderr.read() if process.stderr else ""
        if stderr.strip():
            print(stderr, file=sys.stderr)

    records = _read_log_records(log_path)
    press_count = sum(1 for item in records if item.get("event") == "mouse_button_press")
    release_count = sum(
        1 for item in records if item.get("event") == "mouse_button_release"
    )
    double_click_count = sum(
        1 for item in records if item.get("event") == "mouse_button_double_click"
    )
    if press_count < 2 or release_count < 2:
        raise AssertionError(
            "Double click was not fully recorded: "
            f"press={press_count}, release={release_count}, "
            f"double_click={double_click_count}, click_point={click_point}"
        )
    print(
        "DOUBLE_CLICK_VERIFIED "
        f"press={press_count} release={release_count} "
        f"double_click={double_click_count} point={click_point} log={log_path}"
    )
    return records


def main() -> int:
    verify_double_click()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
