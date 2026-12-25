"""Capture-owned controls and timeline feedback for applied Agent receipts."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ui_common.action_presentation import ActionPresentationStep


class CaptureActionPresentation:
    def __init__(self, capture):
        self.widget = capture

    def _ui(self):
        return self.widget.controller.view.ui_manager

    def capture(self, kind):
        if kind == "capture.set_fps":
            return self.widget.get_fps()
        if "timeline_selection" in kind:
            return deepcopy(self.widget.get_timeline_selection_snapshot())
        return None

    def describe(self, kind, before, result):
        if before is None:
            return []
        after = self.capture(kind)
        if kind == "capture.set_fps":
            resolve = lambda: self._ui().fps_spinbox
            text = QCoreApplication.translate("AgentCapturePresentation", "Частота захвата") + f": {before} → {after} FPS"
        else:
            def resolve():
                bar = self._ui().capture_bar
                return bar.timeline_widget() if callable(getattr(bar, "timeline_widget", None)) else bar
            text = QCoreApplication.translate("AgentCapturePresentation", "Выделение на таймлайне") + "\n" + str(result.message)
        target = resolve()
        if not isinstance(target, QWidget) or not isValid(target):
            return []
        return [ActionPresentationStep(
            target.window(), resolve, text,
            lambda: isValid(self.widget) and self.capture(kind) == after,
        )]
