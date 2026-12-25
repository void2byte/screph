"""Explicit choice of chat presentation, independent from embedded LLM binding."""

from ai_agent.settings_schema import DEFAULT_EXECUTION_SURFACE


def selected_surface(settings, *, conversation=None):
    if conversation is not None:
        from ai_agent.conversations.store import ConversationStore
        surface = ConversationStore(conversation).read().get("execution_surface", "")
        if surface:
            return surface
    value = settings.get_setting("ai_agent.agent.execution_surface", DEFAULT_EXECUTION_SURFACE)
    if value not in {"embedded", "codex_desktop"}:
        raise ValueError("agent.invalid_execution_surface")
    return value


def select_surface(settings, value, *, conversation=None):
    if value not in {"embedded", "codex_desktop"}:
        raise ValueError("agent.invalid_execution_surface")
    if conversation is not None:
        from ai_agent.conversations.store import ConversationStore
        binding = ConversationStore(conversation)
        if binding.read().get("execution_surface"):
            binding.select_execution_surface(value)
            return
    if settings.set_setting("ai_agent.agent.execution_surface", value) is False:
        raise ValueError("agent.execution_surface_not_saved")
