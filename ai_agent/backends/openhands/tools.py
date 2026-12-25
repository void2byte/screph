"""Native SDK tools with a live application lease, never serialized authority."""

from contextlib import contextmanager
import json
from threading import RLock

from pydantic import Field
from openhands.sdk.tool import Action, Observation, ToolAnnotations, ToolDefinition, ToolExecutor, register_tool
from openhands.sdk.llm import ImageContent, TextContent

from ...chat.tool_session import ToolCallCancelled

_leases = {}
_lock = RLock()


@contextmanager
def application_tool_lease(conversation_id, service):
    key = str(conversation_id)
    with _lock:
        if key in _leases:
            raise ValueError("This OpenHands conversation is already running")
        _leases[key] = service
    try:
        yield
    finally:
        with _lock:
            del _leases[key]


class CatalogAction(Action):
    pass


class CallAction(Action):
    name: str = Field(description="Exact tool name from screph_catalog")
    arguments: dict = Field(description="Arguments matching that tool's input_schema")


class ApplicationObservation(Observation):
    pass


class ApplicationExecutor(ToolExecutor):
    def __init__(self, conversation_id, service, *, catalog):
        self.conversation_id, self.service, self.catalog = str(conversation_id), service, catalog

    def __call__(self, action, conversation=None):
        with _lock:
            active = _leases.get(self.conversation_id) is self.service
        if not active or str(getattr(conversation, "id", "")) != self.conversation_id:
            return ApplicationObservation.from_text("application_tool_lease_closed", is_error=True)
        try:
            if self.catalog:
                payload = self.service.describe_catalog()
                return ApplicationObservation.from_text(json.dumps(payload, ensure_ascii=False))
            result = self.service.call_content(action.name, action.arguments)
            content = [TextContent(text=part["text"]) if part["type"] == "text" else
                       ImageContent(image_urls=["data:" + part["mimeType"] + ";base64," + part["data"]])
                       for part in result.content]
            return ApplicationObservation(content=content, is_error=result.is_error)
        except ToolCallCancelled:
            return ApplicationObservation.from_text("application_tool_lease_closed", is_error=True)
        except ValueError:
            return ApplicationObservation.from_text("application_tool_rejected: read screph_catalog", is_error=True)
        except Exception:
            return ApplicationObservation.from_text("application_tool_failed", is_error=True)


def _executor(state, *, catalog):
    with _lock:
        service = _leases.get(str(state.id))
    if service is None:
        raise ValueError("An application-issued tool lease is required")
    return ApplicationExecutor(state.id, service, catalog=catalog)


class CatalogTool(ToolDefinition):
    name = "screph_catalog"

    @classmethod
    def create(cls, conv_state):
        return [cls(description="Read available Screph application tools and their current schemas.",
                    action_type=CatalogAction, observation_type=ApplicationObservation,
                    annotations=ToolAnnotations(readOnlyHint=True), executor=_executor(conv_state, catalog=True))]


class CallTool(ToolDefinition):
    name = "screph_call"

    @classmethod
    def create(cls, conv_state):
        return [cls(description="Call an application tool from screph_catalog. Changes prepare a proposal for the host's task and permission policy; stop after a proposal.",
                    action_type=CallAction, observation_type=ApplicationObservation,
                    annotations=ToolAnnotations(readOnlyHint=False), executor=_executor(conv_state, catalog=False))]


register_tool(CatalogTool.name, CatalogTool)
register_tool(CallTool.name, CallTool)
