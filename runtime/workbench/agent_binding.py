"""Explicit per-window Agent composition for one selected execution session."""
from PySide6.QtCore import QObject, QCoreApplication, QTimer
from shiboken6 import isValid

from .controller import WorkbenchLifecycle

_RETIRED = set()


class _RetiredWorkspace(QObject):
    """Keep cancelled Agent workers outside a closing Workbench's Qt tree."""
    def __init__(self, workspace):
        super().__init__(QCoreApplication.instance())
        self.workspace = workspace
        _RETIRED.add(self)
        # This is programmatic retirement after the session owner was already
        # admitted to close. Its cancelled workers remain retained here.
        workspace.setProperty("closeKeepsBackgroundTasks", True)
        workspace.stop_task()
        self._closed = workspace.close()
        workspace.setParent(None)
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._drain)
        self.timer.start()

    def _drain(self):
        if isValid(self.workspace):
            from ai_agent.conversations.coordination_execution import owner_drained
            if self.workspace.is_chat_busy() or not owner_drained(self.workspace):
                return
        if isValid(self.workspace) and not self._closed:
            self._closed = self.workspace.close()
            if not self._closed:
                return  # The existing plugin owner has not drained yet.
        self.timer.stop()
        if isValid(self.workspace):
            self.workspace.deleteLater()
        self.workspace = None
        _RETIRED.discard(self)
        self.deleteLater()


class _Lease:
    """Pure revocation survives QObject destruction without touching widgets."""
    adapter = None

    def revoke(self):
        adapter, self.adapter = self.adapter, None
        if adapter is not None:
            adapter.revoke()


class RuntimeAgentBinding(QObject):
    def __init__(self, window, *, settings_manager):
        super().__init__(window)
        self.window = window
        self.settings_manager = settings_manager
        self.runtime = None
        self.workspace = None
        self.identity = None
        self._lease = _Lease()
        window.destroyed.connect(lambda *_args, lease=self._lease: lease.revoke())
        self.retranslate()

    def _identity(self, state):
        session = state.session
        return ((session.target_instance_id, session.session_id, session.backend_contract_version,
                 self.window.controller.attachment_generation)
                if state.lifecycle is WorkbenchLifecycle.ATTACHED and session is not None else None)

    def sync(self, state, *, unavailable=False):
        current = self._identity(state) if not unavailable else None
        if self.identity is not None and current != self.identity:
            self.invalidate()
        enabled = self.settings_manager is not None and current is not None
        self.window.agent_button.setEnabled(enabled)
        self.retranslate()

    def retranslate(self):
        button = self.window.agent_button
        # Literal translation calls remain discoverable without catalog updates.
        button.setText(QCoreApplication.translate("RunInspectionWindow", "Открыть в Агенте"))
        button.setAccessibleName(QCoreApplication.translate("RunInspectionWindow", "Открыть выбранный сеанс выполнения в Агенте"))
        if self.settings_manager is None:
            text = QCoreApplication.translate("RunInspectionWindow", "Настройки Агента не переданы этому окну.")
        elif not button.isEnabled():
            text = QCoreApplication.translate("RunInspectionWindow", "Сначала откройте сеанс выполнения в этом окне.")
        else:
            text = QCoreApplication.translate("RunInspectionWindow", "Открыть Агент с контекстом выбранного сеанса выполнения.")
        button.setToolTip(text)

    def invalidate(self):
        self._lease.revoke()
        workspace, self.workspace = self.workspace, None
        self.runtime, self.identity = None, None
        if workspace is not None and getattr(self.window, "ai_agent_workspace", None) is workspace:
            self.window.ai_agent_workspace = None
        if workspace is not None and isValid(workspace):
            _RetiredWorkspace(workspace)

    def open(self):
        window = self.window
        state = window.controller.state
        identity = self._identity(state)
        if self.settings_manager is None or identity is None or window._commands_blocked():
            raise RuntimeError("runtime_agent_session_unavailable")
        if self.identity is not None and (self.identity != identity or not isValid(self.workspace)):
            self.invalidate()
        if self.runtime is not None:
            try:
                self.runtime.action_router.adapters["runtime_workbench"].capture_turn_revision()
            except ValueError:
                # Same-session capabilities/schema/risk can change. Recovery
                # requires this explicit user entry, never a render-time probe.
                try:
                    if (self.workspace is not None and isValid(self.workspace)
                            and self._identity(window.controller.state) == self.identity == identity):
                        # Stop may cancel only a retained command issued by the
                        # old port. Keep that exact attachment lease valid until
                        # its host-side cancellation has been attempted.
                        self.workspace.stop_task()
                finally:
                    self.invalidate()
        from ai_agent.ui.workspace import show_agent_workspace
        if self.workspace is None:
            self._attach(state, identity)
        # Showing the existing owner must not rebind the conversation, reset a
        # draft or append another invocation to the selected history.
        return show_agent_workspace(self.workspace)

    def _attach(self, state, identity):
        from ai_agent import AIAgentRuntime
        from ai_agent.contracts import AgentContextSnapshot
        from ai_agent.ui.workspace import create_attached_workspace

        controller = self.window.controller
        runtime = AIAgentRuntime(settings_manager=self.settings_manager)
        runtime.attach("runtime_workbench", controller)
        adapter = runtime.action_router.adapters["runtime_workbench"]
        workspace = None
        try:
            metadata = adapter.context_metadata()
            if self._identity(controller.state) != identity:
                raise RuntimeError("runtime_agent_session_changed")
            metadata.update(runtime_workbench_project_id=state.context.project_id,
                runtime_workbench_project_revision=state.context.project_revision,
                runtime_workbench_program_mode=state.context.program_mode)
            context = AgentContextSnapshot(source="runtime_workbench", competence="automation",
                subject_type="runtime_session", subject_id=state.session.session_id, metadata=metadata)
            workspace = create_attached_workspace(self.window, runtime=runtime, context=context)
            # Creation can process events. Do not publish a stale owner.
            if self._identity(controller.state) != identity or self.window._commands_blocked():
                raise RuntimeError("runtime_agent_session_changed")
            adapter.require_task_context(workspace.context)
        except Exception:
            adapter.revoke()
            if workspace is not None:
                _RetiredWorkspace(workspace)
            raise
        self._lease.adapter = adapter
        self.runtime, self.identity, self.workspace = runtime, identity, workspace
        self.window.ai_agent_workspace = workspace
