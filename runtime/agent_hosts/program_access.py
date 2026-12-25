"""An existing MCP host publishes the exact tools granted for one autonomous session."""

import json

from runtime.program.access import AccessError, ProgramAccess
from runtime.program.history import HistoryError

from .mcp_server import McpToolResult
from .program_history import _evidence_tools, _key, _tool, _validate_args


_ACTIONS = {
    "pause": "Hold at the next boundary. Check receipt before assuming the worker is waiting.",
    "advance": "Release just the displayed boundary. Freshness and target checks still apply.",
    "resume": "Release the displayed boundary and continue this session.",
    "stop": "Close future admissions for this session. Does not cancel a dispatched device command.",
}


class ProgramAccessTools:
    """Bind close_callback to access.close on the owner's authenticated loopback lease."""

    def __init__(self, access: ProgramAccess):
        self._access = access

    def catalog(self):
        actions = self._access.actions
        tools = [_tool("program.state", "Read the assigned session, binding, revision and last boundary.", {}),
                 *_evidence_tools()]
        if actions:
            ids = {"command_id": _key(), "correlation_id": _key()}
            tools.append(_tool("program.receipt", "Read the control receipt for this exact request pair.",
                               ids, ids))
            request = {**ids, "run_id": _key(), "session_id": _key(), "attachment_id": _key(),
                       "expected_revision": {"type": "integer", "minimum": 0, "maximum": 2**63 - 1}}
            tools.extend(_tool("program." + action, _ACTIONS[action], request, request) for action in actions)
        return tuple(tools)

    def call(self, name, arguments):
        try:
            _validate_args(self.catalog(), name, arguments)
            read = {"program.state": self._access.state, "program.events": self._access.events,
                    "program.step": self._access.step, "program.receipt": self._access.receipt}
            if name in read:
                result = read[name](**arguments)
            else:
                result = self._access.request(name.removeprefix("program."), **arguments)
            return McpToolResult.text(json.dumps(result, ensure_ascii=False))
        except (AccessError, HistoryError, ValueError, TypeError) as error:
            code = str(error) if isinstance(error, (AccessError, HistoryError)) else "program.invalid_request"
            return McpToolResult.text(json.dumps({"error": code}), is_error=True)
