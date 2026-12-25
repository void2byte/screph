"""OpenHands skill reads require a fresh host-issued conversation lease."""

from contextlib import contextmanager
import json
from threading import RLock
from typing import Literal

from pydantic import Field
from openhands.sdk.tool import Action, Observation, ToolAnnotations, ToolDefinition, ToolExecutor, register_tool


_leases = {}
_lock = RLock()


@contextmanager
def skill_tool_lease(conversation_id, turn):
    key = str(conversation_id)
    with _lock:
        if key in _leases:
            raise ValueError("A skills lease already owns this conversation")
        _leases[key] = turn
    try:
        yield turn
    finally:
        with _lock:
            if _leases.get(key) is turn:
                del _leases[key]
        turn.close()


class SkillAction(Action):
    command: Literal["list", "read"]
    skill_ref: str = Field(default="", description="Opaque skill reference from the current turn's catalog")
    relative_path: str = Field(default="", description="Optional supporting text path within that skill")


class SkillObservation(Observation):
    pass


class SkillExecutor(ToolExecutor):
    def __init__(self, conversation_id, turn):
        self.conversation_id, self.turn = str(conversation_id), turn

    def __call__(self, action, conversation=None):
        with _lock:
            active = _leases.get(self.conversation_id) is self.turn
        if not active or str(getattr(conversation, "id", "")) != self.conversation_id:
            return SkillObservation.from_text("skill_lease_closed", is_error=True)
        try:
            arguments = {"command": action.command}
            if action.skill_ref:
                arguments["skill_ref"] = action.skill_ref
            if action.relative_path:
                arguments["relative_path"] = action.relative_path
            payload = self.turn.call(arguments)
            return SkillObservation.from_text(json.dumps(payload, ensure_ascii=False))
        except (ValueError, OSError, RuntimeError) as exc:
            return SkillObservation.from_text(str(getattr(exc, "code", "skill_read_rejected")), is_error=True)


class SkillTool(ToolDefinition):
    name = "screph_skills"

    @classmethod
    def create(cls, conv_state):
        with _lock:
            turn = _leases.get(str(conv_state.id))
        if turn is None:
            raise ValueError("A current skills lease is required")
        return [cls(
            description="List or read enabled skills and supporting text. This tool never executes commands or changes permissions.",
            action_type=SkillAction, observation_type=SkillObservation,
            annotations=ToolAnnotations(readOnlyHint=True),
            executor=SkillExecutor(conv_state.id, turn),
        )]


register_tool(SkillTool.name, SkillTool)
