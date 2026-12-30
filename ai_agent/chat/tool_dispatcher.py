"""Queued GUI ownership boundary for Agent tools requested by an LLM worker."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from threading import Event

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot

from .frame_read import AgentPlace
from .gui_call import GuiCall, GuiCallOutcome
from .tool_session import (AgentToolSession, ToolCallCancelled, ToolCallNotStarted, ToolCallUnfinished,
                           ToolExecution)


class _Call(GuiCall):
    result: ToolExecution | None
    read: AgentPlace | None = None

    def __init__(self, kind: str, arguments: dict, stopped, *, validate_images: bool = False) -> None:
        super().__init__(stopped)
        self.kind, self.arguments, self.validate_images = kind, arguments, validate_images


class AgentToolDispatcher(QObject):
    """``stopped`` is a flag of the worker's owner: once it is set, no call starts any more. The worker still
    gets the result of a tool which already runs, unless ``cancel`` comes before the tool has finished. An action
    which was only prepared meanwhile is withdrawn: it has changed nothing, and nobody waits for it.

    ``admit`` gets the name of each tool in the GUI thread right before the tool runs and raises to refuse it.
    """

    requested = Signal(object)
    frame_read = Signal(str, object)

    def __init__(self, session: AgentToolSession, *, stopped: Callable[[], object] | None = None,
                 admit: Callable[[str], None] | None = None,
                 start_within: float = 30.0, finish_within: float = 30.0) -> None:
        super().__init__()
        self.session = session
        self.catalog = session.catalog
        self._closed = Event()
        self._owner_stopped = stopped or (lambda: False)
        self._admit = admit or (lambda _kind: None)
        self._limits = {"start_within": start_within, "finish_within": finish_within}
        self._waiting_read: _Call | None = None  # its owner has not answered yet
        self.requested.connect(self._execute, Qt.ConnectionType.QueuedConnection)

    def _stopped(self) -> bool:
        return self._closed.is_set() or bool(self._owner_stopped())

    def invoke(self, kind: str, arguments: dict) -> ToolExecution:
        return self._dispatch(_Call(kind, deepcopy(arguments), self._stopped))

    def validate_images(self) -> None:
        self._dispatch(_Call("", {}, self._stopped, validate_images=True))

    def _perform(self, call: _Call) -> ToolExecution:
        if call.validate_images:
            return self.session.validate_images()
        self._admit(call.kind)
        return self._with_dialogs(self.session.invoke(call.kind, call.arguments))

    @staticmethod
    def _with_dialogs(execution: ToolExecution) -> ToolExecution:
        # This method runs on the GUI owner, before detached values cross back
        # to a model/transport worker. No worker reads QWidget state.
        from ui_common.agent_dialogs import DialogAccessError, dialog_registry
        from ai_agent.adapters.dialogs import input_safety_notification
        execution = replace(execution, payload={**execution.payload,
            "input_safety": input_safety_notification()})
        registry = dialog_registry()
        if registry is None:
            return execution
        try:
            snapshot = registry.compact_snapshot()
        except (DialogAccessError, RuntimeError) as exc:
            # Notification failure cannot erase an already completed owner
            # receipt or suggest that retrying its mutation is safe.
            snapshot = {"available": False, "error_code": "dialogs.snapshot_unavailable",
                        "error_type": type(exc).__name__}
        return replace(execution, payload={**execution.payload, "application_dialogs": snapshot})

    def _dispatch(self, call: _Call) -> ToolExecution:
        if self._closed.is_set():
            raise ToolCallCancelled("The tool dispatcher is closed.")
        if QThread.currentThread() == self.thread():
            return self._perform(call)
        self.requested.emit(call)
        outcome = call.wait(**self._limits, leave=self._closed.is_set)
        if outcome is GuiCallOutcome.NOT_STARTED:
            raise ToolCallNotStarted("The GUI thread did not take the tool call; nothing was done.")
        if call.error is not None:
            raise call.error
        if outcome is GuiCallOutcome.UNFINISHED or call.validate_images and self._closed.is_set():
            raise ToolCallUnfinished(call.done)
        return call.result

    @Slot(object)
    def _execute(self, call: _Call) -> None:
        if not call.start():
            return
        if self._waiting_read is not None:
            # A turn has one call at a time: the client gave up the earlier read.
            self._drop_waiting_read()
        try:
            if call.kind == "capture.read_frame":
                call.read = AgentPlace()
            call.result = self._perform(call)
            if self._pending_read(call):
                self._waiting_read = call
                if call.read is not None:
                    call.read = replace(call.read, target=call.result.frame_placement)
                    self.frame_read.emit(self.session.request.request_id, call.read)
                QTimer.singleShot(self._read_interval(call), self, lambda: self._resolve_read(call))
                return
        except Exception as exc:
            call.error = exc
        self._finish(call)

    def _finish(self, call: _Call) -> None:
        withdrawn = self._closed.is_set() and not call.validate_images
        if withdrawn and call.error is None:
            call.error = ToolCallUnfinished(call.done)  # Cancelled from an event loop inside the tool.
        elif call.result is not None and call.result.proposed_actions and self._owner_stopped():
            call.error, withdrawn = ToolCallCancelled("The call was withdrawn while its action was prepared."), True
        received = call.finish()
        if call.read is not None:
            self.frame_read.emit(self.session.request.request_id, call.read.finished(
                call.result if call.error is None else None, received=received,
                cancelled=withdrawn or isinstance(call.error, ToolCallCancelled)))
        if withdrawn or not received and not call.validate_images:
            if self._waiting_read is None:
                self.session.withdraw_call()
            else:  # The read of a later call goes on beside the one which has outlived its caller.
                self.session.discard_previews()

    @staticmethod
    def _read_interval(call):
        return 100 if call.kind == "agent.chats.wait" else 15

    @staticmethod
    def _pending_read(call):
        if call.result is None:
            return False
        kind = call.result.payload.get("kind")
        output = dict(call.result.payload.get("output") or {})
        return ((kind == "agent.chats.wait" and output.get("waiting")) or
                (kind in {"editor.read", "camera.research_search", "camera.research_read", "capture.read_frame"}
                 and output.get("state") == "pending"))

    def _drop_waiting_read(self):
        call, self._waiting_read = self._waiting_read, None
        call.error = ToolCallCancelled("The read was cancelled.")
        call.finish()
        self.session.withdraw_call()
        if call.read is not None:
            self.frame_read.emit(self.session.request.request_id, call.read.finished(None, cancelled=True))

    def _resolve_read(self, call):
        if call is not self._waiting_read:
            return
        if not call.attended():
            self._drop_waiting_read()
            return
        try:
            resolved = self.session.resolve_pending_read(call.result)
            if resolved is None:
                QTimer.singleShot(self._read_interval(call), self, lambda: self._resolve_read(call))
                return
            call.result = self._with_dialogs(resolved)
        except Exception as exc:
            call.error = exc
        self._waiting_read = None
        self._finish(call)
        if call.error is not None:
            self.session.withdraw_call()

    def cancel(self) -> None:
        """Called by the GUI owner before its worker or window is released."""
        self._closed.set()
        if self._waiting_read is not None:
            self._drop_waiting_read()  # The timer of its next check ends with this object.
        self.session.cancel()
