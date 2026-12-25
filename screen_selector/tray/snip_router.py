"""Send a hotkey snip to one Selector window among all running Screph instances.

The shortcut is observed passively: every instance sees the same press. The
instances arbitrate over ``peer_channel``. An instance that saw the press asks
its peers; among those that saw it too, the one with the lowest process ID
decides. An instance that had answered "not seen yet" yields when its own copy
of the press arrives. The deciding instance applies ``choose_snip_route`` and
either starts the snip itself, hands it to the chosen peer or asks the user.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from shiboken6 import isValid

from .peer_channel import PeerEndpoint, PeerRequest, own_endpoint_name, peer_endpoint_names
from .snip_routing import CHOOSE, DIRECT, OPEN, SnipRoute, SnipWindowState, choose_snip_route
from .snip_window_chooser import SnipWindowChooser

logger = logging.getLogger(__name__)

PROTOCOL = 1
PRESS_MEMORY_SECONDS = 2.0  # how long a press stays "the same press" for late copies
PEER_TIMEOUT_MS = 300
HANDOFF_TIMEOUT_MS = 1500


class SelectorUseTracker(QObject):
    """When the user last had the Selector window, or a window of it, in front."""

    def __init__(self, parent: QObject | None = None, *, clock=time.monotonic) -> None:
        super().__init__(parent)
        self._clock = clock
        self._window = None
        self._active = False
        self._left_at: float | None = None
        application = QGuiApplication.instance()
        if application is not None:
            application.focusWindowChanged.connect(self._focus_changed)

    def set_window(self, window) -> None:
        if window is self._window:
            return
        self._window, self._active, self._left_at = window, False, None
        application = QGuiApplication.instance()
        if application is not None:
            self._focus_changed(application.focusWindow())

    def _belongs(self, focused) -> bool:
        window = self._window
        if focused is None or window is None or not isValid(window):
            return False
        target = window.windowHandle()
        seen = 0
        while focused is not None and target is not None and seen < 16:
            if focused is target:
                return True
            focused, seen = focused.transientParent() or focused.parent(), seen + 1
        return False

    def _focus_changed(self, focused) -> None:
        if self._belongs(focused):
            self._active = True
        elif self._active:
            self._active, self._left_at = False, self._clock()

    def state(self) -> tuple[bool, float | None]:
        """Whether the window is in front now, and the seconds since it last was."""
        if self._active:
            return True, 0.0
        return False, None if self._left_at is None else max(0.0, self._clock() - self._left_at)


def selector_window_state(window, tracker: SelectorUseTracker, *, pid: int | None = None) -> SnipWindowState:
    """This instance as a destination: its Selector window, project, timeline and agent."""
    pid = os.getpid() if pid is None else pid
    agent = _agent_fields()
    if window is None or not isValid(window):
        return SnipWindowState(pid=pid, **agent)
    from screen_selector.capture.application.recording_snip import timeline_actions
    controller = getattr(window, "screen_snip_controller", None)
    picking, recording = bool(getattr(controller, "active", False)), timeline_actions(window) is not None
    # During a pick the instance hides its own windows, and a recording goes on without the window.
    if not window.isVisible() and not picking and not recording:
        return SnipWindowState(pid=pid, **agent)
    canvas = getattr(window, "canvas_controller", None)
    path = str(getattr(canvas, "current_project_file_path", "") or "")
    name = str(getattr(canvas, "current_project_name", "") or "") or (Path(path).stem if path else "")
    location = ""
    if path:
        parts = Path(path).resolve().parent.parts
        location = str(Path(*parts[-2:])) if len(parts) > 2 else str(Path(*parts))
    timeline = {}
    try:
        timeline = controller.placement.timeline_state() if controller is not None else {}
    except Exception:  # a window that is still opening its project has no timeline yet
        logger.info("Snip destination has no timeline yet", exc_info=True)
    cursor = timeline.get("cursor") or {}
    active, since = tracker.state()
    return SnipWindowState(
        pid=pid, selector_open=True, project=name, project_location=location, active=active,
        seconds_since_use=since, frame_count=int(timeline.get("frame_count") or 0),
        current_frame=timeline.get("current_frame"), cursor_accent=str(cursor.get("accent") or ""),
        cursor_gap=cursor.get("gap"), snip_active=picking, records_actions=recording, **agent)


def _agent_fields() -> dict:
    try:
        from ai_agent.external.activity import external_agent_activity
        snapshot = external_agent_activity().snapshot()
    except Exception:
        logger.info("External agent activity is unavailable", exc_info=True)
        return {}
    if not snapshot.get("in_use"):
        return {}
    return {"agent_in_use": True, "agent_clients": tuple(snapshot.get("clients") or ()),
            "agent_objectives": tuple(str(task.objective) for task in snapshot.get("tasks") or ()
                                      if getattr(task, "objective", ""))}


class ScreenSnipRouter(QObject):
    """The instance's part in the arbitration and the handing over of a snip."""

    routed = Signal(object)  # the SnipRoute this instance decided, for observers and tests
    yielded = Signal(str)  # why this instance left the press to another one

    def __init__(self, *, local_state, take_local, notify=None, recording=lambda: False,
                 parent: QObject | None = None,
                 endpoint_name: str | None = None, peer_names=peer_endpoint_names,
                 chooser_factory=SnipWindowChooser, clock=time.monotonic, pid: int | None = None) -> None:
        super().__init__(parent)
        self._local_state, self._take_local, self._notify = local_state, take_local, notify
        self._recording = recording  # whether an action recording takes the snip
        self._peer_names, self._chooser_factory, self._clock = peer_names, chooser_factory, clock
        self.pid = os.getpid() if pid is None else int(pid)
        self.endpoint = PeerEndpoint(self._handle, name=endpoint_name or own_endpoint_name(self.pid), parent=self)
        self.chooser: SnipWindowChooser | None = None
        self._seen_at: float | None = None  # this instance's copy of the press
        self._yielded_at: float | None = None  # told a peer "not seen": the press is the peer's
        self._routed_at: float | None = None
        self._busy = False

    def start(self) -> bool:
        return self.endpoint.listen()

    def stop(self) -> None:
        self.endpoint.close()
        if self.chooser is not None and isValid(self.chooser):
            self.chooser.reject()

    def _fresh(self, moment: float | None) -> bool:
        return moment is not None and self._clock() - moment <= PRESS_MEMORY_SECONDS

    # -- peers ask ---------------------------------------------------------------------------

    def _handle(self, request: dict) -> dict:
        if request.get("v") != PROTOCOL:
            return {"error": "version"}
        operation = request.get("op")
        if operation == "describe":
            asking = self.chooser is not None and isValid(self.chooser)
            seen = asking or self._fresh(self._seen_at)
            if request.get("arbitrating") is True and not seen:
                self._yielded_at = self._clock()  # the asking peer may decide this press
            # Only an instance that saw this press can have routed it.
            routed = asking or (seen and self._fresh(self._routed_at))
            return {"v": PROTOCOL, "state": self._local_state().to_dict(), "press_seen": seen, "routed": routed}
        if operation == "snip":
            # Let the answer leave before the desktop is frozen.
            QTimer.singleShot(0, self._take_local)
            return {"v": PROTOCOL, "accepted": True}
        return {"error": "operation"}

    # -- this instance saw the press ---------------------------------------------------------

    def request(self) -> None:
        """The shortcut was pressed: arbitrate, then route the snip."""
        if self._fresh(self._yielded_at):
            self._yielded_at = None
            self.yielded.emit("peer_first")
            return
        if self._busy or (self.chooser is not None and isValid(self.chooser)):
            if self.chooser is not None and isValid(self.chooser):
                self.chooser.raise_()
                self.chooser.activateWindow()
            return
        self._seen_at, self._routed_at = self._clock(), None
        names = self._peer_names(self.endpoint.name)
        if not names:
            self._decide({})
            return
        self._busy = True
        query = PeerRequest(names, {"v": PROTOCOL, "op": "describe", "arbitrating": True, "pid": self.pid},
                            timeout_ms=PEER_TIMEOUT_MS, parent=self)
        query.finished.connect(self._decide)
        query.start()

    def _decide(self, answers: dict) -> None:
        self._busy = False
        peers, rivals, handled = [], [], False
        for name, answer in answers.items():
            if not isinstance(answer, dict) or answer.get("v") != PROTOCOL:
                continue
            state = SnipWindowState.from_dict(answer.get("state"), endpoint=name)
            if state is None or state.pid == self.pid:
                continue
            peers.append(state)
            handled = handled or answer.get("routed") is True
            if answer.get("press_seen") is True:
                rivals.append(state.pid)
        if handled:
            self.yielded.emit("already_routed")
            return
        if rivals and min(rivals) < self.pid:
            self.yielded.emit("lower_pid")
            return
        self._routed_at = self._clock()
        route = choose_snip_route([self._local_state(), *peers], recording=self._recording())
        self.routed.emit(route)
        if route.kind == CHOOSE:
            self._ask(route)
        elif route.kind == OPEN or route.target is None:
            self._take_local()
        else:
            self._deliver(route.target)

    def _ask(self, route: SnipRoute) -> None:
        chooser = self._chooser_factory(route.candidates, route.preferred)
        self.chooser = chooser
        chooser.chosen.connect(self._chosen)
        chooser.show()
        chooser.raise_()
        chooser.activateWindow()

    def _chosen(self, state) -> None:
        self.chooser = None
        if state is not None:
            # The question leaves the screen before any instance freezes the desktop.
            QTimer.singleShot(150, lambda: self._deliver(state))

    def _deliver(self, state: SnipWindowState) -> None:
        if not state.endpoint or state.pid == self.pid:
            self._take_local()
            return
        handoff = PeerRequest([state.endpoint], {"v": PROTOCOL, "op": "snip", "pid": self.pid},
                              timeout_ms=HANDOFF_TIMEOUT_MS, parent=self)
        handoff.finished.connect(lambda answers, state=state: self._handed(state, answers))
        handoff.start()

    def _handed(self, state: SnipWindowState, answers: dict) -> None:
        answer = answers.get(state.endpoint)
        if isinstance(answer, dict) and answer.get("accepted") is True:
            return
        logger.warning("The chosen Screph window did not take the snip: pid=%s", state.pid)
        if callable(self._notify):
            self._notify(state)


__all__ = ["DIRECT", "ScreenSnipRouter", "SelectorUseTracker", "selector_window_state"]
