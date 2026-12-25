"""Pass host-observed task identity to settings writers without changing previews."""
from contextlib import contextmanager


@contextmanager
def settings_action_origin(workspace, request):
    if not request.kind.startswith("settings."):
        yield
        return
    from settings_modules.change_history import settings_change
    state = workspace._task_state
    identity = getattr(state, "execution_identity", {})
    with settings_change(actor="agent", session_id=workspace.store.session_id,
            task_id=state.task_id, turn_id=getattr(state.request, "request_id", ""),
            action_id=request.request_id, model=identity.get("model", ""),
            backend=identity.get("backend", "")):
        yield
