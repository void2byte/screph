"""Threaded agent chat worker built around AgentChatRequest."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from threading import Event
from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, QTimer, Signal, Slot
from ui_common.application_shutdown import application_shutdown_barrier

from .contracts import AgentChatRequest, AgentChatResult
from .session_runtime import AgentChatSessionRuntime
from ..contracts import AgentContextSnapshot

logger = logging.getLogger(__name__)
_RUNNING_HANDLES: dict[int, "AgentChatWorkerHandle"] = {}


class AgentChatWorker(QObject):
    """Run a generic agent chat request away from the UI thread."""

    started = Signal(object)
    progress = Signal(str)
    stream_delta = Signal(str)
    usage_updated = Signal(object)
    completed = Signal(object)
    failed = Signal(object)
    cancelled = Signal(object)
    finished = Signal()

    def __init__(
        self,
        *,
        runtime: Any,
        request: AgentChatRequest,
        context_override: AgentContextSnapshot | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if runtime is None:
            raise ValueError("AgentChatWorker requires runtime")
        if not isinstance(request, AgentChatRequest):
            raise TypeError("AgentChatWorker requires AgentChatRequest")
        self.runtime = runtime
        self.request = request
        self.context_override = context_override
        self._cancel_requested = Event()
        self.tool_dispatcher = None

    def cancel(self) -> None:
        self._cancel_requested.set()
        if self.tool_dispatcher is not None:
            self.tool_dispatcher.cancel()
        self.progress.emit(QCoreApplication.translate(
            "AgentMessages",
            "Запрошена отмена запроса агенту.",
        ))

    @Slot()
    def run(self) -> None:
        self.started.emit(self.request)
        try:
            if self._cancel_requested.is_set():
                self.cancelled.emit(_cancelled_result(self.request))
                return
            self.progress.emit(QCoreApplication.translate("AgentMessages", "Запрос агенту запущен."))
            result = AgentChatSessionRuntime(self.runtime).run(
                self.request,
                context_override=self.context_override,
                progress_callback=self.progress.emit,
                stream_delta_callback=self.stream_delta.emit,
                usage_callback=lambda usage: self.usage_updated.emit({
                    "request_id": self.request.request_id, "usage": dict(usage),
                }),
                should_stop=self._cancel_requested.is_set,
                tool_dispatcher=self.tool_dispatcher,
            )
            if self._cancel_requested.is_set():
                self.cancelled.emit(_cancelled_result(self.request, result=result))
                return
            signal = self.cancelled if result.status == "cancelled" else self.failed if result.status == "failed" else self.completed
            signal.emit(result)
        except Exception as exc:
            logger.exception(
                "agent.chat_worker.failed request_id=%s",
                self.request.request_id,
            )
            self.failed.emit(_failed_result(self.request, exc))
        finally:
            self.finished.emit()


@dataclass(frozen=True)
class AgentChatWorkerHandle:
    """Small owner object that keeps the worker and thread alive."""

    thread: QThread
    worker: AgentChatWorker
    finished: Event
    lifecycle: "_WorkerLifecycle"

    def start(self) -> None:
        self.lifecycle.retain()
        _RUNNING_HANDLES[id(self)] = self
        try:
            self.thread.start()
        except BaseException:
            self.lifecycle.finish()
            raise

    def request_stop(self) -> None:
        """Any thread: no further tool starts. The GUI owner still calls ``cancel``."""
        self.lifecycle.cancel_requested.set()

    def cancel(self) -> None:
        self.lifecycle.cancel()

    def is_running(self) -> bool:
        return not self.finished.is_set() and self.thread.isRunning()


class _WorkerLifecycle(QObject):
    """Keep a running QThread alive if its UI owner is destroyed during cancellation."""

    def __init__(self, worker: AgentChatWorker, thread: QThread) -> None:
        self.barrier = application_shutdown_barrier()
        super().__init__(self.barrier)
        thread.setParent(self.barrier)
        self.cancel_requested = worker._cancel_requested
        self.dispatcher = worker.tool_dispatcher
        self.work_thread = thread
        self.handle_id = 0

    def retain(self) -> None:
        self.barrier.retain(
            self, request_stop=self.cancel,
            is_stopped=lambda: self.work_thread.wait(0),
        )

    @Slot()
    def cancel(self) -> None:
        self.cancel_requested.set()
        if self.dispatcher is not None:
            self.dispatcher.cancel()

    @Slot()
    def finish(self) -> None:
        # finished can arrive before native thread-local cleanup has ended.
        if not self.work_thread.wait(0):
            QTimer.singleShot(20, self.finish)
            return
        self.barrier.forget(self)
        _RUNNING_HANDLES.pop(self.handle_id, None)
        self.work_thread.deleteLater()
        self.deleteLater()


def start_agent_chat_worker(
    *,
    runtime: Any,
    request: AgentChatRequest,
    context_override: AgentContextSnapshot | None = None,
    parent: QObject | None = None,
) -> AgentChatWorkerHandle:
    """Create and start a QThread-backed agent chat worker."""

    handle = create_agent_chat_worker(
        runtime=runtime,
        request=request,
        context_override=context_override,
        parent=parent,
    )
    handle.start()
    return handle


def create_agent_chat_worker(
    *,
    runtime: Any,
    request: AgentChatRequest,
    context_override: AgentContextSnapshot | None = None,
    parent: QObject | None = None,
) -> AgentChatWorkerHandle:
    # A QWidget must not destroy a QThread whose provider call is still unwinding.
    thread = QThread()
    worker = AgentChatWorker(
        runtime=runtime,
        request=request,
        context_override=context_override,
    )
    create_tools = getattr(runtime, "create_tool_session", None)
    if callable(create_tools):
        from .tool_dispatcher import AgentToolDispatcher
        from .session_runtime import _context_from_request

        session = create_tools(request, context_override or _context_from_request(request))
        if session is not None:
            worker.tool_dispatcher = AgentToolDispatcher(
                session, stopped=worker._cancel_requested.is_set, admit=_admission(session, request))
            thread.finished.connect(worker.tool_dispatcher.deleteLater)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(worker.deleteLater)
    worker.finished.connect(thread.quit, Qt.ConnectionType.DirectConnection)
    finished = Event()
    thread.finished.connect(finished.set, Qt.ConnectionType.DirectConnection)
    lifecycle = _WorkerLifecycle(worker, thread)
    handle = AgentChatWorkerHandle(thread=thread, worker=worker, finished=finished, lifecycle=lifecycle)
    lifecycle.handle_id = id(handle)
    thread.finished.connect(lifecycle.finish)
    if parent is not None:
        parent.destroyed.connect(lifecycle.cancel)
    return handle


def _admission(session: Any, request: AgentChatRequest):
    """No tool that can change the project runs until the agent knows what the person has withdrawn."""
    if request.messages is None:
        return None

    def admit(kind: str) -> None:
        if not any(row["name"] == kind and row.get("risk") == "read_only" for row in session.catalog):
            request.messages.admit()

    return admit


def _cancelled_result(request: AgentChatRequest, *, result: AgentChatResult | None = None) -> AgentChatResult:
    if result is not None:
        return replace(result, status="cancelled", answer="Запрос агенту отменён.", proposed_actions=(),
                       diagnostics={**dict(result.diagnostics), "code": "agent.chat_worker_cancelled",
                                    "chat_request_id": request.request_id})
    return AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status="cancelled",
        answer=QCoreApplication.translate("AgentMessages", "Запрос агенту отменён."),
        diagnostics={
            "code": "agent.chat_worker_cancelled",
            "chat_request_id": request.request_id,
        },
        metadata={"runtime": "AgentChatWorker"},
        created_at=_now_iso(),
    )


def _failed_result(
    request: AgentChatRequest,
    exc: Exception,
) -> AgentChatResult:
    return AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status="failed",
        answer=str(exc),
        diagnostics={
            "code": "agent.chat_worker_failed",
            "chat_request_id": request.request_id,
            "error": str(exc),
        },
        metadata={"runtime": "AgentChatWorker"},
        created_at=_now_iso(),
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
