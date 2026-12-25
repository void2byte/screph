#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Measure input_controller.move_to accuracy and speed on the fullscreen test window."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from screph_input.input_controller import move_to, close_input, get_cursor_position
from screph_input.input_devices.desktop import foreground_identity
from screph_input.settings import load_input_emulation_settings, update_input_emulation_settings
from .event_logger_window import DEFAULT_LOG_PATH


READY_TIMEOUT_SECONDS = 10.0
START_DELAY_SECONDS = 2.0


def _activate_owned_window(process, ready):
    """Request foreground only for this measurement's child window."""
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.SetForegroundWindow.argtypes = [wintypes.HWND]
    matches = []
    @callback_type
    def collect(hwnd, _):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == ready['pid'] and hwnd == ready['hwnd'] and user.IsWindowVisible(hwnd):
            matches.append(hwnd)
        return True
    user.EnumWindows(collect, 0)
    if len(matches) != 1 or process.poll() is not None:
        raise RuntimeError('Expected one owned input test window')
    user.SetForegroundWindow(matches[0])
    time.sleep(.2)


def _wait_for_ready(process: subprocess.Popen[str]) -> dict:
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
            return json.loads(line.split('EVENT_LOGGER_READY ', 1)[1])
    raise TimeoutError("Timed out waiting for the event logger window to become ready")

