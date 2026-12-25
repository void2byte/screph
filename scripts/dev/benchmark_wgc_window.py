"""Measure fresh WGC window requests against one explicitly chosen opaque window.

Run from the checkout being measured. No frames, titles or native IDs are saved.
A second, benchmark-only mapping counts actual copies in the isolated worker.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import mmap
import os
from pathlib import Path
import struct
import sys
import time
import uuid


# Number of mapped copies, number of surfaces and total time in _read_texture.
_STATS = struct.Struct("=QQQ")


def _worker(name):
    from screph_capture import win32_capture_native as native, win32_window_worker

    with mmap.mmap(-1, _STATS.size, tagname=name) as stats:
        copy_rows = native.copy_mapped_rows_into
        read = native.NativeWin32._read_texture

        def counted(*args):
            copy_rows(*args)
            copies, surfaces, elapsed = _STATS.unpack(stats)
            _STATS.pack_into(stats, 0, copies + 1, surfaces, elapsed)

        def timed(*args, **kwargs):
            start = time.perf_counter_ns()
            try:
                return read(*args, **kwargs)
            finally:
                duration = time.perf_counter_ns() - start
                copies, surfaces, elapsed = _STATS.unpack(stats)
                _STATS.pack_into(stats, 0, copies, surfaces + 1, elapsed + duration)

        native.copy_mapped_rows_into = counted
        native.NativeWin32._read_texture = timed
        return win32_window_worker.main()


def _result(ticket):
    result = ticket.wait(12)
    if result is None or not result.ok:
        raise RuntimeError(result.error_code if result else "ticket timeout")
    return result.value


def _measure(session, args, stats):
    import numpy as np

    _result(session.open(timeout=10))
    windows = _result(session.enumerate_windows(timeout=10))
    window, = (w for w in windows if w.process_id == args.pid and w.class_name == args.class_name)
    _result(session.select(window.reference))
    size = window.rect.width, window.rect.height
    last = 0
    modes = ("warm", "restart") if args.mode == "both" else (args.mode,)
    for mode in modes:
        elapsed, readback = [], []
        counts = Counter()
        for i in range(-args.warmup, args.frames):
            if mode == "restart":
                _result(session.suspend_capture())
            _STATS.pack_into(stats, 0, 0, 0, 0)
            start = time.perf_counter_ns()
            boundary = max(last, start)  # A slightly leading QPC stamp must not admit cache hits.
            result = session.capture(after_ns=boundary, frame_wait=.5, timeout=3).wait(4)
            end = time.perf_counter_ns()
            if result is None or (not result.ok and (result.error_kind != "pending" or result.terminal)):
                raise RuntimeError(result.error_code if result else "capture timeout")
            copies, surfaces, read_ns = _STATS.unpack(stats)
            if i >= 0:
                counts["recopies"] += max(0, copies - surfaces)
                counts["new_surfaces"] += max(0, surfaces - 1)
                counts["retried_requests"] += copies > 1
            if not result.ok:
                if i >= 0:
                    counts[result.error_code] += 1
                continue
            packet = result.value.packet
            if (packet.width, packet.height) != size or packet.captured_at_ns <= boundary or not copies:
                raise RuntimeError("geometry, freshness or readback mismatch")
            last = packet.captured_at_ns
            if i < 0:
                continue
            elapsed.append(end - start)
            readback.append(read_ns)
            # Independent of the native detector. Include *any* fully zero row
            # and report non-opaque frames separately (e.g. rounded corners).
            words = np.frombuffer(packet.pixels, "<u4").reshape(packet.height, -1)[:, :packet.width]
            counts["zero_rows"] += int((words.max(axis=1) == 0).any())
            counts["nonopaque"] += int(words.min() < 0xff000000)
        if not elapsed:
            raise RuntimeError(f"No completed requests: {counts}")
        print(json.dumps(dict(mode=mode, size=size,
                              requests=args.frames, delivered=len(elapsed), **counts,
                              mean_ms=round(np.mean(elapsed) / 1e6, 3),
                              p50_ms=round(np.percentile(elapsed, 50) / 1e6, 3),
                              p95_ms=round(np.percentile(elapsed, 95) / 1e6, 3),
                              readback_p95_ms=round(np.percentile(readback, 95) / 1e6, 3))), flush=True)


def _with_fixture(args):
    """Pump a non-activating GDI window behind the user's windows."""
    from concurrent.futures import ThreadPoolExecutor

    import win32api
    import win32con as flags
    import win32gui as gui

    tick = 0

    def paint(hwnd, msg, wparam, lparam):
        if msg != flags.WM_PAINT:
            return gui.DefWindowProc(hwnd, msg, wparam, lparam)
        dc, info = gui.BeginPaint(hwnd)
        try:
            brush = gui.CreateSolidBrush(0 if tick % 17 == 0 else 0x302018 + tick % 16)
            try:
                gui.FillRect(dc, gui.GetClientRect(hwnd), brush)
            finally:
                gui.DeleteObject(brush)
        finally:
            gui.EndPaint(hwnd, info)
        return 0

    wc = gui.WNDCLASS()
    wc.hInstance = win32api.GetModuleHandle(None)
    wc.lpszClassName = "ScrephWgcBenchmarkWindow"
    wc.lpfnWndProc = paint
    gui.RegisterClass(wc)
    try:
        hwnd = gui.CreateWindowEx(0x08000000 | flags.WS_EX_TOOLWINDOW, wc.lpszClassName,
                                  "WGC test", flags.WS_POPUP, 0, 0, 1920, 1040, 0, 0, wc.hInstance, None)
        try:
            gui.SetWindowPos(hwnd, flags.HWND_BOTTOM, 0, 0, 1920, 1040, flags.SWP_NOACTIVATE | flags.SWP_SHOWWINDOW)
            args.pid, args.class_name = os.getpid(), wc.lpszClassName
            with ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(_run, args)
                while not result.done():
                    tick += 1
                    gui.InvalidateRect(hwnd, None, False)
                    gui.UpdateWindow(hwnd)
                    gui.PumpWaitingMessages()
                    time.sleep(.015)
                result.result()
        finally:
            gui.DestroyWindow(hwnd)
    finally:
        gui.UnregisterClass(wc.lpszClassName, wc.hInstance)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pid", type=int)
    target.add_argument("--fixture", action="store_true", help="Create an owned animated window (pywin32).")
    parser.add_argument("--class-name")
    parser.add_argument("--frames", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--mode", choices=("warm", "restart", "both"), default="both")
    args = parser.parse_args()
    if args.frames < 1 or args.warmup < 0:
        parser.error("Use positive --frames and nonnegative --warmup.")
    if args.fixture:
        if args.class_name:
            parser.error("--class-name is only valid with --pid.")
        return _with_fixture(args)
    if not args.class_name or args.pid <= 0:
        parser.error("Supply both a positive --pid and --class-name.")
    _run(args)


def _run(args):
    from screph_capture import create_window_capture_session
    from screph_capture.win32_window_provider import Win32WindowProvider

    name = "wgc-benchmark-" + uuid.uuid4().hex

    def command():
        return [sys.executable, "-u", str(Path(__file__).resolve()), "--worker", name]

    with mmap.mmap(-1, _STATS.size, tagname=name) as stats:
        session = create_window_capture_session(
            provider_factory=lambda: Win32WindowProvider(command_factory=command))
        try:
            _measure(session, args, stats)
        finally:
            session.request_close()
            deadline = time.monotonic() + 5
            while session.snapshot()["thread_alive"] and time.monotonic() < deadline:
                time.sleep(.01)
            if not session.snapshot()["cleanup_complete"]:
                raise RuntimeError("Worker cleanup incomplete")


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    if sys.argv[1:2] == ["--worker"]:
        raise SystemExit(_worker(sys.argv[2]))
    main()
