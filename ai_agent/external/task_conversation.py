"""The conversation which a task of a connected agent belongs to (ADR-051, sections 4 and 5).

The broker, the server of the task and its window ask here whether a change may begin and tell what
became of it. The rules and the file are those of ``ai_agent.conversations.service``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from project_core.locking import LockUnavailableError

from ..conversations.message_log import MessageRefused
from ..conversations.service import ConversationService
from .activity import external_agent_activity
from .message_tools import marked, refusal
from .refusals import ControlRefusal, held_file


def leader_last_seen(service: ConversationService, conversation_id: str) -> dict:
    """When the client which leads the conversation gave its last sign of life."""
    leader = service.holder(conversation_id)["session"]
    return next(({"agent_last_seen": row.last_seen.astimezone().isoformat(timespec="seconds")}
                 for row in external_agent_activity().sessions() if row.session == leader), {})


@dataclass(frozen=True)
class TaskConversation:
    service: ConversationService
    id: str
    task_id: str
    # Who led the conversation when a client process came to the server of the task, by session of the client.
    _led_by: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    on_work: Callable | None = field(default=None, compare=False, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        leader = self.service.holder(self.id)["session"]
        self._led_by[leader] = leader

    def require_leader(self, client) -> None:
        """Any thread. Only the leader gets the address of the task's server, so another process which comes
        there works for that agent; when the conversation gets another leader, both have lost it."""
        leader = self.service.holder(self.id)
        if client.session and self._led_by.setdefault(client.session, leader["session"]) != leader["session"]:
            refused = refusal(MessageRefused("conversation_in_use", conversation_id=self.id, agent=leader["name"]))
            refused.details.update(leader_last_seen(self.service, self.id))
            raise refused

    def marked(self, answer, client):
        """An answer of the task's own server, which a client can call beside the application's one."""
        if self.on_work is not None:
            self.on_work(self.id, client, answer)
        return marked(answer, self.service, client, self.id)

    def begin_change(self, client) -> None:
        """Worker thread, before an action which can change the project. Raises ``ControlRefusal``."""
        self.require_leader(client)
        try:
            self.service.begin_change(self.task_id)
        except MessageRefused as refused:
            raise refusal(refused) from refused
        except LockUnavailableError as busy:
            raise ControlRefusal("agent.control.busy", **held_file()) from busy

    def change_refusal(self, client=None) -> ControlRefusal | None:
        """GUI thread, right before the change: the person may have stopped the agent meanwhile or given the
        conversation to another one. Without ``client`` the person has allowed the change in the window."""
        refused = self.service.change_refusal(self.task_id)
        if refused is not None:
            return refusal(refused)
        try:
            if client is not None:
                self.require_leader(client)
        except ControlRefusal as in_use:
            return in_use
        return None

    def record_change(self, action: str, status: str, *, begins: bool = False) -> None:
        """What became of a change; it is written soon after. ``begins``: nobody has called ``begin_change``."""
        self.service.post(self.service.record_change, self.task_id, action, status, begins=begins)

    def record_decision(self, *, applied: bool) -> None:
        """The person allowed or refused the action which this task proposed."""
        self.service.post(self.service.decide, self.task_id, applied=applied)


__all__ = ["TaskConversation", "leader_last_seen"]
