"""Explicit composition of independent chat owners; no model or UI discovery."""
from dataclasses import replace

from ai_agent.runtime import AIAgentRuntime
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from .store import ConversationStore

ATTACHMENT_NAMES = frozenset({"main_window", "selector_main_window", "selector_canvas", "canvas",
    "capture", "screen_capture_widget", "cv", "cv_panel", "settings_window", "settings_main_window", "runtime_workbench"})

def independent_owner(source, store, *, new_chat, allowed_actions):
    """Reuse domain controllers through fresh adapters, never the parent's leases."""
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    roi = getattr(source.runtime, "roi_target", None)
    fresh_target = None
    if roi is not None:
        from screen_selector.cv.auto_tune.roi_chat import ROIChatTarget
        from ai_agent.ui.cv_roi_runtime import CVROIChatRuntime
        from ai_agent.ui.cv_workspace import CVAgentWorkspaceWindow
        from .roi_sessions import same_roi
        try:
            roi.validate()
            fresh_target = ROIChatTarget(roi.panel)
            fresh_target.validate()
            if not same_roi(roi.identity, fresh_target.identity):
                raise ValueError("chat.target_owner_required")
            runtime = CVROIChatRuntime(settings_manager=source.runtime.settings_manager, target=fresh_target)
            window_type = CVAgentWorkspaceWindow
        except Exception:
            if fresh_target is not None:
                fresh_target.close()
            raise ValueError("chat.target_owner_required") from None
    else:
        runtime = AIAgentRuntime(settings_manager=source.runtime.settings_manager)
        window_type = AgentWorkspaceWindow
    runtime._application_scope_fixed = True
    for name, owner in (() if roi is not None else source.runtime._attachments.items()):
        if name in ATTACHMENT_NAMES and owner is not None:
            runtime.attach(name, owner)
    if new_chat:
        binding = ConversationStore(source.store).read()
        if binding["backend_id"] == "external":  # A connected agent has no engine to pass on.
            source.conversations._initialize_binding(ConversationStore(store), source.conversations.default_backend())
        else:
            ConversationStore(store).select(binding["backend_id"], binding["model_id"],
                                            profile_id=binding["profile_id"])
    context = replace(source.context, session_id=store.session_id)
    try:
        window = window_type(runtime=runtime, context=context, store=store,
            state_store=AgentWorkspaceStateStore(store.paths.session_dir / "coordination-state.json"))
    except BaseException:
        if fresh_target is not None:
            fresh_target.close()
        raise
    if fresh_target is not None:
        window._roi_panel = fresh_target.panel
    window._coordination_managed = True
    window._coordination_allowed_actions = tuple(allowed_actions)
    return window


def owner_drained(window):
    execution = window._chat_execution
    if execution.busy or window._delegated_execution.waiter.active:
        return False
    for handle in execution._handles.values():
        if not handle.finished.is_set() or handle.thread.isRunning():
            return False
    external = execution.external
    if external is not None and (not external.closed.is_set() or
            external._cleanup_thread is not None and external._cleanup_thread.is_alive()):
        return False
    return True
