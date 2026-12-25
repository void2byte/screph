"""Small backend port, independent of any provider's wire protocol."""

from dataclasses import dataclass, field
from typing import Any, Protocol

IN_SCREPH, IN_OWN_APPLICATION = "screph", "own_application"  # where an agent works
# who pays for the model
API_KEY, CHATGPT_ACCOUNT, OPENCODEX, OWN_APPLICATION = "api_key", "chatgpt", "opencodex", "own_application"
IN_TURN, BETWEEN_STEPS, NEXT_CALL = "turn", "step", "call"  # when it reads a message written while it works


@dataclass(frozen=True)
class BackendDescriptor:
    """In what the agents differ for a person who chooses one. The windows put it into words."""

    id: str
    title: str
    place: str
    payments: tuple[str, ...]
    reads_messages: str
    images: bool  # it is shown images of Screph, when the person allows it
    subagents: bool  # it can give parts of a task to Screph's own agent, each in a dialogue of its own


SCREPH_LOOP = BackendDescriptor("custom", "Screph", IN_SCREPH, (API_KEY, CHATGPT_ACCOUNT), IN_TURN,
                                images=True, subagents=True)
OPENHANDS = BackendDescriptor("openhands", "OpenHands", IN_SCREPH, (API_KEY,), BETWEEN_STEPS,
                              images=True, subagents=True)
CODEX = BackendDescriptor("codex", "Codex", IN_SCREPH, (CHATGPT_ACCOUNT, OPENCODEX), IN_TURN,
                          images=True, subagents=True)
SCREPH_BACKENDS = (SCREPH_LOOP, OPENHANDS, CODEX)
# Claude Code, Codex and others in their own applications; ``conversations.store`` keeps this id.
# It calls Screph's own agent only when that one is switched on and the person asks for it, so that is no ability.
CONNECTED_AGENT = BackendDescriptor("external", "", IN_OWN_APPLICATION, (OWN_APPLICATION,), NEXT_CALL,
                                    images=True, subagents=False)


@dataclass(frozen=True)
class BackendRunContext:
    backend_id: str
    model_id: str = ""
    # GUI-issued binding authority. Never serialized into model input or audit.
    conversation: Any = field(default=None, repr=False, compare=False)
    profile_id: str = ""


class AgentBackend(Protocol):
    descriptor: BackendDescriptor

    def run(self, request, *, runtime, context, progress_callback=None,
            stream_delta_callback=None, usage_callback=None, should_stop=None, tool_dispatcher=None): ...
