"""Managed capture scene lifecycle and native-owner teardown before restoration."""
from time import monotonic
from PySide6.QtCore import QTimer

from ..program_overview.execution import ProgramOverviewExecution,present_scenes
from ..guided_tour.screen_capture import acquisition_stopped
from .content import TITLE,SCENES


def applied_capture(ex):
    from .navigation import CaptureNavigation
    yield from present_scenes(ex,SCENES,CaptureNavigation,TITLE)


class AppliedCaptureExecution(ProgramOverviewExecution):
    def __init__(self,context,*,parameters,parent=None):
        super().__init__(context,scenario_id="demo.applied-capture",parameters=parameters,
                         parent=parent,journey=applied_capture)
        self._capture_finish = None
        self._capture_deadline = None

    def _finish(self,error="",details="",*,blocked=False):
        if self.done:
            return
        nav = getattr(self,"navigation",None)
        owner = nav.owner if nav is not None else None
        if owner is not None and not owner.closed:
            if self._capture_finish is None:
                self._capture_finish = error,details,blocked
                self._capture_deadline = monotonic()+8
                self.timer.stop()
                voice = getattr(self,"demo_narration",None)
                if voice is not None:
                    voice.stop()
                if owner.rec.recording_state != "stopped":
                    owner.rec.stop_recording()
            stopped = (owner.rec.recording_state == "stopped" and not owner.rec._capture_timer.isActive()
                       and (owner.started is None or acquisition_stopped(owner.diagnostics(),owner.c.window_capture_session,owner.target)))
            if not stopped and monotonic() < self._capture_deadline:
                QTimer.singleShot(50,lambda:self._finish(*self._capture_finish[:2],blocked=self._capture_finish[2]))
                return
            error,details,blocked = self._capture_finish
            if not stopped:
                self.context.session_tainted = True
                error = (error+"; native capture did not stop before cleanup").lstrip("; ")
                blocked = False
            try:
                # Capture-owned settings/live claim must be restored before
                # CanvasScene restores its frame manager and initial project.
                nav.close_framing()
                owner.close()
            except Exception as failure:
                self.context.session_tainted = True
                error = (error+"; capture cleanup failed: "+str(failure)).lstrip("; ")
                blocked = False
        super()._finish(error,details,blocked=blocked)
