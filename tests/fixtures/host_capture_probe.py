"""Two non-activating windows for a supervised Windows capture check. No input and no image files."""

import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import time


def main():
    report = Path(__file__).with_name("probe.json")
    stop = report.with_suffix(".stop")
    if report.exists() or stop.exists():
        raise FileExistsError("Use a new private test directory")
    ui, gdi = C.windll.user32, C.windll.gdi32
    ui.SetProcessDPIAware()
    ui.CreateWindowExW.restype = W.HWND
    ui.GetDC.restype = W.HDC
    gdi.CreateSolidBrush.restype = W.HBRUSH
    ui.GetForegroundWindow.restype = W.HWND
    previous = ui.GetForegroundWindow()
    targets = []
    width, height = 800, 640
    try:
        for i, marker in enumerate((0x2080E0, 0xD04020)):
            x, y = 41 + i * 75, 38 + i * 60
            hwnd = ui.CreateWindowExW(0x08040000, "STATIC", f"Screph capture test {i}", 0x80000000,
                                      x, y, width, height, None, None, None, None)
            if not hwnd:
                raise C.WinError()
            targets.append(dict(pid=os.getpid(), hwnd=hwnd, left=x, top=y, width=width, height=height,
                                center_bgr=marker.to_bytes(3, "big").hex()))
            if not ui.SetWindowPos(W.HWND(hwnd), W.HWND(1), x, y, width, height, 0x0050):  # bottom, no focus
                raise C.WinError()
            pid = W.DWORD()
            ui.GetWindowThreadProcessId(W.HWND(hwnd), C.byref(pid))
            if pid.value != os.getpid() or not ui.IsWindowVisible(W.HWND(hwnd)):
                raise RuntimeError("Probe was not shown in its own process")
        if previous != ui.GetForegroundWindow():
            raise RuntimeError("Unexpected focus change")
        deadline = time.monotonic() + 600
        tick = 0
        while not stop.exists() and time.monotonic() < deadline:
            msg = W.MSG()
            while ui.PeekMessageW(C.byref(msg), None, 0, 0, 1):
                ui.TranslateMessage(C.byref(msg))
                ui.DispatchMessageW(C.byref(msg))
            for info in targets:
                window = W.HWND(info["hwnd"])
                if not ui.IsWindow(window):
                    return
                dc = W.HDC(ui.GetDC(window))
                try:
                    for color, rect in ((int(info["center_bgr"], 16), W.RECT(0, 0, width, height)),
                                        (tick % 256, W.RECT(0, 0, 48, 48))):
                        brush = W.HBRUSH(gdi.CreateSolidBrush(color))
                        try:
                            if not ui.FillRect(dc, C.byref(rect), brush):
                                raise C.WinError()
                        finally:
                            gdi.DeleteObject(brush)
                finally:
                    ui.ReleaseDC(window, dc)
            if not tick:
                staging = report.with_suffix(".tmp")
                staging.write_text(json.dumps(targets), encoding="utf-8")
                staging.replace(report)
            tick += 1
            time.sleep(.1)
    finally:
        for info in targets:
            ui.DestroyWindow(W.HWND(info["hwnd"]))


if __name__ == "__main__":
    main()
