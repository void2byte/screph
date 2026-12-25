from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from openhands.sdk.tool import (
    Action,
    DeclaredResources,
    Observation,
    ToolAnnotations,
    ToolDefinition,
    ToolExecutor,
    register_tool,
)

from ..agent_ide import AgentIdeActionRequest, AgentIdeActionRequestStore


if TYPE_CHECKING:
    from openhands.sdk.conversation.state import ConversationState


class ScrephActionRequestAction(Action):
    command: Literal["create", "list", "get"] = Field(
        default="create",
        description=(
            "Create a new request, list this conversation's requests, or get "
            "one request by request_id."
        ),
    )
    request_id: str = Field(
        default="",
        description="Required for command=get.",
    )
    target: Literal["user", "ai_agent", "screph"] = Field(
        default="user",
        description=(
            "Who should handle the request: the IDE user, Screph agent, "
            "or a typed Screph application action."
        )
    )
    request_kind: Literal[
        "question", "approval", "consultation", "action"
    ] = Field(
        default="question",
        description=(
            "Use question/approval for the user, consultation for Screph agent, "
            "and action for a typed Screph application request."
        )
    )
    title: str = Field(default="", max_length=160)
    prompt: str = Field(default="", max_length=8_000)
    action_kind: str = Field(
        default="",
        description=(
            "Required for request_kind=action. Must be an existing dotted Screph "
            "action "
            "identifier; this tool does not execute it."
        ),
    )
    payload: dict[str, Any] = Field(
        default_factory=dict,
        description="Bounded JSON input proposed for the host action.",
    )
    requires_confirmation: bool = Field(
        default=True,
        description=(
            "Whether the eventual host action must be explicitly confirmed. "
            "Screph policy may require confirmation regardless of this hint."
        ),
    )


class ScrephActionRequestObservation(Observation):
    request_id: str
    status: str
    target: str
    request_kind: str
    action_kind: str = ""
    records: list[dict[str, Any]] = Field(default_factory=list)


class ScrephActionRequestExecutor(
    ToolExecutor[ScrephActionRequestAction, ScrephActionRequestObservation]
):
    def __init__(
        self,
        *,
        store_path: Path,
        session_id: str,
        conversation_id: str,
    ) -> None:
        self.store = AgentIdeActionRequestStore(store_path)
        self.session_id = str(session_id or "").strip()
        self.conversation_id = str(conversation_id or "").strip()

    def __call__(
        self,
        action: ScrephActionRequestAction,
        conversation=None,  # noqa: ARG002
    ) -> ScrephActionRequestObservation:
        if action.command == "list":
            records = self.store.list_records(
                session_id=self.session_id,
                conversation_id=self.conversation_id,
                targets=("user", "ai_agent", "screph"),
            )[-20:]
            payloads = [record.as_dict() for record in records]
            return ScrephActionRequestObservation.from_text(
                text=f"Action requests in this conversation: {len(payloads)}.",
                request_id="",
                status="listed",
                target="",
                request_kind="",
                records=payloads,
            )
        if action.command == "get":
            try:
                record = self.store.get(action.request_id)
                if (
                    record.request.session_id != self.session_id
                    or record.request.conversation_id != self.conversation_id
                    or record.request.target == "feedback"
                ):
                    raise ValueError("action request belongs to another conversation")
            except Exception as exc:
                return ScrephActionRequestObservation.from_text(
                    text=f"Action request is unavailable: {exc}",
                    is_error=True,
                    request_id=str(action.request_id or ""),
                    status="failed",
                    target="",
                    request_kind="",
                )
            return ScrephActionRequestObservation.from_text(
                text=f"Action request {record.request.request_id}: {record.status}.",
                request_id=record.request.request_id,
                status=record.status,
                target=record.request.target,
                request_kind=record.request.kind,
                action_kind=record.request.action_kind,
                records=[record.as_dict()],
            )
        try:
            request = AgentIdeActionRequest.create(
                session_id=self.session_id,
                conversation_id=self.conversation_id,
                target=action.target,
                kind=action.request_kind,
                title=action.title,
                prompt=action.prompt,
                action_kind=action.action_kind,
                payload=action.payload,
                requires_confirmation=action.requires_confirmation,
            )
            record = self.store.submit(request)
        except Exception as exc:
            return ScrephActionRequestObservation.from_text(
                text=f"Action request was not published: {exc}",
                is_error=True,
                request_id="",
                status="failed",
                target=str(action.target or ""),
                request_kind=str(action.request_kind or ""),
                action_kind=str(action.action_kind or ""),
                records=[],
            )
        return ScrephActionRequestObservation.from_text(
            text=(
                f"Published request {record.request.request_id} for "
                f"{record.request.target}. The request is pending; no host action "
                "has been executed."
            ),
            request_id=record.request.request_id,
            status=record.status,
            target=record.request.target,
            request_kind=record.request.kind,
            action_kind=record.request.action_kind,
            records=[record.as_dict()],
        )


SCREPH_ACTION_REQUEST_TOOL_DESCRIPTION = """Request feedback or a host action.

This tool creates and reads durable requests in the current Screph Code
session. It never executes a Screph action and never treats a request as
approved. Use command=create
when progress requires one of these explicit boundaries:

- a question or approval from the IDE user;
- a consultation with Screph agent;
- a typed Screph application action that must pass the normal agent
  preview, permission and confirmation flow.

The created status is pending. Tell the user what is needed and stop or
continue only with independent work; do not invent a response. On a later turn,
use command=get or command=list to read the real user/agent resolution.
"""


class ScrephActionRequestTool(
    ToolDefinition[ScrephActionRequestAction, ScrephActionRequestObservation]
):
    name = "screph_request_action"

    def declared_resources(self, action: Action) -> DeclaredResources:
        if not isinstance(action, ScrephActionRequestAction):
            raise TypeError(
                f"Expected ScrephActionRequestAction, got {type(action).__name__}"
            )
        return DeclaredResources(
            keys=(
                f"screph-action-request:{action.request_id or action.target}",
            ),
            declared=True,
        )

    @classmethod
    def create(
        cls,
        conv_state: "ConversationState",
        *,
        store_path: str,
        session_id: str,
        conversation_id: str,
    ) -> Sequence["ScrephActionRequestTool"]:
        del conv_state
        return [
            cls(
                description=SCREPH_ACTION_REQUEST_TOOL_DESCRIPTION,
                action_type=ScrephActionRequestAction,
                observation_type=ScrephActionRequestObservation,
                annotations=ToolAnnotations(
                    title="screph_request_action",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=ScrephActionRequestExecutor(
                    store_path=Path(store_path),
                    session_id=session_id,
                    conversation_id=conversation_id,
                ),
            )
        ]


register_tool(ScrephActionRequestTool.name, ScrephActionRequestTool)
