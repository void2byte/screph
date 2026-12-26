"""One turn-scoped tool boundary backed by the existing application owners."""

from __future__ import annotations

from copy import deepcopy
from base64 import b64encode
import json
import threading

from ..adapters.user_input import REQUEST_USER_INPUT_ACTION
from ..chat.tool_session import ToolCallCancelled, ToolCallUnfinished, ToolExecution
from ..conversations.message_log import MessageRefused


class AgentApplicationToolService:
    """Engine-independent access to the GUI-issued session, schemas and guards.

    The dispatcher owns live validation and preview creation. This service owns
    admission for this agent run and pauses every backend at the first proposal.
    It cannot apply a proposal; that remains the existing user review flow.
    """

    def __init__(self, dispatcher, *, policy, should_stop=None):
        self.dispatcher, self.policy = dispatcher, policy
        self.should_stop = should_stop
        self._lock = threading.RLock()
        self._closed = False
        self.catalog = deepcopy(dispatcher.catalog) if dispatcher is not None else []
        self.proposals = ()
        self.proposal_message = ""
        self.observations = []
        self.calls = 0
        self.skills = None

    def read_skills(self, arguments):
        with self._lock:
            self._require_active()
            if self.skills is None:
                raise ValueError("Skills are unavailable in this turn")
            self.calls += 1
            return self.skills.call(arguments)

    def invoke(self, name: str, arguments: dict):
        with self._lock:
            self._require_active()
            if self.dispatcher is None or name not in {row["name"] for row in self.catalog}:
                # Changing competence replaces the catalog. A stale tool call is
                # recoverable, not a revoked lease or a transport failure.
                self.calls += 1
                return ToolExecution({
                    "status": "blocked", "error_code": "agent.tool_not_allowed",
                    "message": (
                        "Interactive questions are unavailable for this task in every domain. "
                        "Continue the authorized work and report any remaining blocker in the final answer."
                        if name == REQUEST_USER_INPUT_ACTION else
                        "This tool is not in the active catalog. Read screph_catalog; "
                        "use agent.use_competence to select its domain, then retry. "
                        "No application change was made."
                    ),
                })
            if not isinstance(arguments, dict):
                raise ValueError("Tool arguments must be an object.")
            try:
                execution = self.dispatcher.invoke(name, arguments)
            except MessageRefused as refused:
                execution = ToolExecution({
                    "status": "blocked", "error_code": f"agent.{refused.code}",
                    "message": "Not done: the user has withdrawn a message you were given. "
                               "You learn which one at your next step; then go on without it.",
                })
            self.calls += 1
            if execution.catalog is not None:
                self.catalog = deepcopy(execution.catalog)
            self.proposals = tuple(execution.proposed_actions)
            self.proposal_message = str(execution.payload.get("message") or "") if self.proposals else ""
            self.observations.extend(getattr(execution, "observations", ()))
            return execution

    def call(self, name: str, arguments: dict) -> dict:
        execution = self.invoke(name, arguments)
        return deepcopy(dict(execution.payload))

    def call_content(self, name: str, arguments: dict):
        """Deliver binary tool output through the native engine's image channel."""
        from runtime.agent_hosts.mcp_server import McpToolResult
        from ..chat.tool_images import tool_image_png
        from ..chat.transient_images import AgentImageError

        with self._lock:
            execution = self.invoke(name, arguments)
            payload = deepcopy(dict(execution.payload))
            content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, allow_nan=False)}]
            if execution.images:
                if not self.policy.allow_images:
                    raise AgentImageError("agent.images_disabled")
                try:
                    if execution.images_from_attachments:
                        self.validate_images()
                    content.extend({"type": "image", "data": b64encode(tool_image_png(image)).decode("ascii"),
                                    "mimeType": "image/png"} for image in execution.images)
                    self._require_active()
                    if execution.images_from_attachments:
                        self.validate_images()
                except ToolCallCancelled as exc:
                    raise ToolCallUnfinished() from exc  # Only the image check did not run: the action did.
            return McpToolResult(content=content)

    def describe_catalog(self) -> dict:
        with self._lock:
            self._require_active()
            return {"tools": deepcopy(list(self.catalog))}

    def _require_active(self):
        if self._closed or self.proposals or self.should_stop and self.should_stop():
            raise ToolCallCancelled("The application tool lease has ended or is awaiting review.")

    def validate_images(self):
        if self.dispatcher is None:
            raise ValueError("Image source validation is unavailable.")
        self.dispatcher.validate_images()

    def close(self):
        # Never call QObject cancellation from an MCP worker. Its GUI owner
        # revokes previews on Stop, context changes and window destruction.
        with self._lock:
            self._closed = True
            if self.skills is not None:
                self.skills.close()
