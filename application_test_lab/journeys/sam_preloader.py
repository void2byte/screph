"""Allowlisted SAM preloader lifecycle; explicit no-model worker port."""
from __future__ import annotations

import json
import threading
from time import monotonic

from PySide6.QtCore import QCoreApplication, QThread, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from shiboken6 import isValid

from .base import LiveJourneyExecution, PrerequisiteUnavailable


class _ControlledLoad:
    def __init__(self):
        self.entered = [threading.Event() for _ in range(4)]
        self.release = [threading.Event() for _ in range(4)]
        self.calls = self.active = self.max_active = 0
        self.worker_affinity = []

    def __call__(self, request, cancelled):
        from vision.sam.lifecycle import file_identity
        index = self.calls
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.worker_affinity.append(QThread.currentThread() != QCoreApplication.instance().thread())
        self.entered[index].set()
        try:
            if not self.release[index].wait(15):
                raise RuntimeError("Controlled SAM barrier timed out; no model was loaded")
            return {"file_identity": list(file_identity(request.checkpoint)),
                    "simulation": True, "native_call": index}
        finally:
            self.active -= 1


def _capture(ex, window, name):
    if not ex.parameters.get("screenshots", True):
        return None
    path = ex.output / (name + ".png")
    if not window.grab().save(str(path)):
        raise RuntimeError("SAM lifecycle screenshot failed")
    ex.final_evidence.setdefault("screenshots", []).append(str(path))
    return str(path)


class SAMPreloadExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="cv.sam-preloader", parameters=parameters,
                         journey=sam_preloader, parent=parent, prepare=False)
        self.service = self.load = self.owner = None
        self._terminal = None
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(20)
        self._cleanup_timer.timeout.connect(self._poll_cleanup)
        self.defer(self._save_evidence)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        self.timer.stop()
        if self._terminal is None:
            self._terminal = (error, details, blocked)
            if self.service is not None:
                self.service.shutdown()
            if self.load is not None:
                for event in self.load.release:
                    event.set()
            if self.owner is not None and isValid(self.owner):
                self.owner.close()
                self.owner.deleteLater()
        self._cleanup_timer.start()
        self._poll_cleanup()

    def _poll_cleanup(self):
        if self.done:
            return
        if self.service is not None and self.service.is_busy:
            return  # Real QThread ownership survives failure/cancel until joined.
        if self.owner is not None and isValid(self.owner):
            return
        self._cleanup_timer.stop()
        self.final_evidence["owned_window_destroyed"] = True
        self.final_evidence["workers_settled"] = True
        if self.service is not None:
            self.service.deleteLater()
            self.service = None
        error, details, blocked = self._terminal
        if self.cancel_requested and not error:
            error, blocked = "SAM lifecycle journey cancelled", False
        super()._finish(error, details, blocked=blocked)

    def _save_evidence(self):
        settings_before = getattr(self, "settings_before", {})
        settings = getattr(getattr(self, "selector", None), "settings_manager", None)
        self.final_evidence["settings_restored"] = all(
            settings.get_setting(key) == value for key, value in settings_before.items())
        target = self.output / "sam-preloader-evidence.json"
        self.final_evidence["evidence_path"] = str(target)
        target.write_text(json.dumps({**self.final_evidence, "steps": self.journal.steps,
            "cancel_requested": self.cancel_requested}, ensure_ascii=False, indent=2), encoding="utf-8")


