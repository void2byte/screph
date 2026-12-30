"""GUI-thread owner of chat workers; the workspace only presents their events."""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from ..chat.session_worker import create_agent_chat_worker, _cancelled_result


class AgentChatExecution(QObject):
    progress = Signal(str, str)
    stream_delta = Signal(str, str)
    usage_updated = Signal(object)
    result = Signal(object)
    idle = Signal(str)
    external_changed = Signal()
    tool_observed = Signal(str, object)
    frame_read = Signal(str, object)
    drain_changed = Signal()

    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self._handles = {}
        self._cancelled = set()
        self.external = None
        self._draining_external = {}
        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(25)
        self._drain_timer.timeout.connect(self._check_external_drain)

    @property
    def busy(self):
        return bool(self._handles) or bool(self.external and self.external.waiting)

    @property
    def turn_running(self):
        """The embedded agent is in a turn: its engine keeps the files of the dialogue locked."""
        return bool(self._handles)

    @property
    def drained(self):
        """No worker, live connection, or retained external cleanup remains."""
        return not self._handles and self.external is None and not self._draining_external

    def _retain_external_cleanup(self, session):
        self._draining_external[id(session)] = session
        session.cancel()
        self._drain_timer.start()
        self.drain_changed.emit()

    @Slot()
    def _check_external_drain(self):
        for key, session in tuple(self._draining_external.items()):
            cleanup = session._cleanup_thread
            if session.closed.is_set() and cleanup is not None and not cleanup.is_alive():
                self._draining_external.pop(key)
        if not self._draining_external:
            self._drain_timer.stop()
            self.drain_changed.emit()

    @property
    def external_reopen_available(self):
        return bool(self.external and not self.external.closed.is_set() and self.external.bundle is not None)

    def reopen_external(self):
        if not self.external_reopen_available:
            raise RuntimeError("agent.external_handoff_unavailable")
        self.external.reopen_desktop()

    def start_external(self, request, context, *, root, status_provider, activate_desktop=True, conversation=None):
        if self.busy:
            raise RuntimeError("agent.chat_already_running")
        from ..external.session import ExternalAgentSession
        self.cancel()
        session = ExternalAgentSession(self.runtime, status_provider=status_provider, parent=self,
                                       activate_desktop=activate_desktop, conversation=conversation)
        self.external = session
        session.result.connect(self._external_result)
        session.idle.connect(self._external_idle, Qt.ConnectionType.QueuedConnection)
        session.opened.connect(self._external_opened)
        session.tool_observed.connect(self.tool_observed)
        session.frame_read.connect(self.frame_read)
        try:
            session.begin_turn(request, context)
            session.open(root)
        except BaseException:
            self.external = None
            self._retain_external_cleanup(session)
            self.external_changed.emit()
            raise

    @Slot(object)
    def _external_result(self, result):
        if self.sender() is self.external:
            self.result.emit(result)

    @Slot(str)
    def _external_idle(self, request_id):
        session = self.sender()
        if session is not self.external or session is None:
            return
        if session.service.proposals:
            # Give pending input and paint events a frame between displaying
            # the proposal and applying it through the GUI owner.
            def after_paint():
                if self.external is session and session.request.request_id == request_id:
                    self.idle.emit(request_id)
            QTimer.singleShot(16, self, after_paint)
        else:
            self.idle.emit(request_id)

    @Slot(str)
    def _external_opened(self, request_id):
        session = self.sender()
        if session is None or session is not self.external or session.closed.is_set():
            return
        self.external_changed.emit()
        if not session.activate_desktop:
            return
        self.progress.emit(request_id, self.tr(
            "Запрошено открытие черновика в Codex. Выберите модель и отправьте сообщение вручную. "
            "Для возврата итога попросите агента передать его в Screph через подключение. "
            "Остановка в Screph отзывает подключение."))

    def start(self, request, context):
        if self.busy:
            raise RuntimeError("agent.chat_already_running")
        if self.external is not None and self.external.closed.is_set():
            external, self.external = self.external, None
            self._retain_external_cleanup(external)
            self.external_changed.emit()
            raise RuntimeError("agent.external_session_closed")
        if self.external is not None:
            self.external.begin_turn(request, context)
            self.external_changed.emit()
            return
        handle = create_agent_chat_worker(
            runtime=self.runtime, request=request, context_override=context, parent=self
        )
        request_id = request.request_id
        self._handles[request_id] = handle
        handle.worker.setProperty("agent_request_id", request_id)
        handle.thread.setProperty("agent_request_id", request_id)
        handle.worker.progress.connect(self._progress)
        if handle.worker.tool_dispatcher is not None:
            handle.worker.tool_dispatcher.frame_read.connect(self.frame_read)
        handle.worker.stream_delta.connect(self._stream)
        handle.worker.usage_updated.connect(self.usage_updated)
        handle.worker.completed.connect(self._deliver_result)
        handle.worker.failed.connect(self._deliver_result)
        handle.worker.cancelled.connect(self._deliver_result)
        handle.thread.finished.connect(self._finished)
        try:
            handle.start()
        except BaseException:
            self._handles.pop(request_id, None)
            raise

    def continue_external(self, request, context):
        """An external task never falls through to an embedded model worker."""
        if self.external is None or self.external.closed.is_set():
            raise RuntimeError("agent.external_session_unavailable")
        self.start(request, context)

    def request_stop(self):
        """Any thread: no further action of the agent starts. ``cancel`` follows in the GUI thread."""
        external = self.external
        if external is not None:
            external.request_stop()
        for handle in tuple(self._handles.values()):
            handle.request_stop()

    def cancel(self):
        external, self.external = self.external, None
        if external is not None:
            pending = external.waiting
            self._retain_external_cleanup(external)
            self.external_changed.emit()
            if pending and external.request is not None:
                self.result.emit(_cancelled_result(external.request))
                self.idle.emit(external.request.request_id)
        self._cancelled.update(self._handles)
        for handle in tuple(self._handles.values()):
            handle.cancel()

    @Slot(object)
    def _deliver_result(self, result):
        handle = self._handles.get(result.request_id)
        if result.request_id in self._cancelled and handle is not None:
            result = _cancelled_result(handle.worker.request, result=result)
        self.result.emit(result)

    def _request_id(self):
        sender = self.sender()
        return str(sender.property("agent_request_id") or "") if sender else ""

    @Slot(str)
    def _progress(self, message):
        self.progress.emit(self._request_id(), message)

    @Slot(str)
    def _stream(self, delta):
        self.stream_delta.emit(self._request_id(), delta)

    @Slot()
    def _finished(self):
        request_id = self._request_id()
        self._handles.pop(request_id, None)
        self._cancelled.discard(request_id)
        self.idle.emit(request_id)
        self.drain_changed.emit()
