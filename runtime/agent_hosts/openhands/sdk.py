"""Lazy, finite SDK imports shared by Screph Code and the application agent."""

import importlib
import os


def load_core_primitives():
    os.environ.setdefault("OPENHANDS_SUPPRESS_BANNER", "1")
    llm = importlib.import_module("openhands.sdk.llm")
    agent = importlib.import_module("openhands.sdk.agent.agent")
    context = importlib.import_module("openhands.sdk.context.agent_context")
    conversation = importlib.import_module("openhands.sdk.conversation.impl.local_conversation")
    responses = importlib.import_module("openhands.sdk.conversation.response_utils")
    state = importlib.import_module("openhands.sdk.conversation.state")
    tool = importlib.import_module("openhands.sdk.tool")
    event = importlib.import_module("openhands.sdk.event")
    return {
        "LLM": importlib.import_module("openhands.sdk.llm.llm").LLM,
        "Agent": agent.Agent,
        "AgentContext": context.AgentContext,
        "LocalConversation": conversation.LocalConversation,
        "ConversationState": state.ConversationState,
        "ConversationExecutionStatus": state.ConversationExecutionStatus,
        "get_agent_final_response": responses.get_agent_final_response,
        "Message": llm.Message,
        "TextContent": llm.TextContent,
        "Tool": tool.Tool,
        "ActionEvent": event.ActionEvent,
        "AgentErrorEvent": event.AgentErrorEvent,
        "MessageEvent": event.MessageEvent,
        "ObservationEvent": event.ObservationEvent,
        "SystemPromptEvent": event.SystemPromptEvent,
    }
