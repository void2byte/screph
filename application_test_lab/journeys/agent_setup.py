"""Choose the real workspace engine and a fresh chat for external journeys."""

from .base import PrerequisiteUnavailable
from .llm_services import account_ready, selected


def attach_sequence_samples(ex, window):
    """Choose bounded samples through the visible composer menu."""
    from ..agent_composer import activate_composer_action
    attachment = window.views.frame_attachment
    yield from activate_composer_action(ex, window, attachment.sequence_action)
    yield ex.wait(lambda: len(attachment.frames) == 3 or bool(attachment._error_code),
                  "Three local sequence samples completed preparation", 30)
    if attachment._error_code or len(attachment.frames) != 3:
        raise AssertionError("Sequence samples could not be attached: " + attachment._error_code)
    return attachment.frames


def prepare_agent(ex, *, require_image=False):
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from ai_agent.conversations.store import ConversationStore

    backend = ex.parameters["backend"]
    if backend == "openhands":
        raise PrerequisiteUnavailable("OpenHands agent loops have no Test Lab budget adapter; inference was not dispatched")
    service, profile, model = selected(ex, role="agent")
    if backend == "codex" and profile.kind != "chatgpt":
        raise PrerequisiteUnavailable("Native Codex qualification requires an explicitly selected ChatGPT profile")
    yield from account_ready(ex, service, profile, model, image=require_image)
    for key, value in (("profile_id", profile.id), ("model_id", model)):
        ex.preserve_setting(f"llm.roles.agent.{key}", value)
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.agent.default_backend", backend)
    window = open_selector_agent_workspace(ex.selector)
    ex.defer(window.close)
    yield ex.wait(lambda: not window.is_chat_busy(),
                  "Previous Agent turn reached idle before starting a new conversation", 45)
    previous_session_id = window.store.session_id
    controls = window.views.conversation_controls
    window.views.history_panel.new_button.click()
    yield ex.wait(lambda: window.store.session_id != previous_session_id and not window.is_chat_busy(),
                  "Agent created a fresh conversation", 10)
    index = controls.backend.findData(backend)
    controls.backend.setCurrentIndex(index)
    controls.backend.activated.emit(index)
    if backend == "codex":
        # The model control belongs to the native conversation, not the Custom
        # role picker. Do not allow the account's ordinary default to pick Astra.
        index = controls.model.findData(model)
        if index < 0:
            raise PrerequisiteUnavailable("The native agent model is absent from the account catalog")
        controls.model.setCurrentIndex(index)
        controls.model.activated.emit(index)
    binding = ConversationStore(window.store).read()
    ex.check("Workspace uses the selected engine and a fresh conversation", backend, binding["backend_id"],
             matches=window.store.session_id != previous_session_id
                     and not window.store.load_messages(limit=1)
                     and binding["backend_id"] == backend and not binding["native_thread_id"] and
                     (backend != "codex" or (binding["model_id"] == model and binding["profile_id"] == "chatgpt")))
    ex.final_evidence.update(backend=backend, model=model, agent_session_id=window.store.session_id)
    return window
