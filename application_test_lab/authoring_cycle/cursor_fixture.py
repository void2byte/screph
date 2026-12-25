"""Test-owned image window and independent observation of real mouse movement."""
from __future__ import annotations

import json
import math
import os
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QLabel

from .cursor_runtime import physical_desktop, project_match, window_rect


def verify_cursor_receipt(receipt, plan, rect, expected_roi, observed, baseline):
    expected = project_match(expected_roi, rect, plan["image_size"])
    if receipt.get("run_id") != plan["run_id"] or receipt.get("backend") != plan["backend"]:
        raise AssertionError("The movement receipt belongs to another test")
    if tuple(receipt.get("window_rect", ())) != tuple(rect):
        raise AssertionError("The fixture moved during cursor verification")
    if max(abs(a-b) for a, b in zip(baseline, expected)) <= 5:
        raise AssertionError("Cursor started at the expected target; movement was not proven")
    if len(receipt.get("target", ())) != 2:
        raise AssertionError("Missing cursor target")
    if any(len(point) != 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in point)
           for point in (observed, receipt["target"], baseline)):
        raise AssertionError("Invalid cursor observation")
    if any(max(abs(a-b) for a, b in zip(point, expected)) > 3
           for point in (observed, receipt["target"])):
        raise AssertionError(f"Cursor missed the detected object: expected {expected}, observed {observed}")
    return {"status": "passed", "backend": plan["backend"], "expected": expected,
            "observed": observed, "before": baseline, "window_rect": rect,
            "movement_pixels": round(sum((a-b)**2 for a, b in zip(observed, baseline))**0.5, 2)}


class CursorFixture:
    def __init__(self, project, case, *, backend):
        self.project, self.case, self.backend = project, case, backend
        self.window = None
        self.initial_cursor = None

    def open(self):
        from ..journeys.base import PrerequisiteUnavailable
        from screph_input.windows_native.backends import Win32InputApi
        if os.name != "nt" or QApplication.platformName() != "windows":
            raise PrerequisiteUnavailable("Real cursor qualification requires a visible Windows session")
        if self.backend == "selected":
            from screph_input.settings import load_input_emulation_settings
            try:
                load_input_emulation_settings(allow_missing=False)
            except Exception as error:
                raise PrerequisiteUnavailable(str(error)) from error
        with physical_desktop():
            self.initial_cursor = Win32InputApi().cursor_position()
        window = self.window = QLabel()
        run_id = uuid4().hex
        window.setWindowTitle("Screph Test Lab cursor " + run_id)
        window.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        window.setObjectName("testLabCursorFixture")
        image = self.case.image
        qimage = QImage(image.data, 768, 512, image.strides[0], QImage.Format.Format_BGR888).copy()
        window.setPixmap(QPixmap.fromImage(qimage))
        window.setFixedSize(768, 512)
        screen = QApplication.primaryScreen().availableGeometry()
        if screen.width() < 800 or screen.height() < 544:
            raise PrerequisiteUnavailable("Display is too small for the cursor image fixture")
        window.move(screen.center().x()-384, screen.center().y()-256)
        window.show()
        window.raise_()
        self.plan = {"format": "screph.test-lab-cursor.v1", "run_id": run_id,
            "backend": self.backend, "window_id": int(window.winId()), "owner_pid": os.getpid(),
            "title": window.windowTitle(), "image_size": [768, 512]}
        (self.project / "cursor-plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    def verify(self):
        from screph_input.windows_native.backends import Win32InputApi
        receipt_path = self.project / "demo-output/cursor-receipt.json"
        if receipt_path.is_symlink() or receipt_path.stat().st_size > 4096:
            raise AssertionError("Invalid cursor receipt")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        with physical_desktop():
            observed = Win32InputApi().cursor_position()
        evidence = verify_cursor_receipt(receipt, self.plan, window_rect(self.plan),
                                         self.case.expected_roi, observed, self.initial_cursor)
        self.window.grab().save(str(self.project / "demo-output/cursor-fixture.png"))
        return evidence

    def close(self):
        if self.window is None:
            return
        try:
            if self.initial_cursor is not None and hasattr(self, "plan"):
                from screph_input.windows_native.backends import Win32InputApi
                with physical_desktop() as api:
                    x, y = Win32InputApi().cursor_position()
                    left, top, width, height = window_rect(self.plan)
                    # Restore the test displacement without fighting user movement elsewhere.
                    if left <= x < left+width and top <= y < top+height:
                        api.SetCursorPos(*self.initial_cursor)
        finally:
            self.window.close()
            self.window.deleteLater()
            self.window = None
