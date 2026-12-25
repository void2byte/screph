"""Display only answer text from partial structured output using Pydantic Core."""

from __future__ import annotations

from pydantic_core import from_json


class AgentAnswerStream:
    def __init__(self, callback, *, tool_reply: bool = False):
        self.callback = callback
        self.tool_reply = tool_reply
        self.buffer = ""
        self.emitted = ""

    def __call__(self, delta: str) -> None:
        if not self.callback:
            return
        self.buffer += str(delta or "")
        try:
            payload = from_json(
                self.buffer, allow_partial="trailing-strings", allow_inf_nan=False
            )
        except ValueError:
            return
        if not isinstance(payload, dict) or (
            self.tool_reply and payload.get("type") != "answer"
        ):
            return
        answer = payload.get("answer")
        if not isinstance(answer, str) or not answer.startswith(self.emitted):
            return
        delta = answer[len(self.emitted) :]
        self.emitted = answer
        if delta:
            self.callback(delta)