def sam_preloader(ex):
    from gui.cv_settings_tabs.models_tab import SamModelsTab
    from screen_selector.cv.methods.core.model_preloader import SAMPreloader, has_active_preload
    if (QApplication.platformName() != "windows"
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("cv.sam-preloader requires the managed Windows Test Lab")
    if has_active_preload():
        raise PrerequisiteUnavailable("A production SAM preload is already active; not replacing foreign work")
    ex.final_evidence["qualification"] = {
        "boundary": "SAMPreloader.request -> real QThread -> production progress UI -> true finished",
        "load_port": "controlled-no-model-barrier", "model_deserialization": False,
        "real_sam_inference": False, "cancel_path": "visible production cancel button",
        "replacement_path": "production request API", "close_path": "owned SamModelsTab.close/deleteLater",
    }
    model_dir = ex.output / "synthetic-checkpoints"
    model_dir.mkdir()
    for filename in ("mobile_sam.pt", "efficient_sam_vits.pt"):
        (model_dir / filename).write_bytes(b"SAM lifecycle fixture, not model weights")
    settings = ex.selector.settings_manager
    replacements = {"sam.models_dir": str(model_dir), "sam.autoload": False,
                    "sam.mobile.checkpoint": str(model_dir / "mobile_sam.pt"),
                    "sam.efficient.checkpoint": str(model_dir / "efficient_sam_vits.pt")}
    ex.settings_before = {key: settings.get_setting(key) for key in replacements}
    for key, value in replacements.items():
        ex.preserve_setting(key, value)
    old_windows = set(QApplication.topLevelWidgets())
    try:
        ex.owner = SamModelsTab(settings)
    except Exception:
        created = [item for item in QApplication.topLevelWidgets()
                   if isinstance(item, SamModelsTab) and item not in old_windows]
        if len(created) == 1:
            ex.owner = created[0]
        raise
    ex.owner.setWindowTitle("SAM — проверка жизненного цикла, без моделей")
    ex.owner.resize(900, 650)
    ex.owner.show()
    ex.load = _ControlledLoad()
    ex.service = SAMPreloader(QApplication.instance(), load=ex.load)
    service, load = ex.service, ex.load
    completed, settled = [], []
    service.completed.connect(lambda result: completed.append(result.request_id))
    service.settled.connect(lambda result: settled.append({"id": result.request_id, "outcome": result.outcome}))
    first = service.request(ex.owner, "SAM-Mobile", settings_manager=settings)
    yield ex.wait(load.entered[0].is_set, "Synthetic native load A entered", 5)
    _capture(ex, service.current_dialog, "sam-preloader-A")
    thread_a = service._active
    second = service.request(ex.owner, "SAM-Efficient", settings_manager=settings)
    replacement = service.current_dialog
    yield ex.settle(0.3)
    _capture(ex, replacement, "sam-preloader-replacement-waiting")
    ex.check("Only one worker while B waits", 1, load.calls,
             matches=load.calls == 1 and thread_a.isRunning() and replacement.waiting)
    load.release[0].set()
    yield ex.wait(load.entered[1].is_set, "A finished; B starts on a new real QThread", 5)
    ex.check("A cannot close B or publish", True, settled,
             matches=not completed and service.current_dialog is replacement and replacement.isVisible()
             and settled == [{"id": first, "outcome": "discarded"}])
    _capture(ex, replacement, "sam-preloader-B-active")
    load.release[1].set()
    yield ex.wait(lambda: not service.is_busy, "B finished and its dialog is released", 5)
    ex.check("Only B succeeded", [second], completed, matches=completed == [second])

    third = service.request(ex.owner, "SAM-Mobile", settings_manager=settings)
    yield ex.wait(load.entered[2].is_set, "Synthetic native load C entered", 5)
    dialog = service.current_dialog
    _capture(ex, dialog, "sam-preloader-before-cancel")
    button = dialog.findChild(QPushButton, "samModelPreloadCancel")
    if button is None or not button.isVisible() or not button.isEnabled():
        raise AssertionError("Production SAM cancel button unavailable")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    yield ex.settle(0.3)
    ex.check("Cancel releases UI, not a running native thread", True, service.is_busy,
             matches=service.is_busy and service._active.isRunning() and service.current_dialog is None)
    _capture(ex, ex.owner, "sam-preloader-cancelled-owner")
    load.release[2].set()
    yield ex.wait(lambda: not service.is_busy, "Cancelled C reached real thread completion", 5)
    fourth = service.request(ex.owner, "SAM-Mobile", settings_manager=settings)
    yield ex.wait(load.entered[3].is_set, "Synthetic native load D entered", 5)
    _capture(ex, service.current_dialog, "sam-preloader-before-owner-close")
    thread_d = service._active
    ex.owner.close()
    ex.owner.deleteLater()
    yield ex.wait(lambda: not isValid(ex.owner), "Owned SAM settings window was destroyed", 5)
    ex.check("Destroyed owner does not destroy QThread", True, service.is_busy,
             matches=service.is_busy and isValid(thread_d) and thread_d.isRunning())
    load.release[3].set()
    yield ex.wait(lambda: not service.is_busy, "Closed owner's D reached real thread completion", 5)
    ex.check("No cancelled or stale result published", [second], completed, matches=completed == [second])
    ex.check("Native concurrency is bounded", 1, load.max_active, matches=load.max_active == 1)
    ex.check("Load port stayed outside GUI", True, load.worker_affinity, matches=all(load.worker_affinity))
    ex.final_evidence.update(completed_ids=completed, terminal_records=settled,
                             cancelled_ids=[third, fourth], max_native_concurrency=load.max_active,
                             worker_affinity=load.worker_affinity, model_dispatch="not_requested")