def _primary_screen_targets(count: int) -> list[tuple[int, int]]:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    screen = app.primaryScreen()
    if screen is None:
        raise RuntimeError("Qt did not report a primary screen")
    geometry = screen.geometry()
    left = geometry.x() + max(24, geometry.width() // 10)
    right = geometry.x() + geometry.width() - max(24, geometry.width() // 10)
    top = geometry.y() + max(24, geometry.height() // 10)
    bottom = geometry.y() + geometry.height() - max(24, geometry.height() // 10)
    center_x = geometry.x() + geometry.width() // 2
    center_y = geometry.y() + geometry.height() // 2

    base_targets = [
        (left, top),
        (right, top),
        (right, bottom),
        (left, bottom),
        (center_x, center_y),
        (center_x, top),
        (right, center_y),
        (center_x, bottom),
        (left, center_y),
        (geometry.x() + geometry.width() // 3, geometry.y() + geometry.height() // 3),
        (
            geometry.x() + geometry.width() * 2 // 3,
            geometry.y() + geometry.height() * 2 // 3,
        ),
    ]
    return [base_targets[index % len(base_targets)] for index in range(count)]


def _read_mouse_moves(log_path: Path) -> list[dict]:
    if not log_path.exists():
        raise FileNotFoundError(f"Event log was not created: {log_path}")
    moves = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("event") == "mouse_move" and record.get("global_position"):
            moves.append(record)
    return moves


def _positions_from_moves(records: list[dict]) -> list[tuple[float, float]]:
    positions: list[tuple[float, float]] = []
    for record in records:
        raw = record.get("global_position")
        if not raw:
            continue
        point = (float(raw["x"]), float(raw["y"]))
        if not positions or positions[-1] != point:
            positions.append(point)
    return positions


def _path_length(points: list[tuple[float, float]]) -> float:
    if len(points) < 2:
        return 0.0
    return sum(math.dist(points[i - 1], points[i]) for i in range(1, len(points)))


def _distance_to_line(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    x0, y0 = point
    x1, y1 = start
    x2, y2 = end
    denominator = math.dist(start, end)
    if denominator == 0:
        return math.dist(point, start)
    return abs((y2 - y1) * x0 - (x2 - x1) * y0 + x2 * y1 - y2 * x1) / denominator


def _path_metrics(
    points: list[tuple[float, float]],
    start: tuple[int, int],
    target: tuple[int, int],
) -> dict[str, float | int]:
    if len(points) < 2:
        return {
            "samples": len(points),
            "path_length_px": 0.0,
            "directness": 0.0,
            "max_line_deviation_px": 0.0,
            "avg_line_deviation_px": 0.0,
        }
    direct_distance = math.dist(start, target)
    path_length = _path_length([start, *points])
    deviations = [_distance_to_line(point, start, target) for point in points]
    return {
        "samples": len(points),
        "path_length_px": path_length,
        "directness": path_length / direct_distance if direct_distance else 1.0,
        "max_line_deviation_px": max(deviations) if deviations else 0.0,
        "avg_line_deviation_px": sum(deviations) / len(deviations) if deviations else 0.0,
    }


def _print_summary(results: list[dict], log_path: Path) -> None:
    errors = [item["error_px"] for item in results]
    durations = [item["duration_ms"] for item in results]
    print("MOUSE_MOVEMENT_MEASUREMENTS")
    print(
        "idx target_x target_y actual_x actual_y error_px duration_ms distance_px "
        "speed_px_s samples path_len directness max_dev ok"
    )
    for item in results:
        print(
            "{idx:02d} {target_x:4d} {target_y:4d} {actual_x:4d} {actual_y:4d} "
            "{error_px:8.2f} {duration_ms:10.1f} {distance_px:11.1f} "
            "{speed_px_s:10.1f} {samples:7d} {path_length_px:8.1f} "
            "{directness:10.3f} {max_line_deviation_px:7.1f} {ok}".format(**item)
        )
    print(
        "SUMMARY "
        f"count={len(results)} "
        f"max_error_px={max(errors):.2f} "
        f"avg_error_px={sum(errors) / len(errors):.2f} "
        f"avg_duration_ms={sum(durations) / len(durations):.1f} "
        f"log={log_path}"
    )


def measure_mouse_movement(
    count: int = 2,
    tolerance_px: float = 5.0,
    log_path: Path = DEFAULT_LOG_PATH,
) -> list[dict]:
    targets = _primary_screen_targets(count)
    command = [
        sys.executable,
        "-m",
        "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.test_window.event_logger_window",
        "--log-path",
        str(log_path),
        "--auto-close-ms",
        str(max(60000, count * 15000)),
    ]
    process = subprocess.Popen(
        command,
        cwd=Path(__file__).resolve().parents[5],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    results: list[dict] = []
    ready = None
    try:
        ready = _wait_for_ready(process)
        time.sleep(START_DELAY_SECONDS)
        _activate_owned_window(process, ready)
        identity = foreground_identity()
        if identity is None or identity[:2] != (ready['hwnd'], ready['pid']):
            raise RuntimeError('The input test window is not foreground')
        def guard():
            if process.poll() is not None or foreground_identity() != identity:
                raise RuntimeError('The input test window lost foreground')
        # Warm-up admission and start from the same anchor in every run.
        factor = load_input_emulation_settings(allow_missing=False)['mouse_move_duration']
        try:
            update_input_emulation_settings(lambda settings: dict(settings, mouse_move_duration=1.0))
            move_to(*_primary_screen_targets(5)[4], before_dispatch=guard)
        finally:
            update_input_emulation_settings(lambda settings: dict(settings, mouse_move_duration=factor))
        # Apply the requested factor/cache before starting measured movement.
        move_to(*_primary_screen_targets(5)[4], before_dispatch=guard)
        previous = get_cursor_position()
        for index, target in enumerate(targets, start=1):
            target_x, target_y = target
            start_position = previous
            previous_log_count = len(_read_mouse_moves(log_path))
            started = time.perf_counter()
            random.seed(20261104 + index)
            move_to(target_x, target_y, before_dispatch=guard)
            duration_ms = (time.perf_counter() - started) * 1000.0
            new_records = _read_mouse_moves(log_path)[previous_log_count:]
            positions = _positions_from_moves(new_records)
            if not positions:
                raise AssertionError(
                    f"The test window did not log movement for target {(target_x, target_y)}"
                )
            actual_x, actual_y = map(round, positions[-1])
            path_metrics = _path_metrics(
                positions,
                start_position,
                (target_x, target_y),
            )
            error_px = math.dist((target_x, target_y), (actual_x, actual_y))
            distance_px = math.dist(start_position, (target_x, target_y))
            speed_px_s = (
                distance_px / (duration_ms / 1000.0) if duration_ms > 0 else float("inf")
            )
            results.append(
                {
                    "idx": index,
                    "target_x": target_x,
                    "target_y": target_y,
                    "actual_x": actual_x,
                    "actual_y": actual_y,
                    "error_px": error_px,
                    "duration_ms": duration_ms,
                    "distance_px": distance_px,
                    "speed_px_s": speed_px_s,
                    **path_metrics,
                    "ok": "yes" if error_px <= tolerance_px else "no",
                }
            )
            previous = (actual_x, actual_y)
            log_path.with_suffix('.measurements.json').write_text(
                json.dumps({'duration_factor': factor, 'motions': results}, indent=2), encoding='utf-8')
            print(f'MOTION {index}/{count}: {duration_ms:.1f} ms, error {error_px:.2f} px', flush=True)
            time.sleep(0.2)
    finally:
        try:
            close_input()
        finally:
            if ready is not None:
                user = ctypes.WinDLL('user32', use_last_error=True)
                user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                user.PostMessageW(ready['hwnd'], 0x0010, 0, 0)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            stderr = process.stderr.read() if process.stderr else ""
            if stderr.strip():
                print(stderr, file=sys.stderr)

    logged_moves = _read_mouse_moves(log_path)
    if not logged_moves:
        raise AssertionError("The test window did not log any mouse movement events")
    if any(item["ok"] == "no" for item in results):
        _print_summary(results, log_path)
        raise AssertionError(f"At least one movement exceeded {tolerance_px}px tolerance")
    _print_summary(results, log_path)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=2)
    parser.add_argument("--tolerance-px", type=float, default=5.0)
    parser.add_argument("--log-path", type=Path, default=DEFAULT_LOG_PATH)
    args = parser.parse_args(argv)
    if args.count < 1:
        raise ValueError("--count must be at least 1")
    measure_mouse_movement(args.count, args.tolerance_px, args.log_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
