"""Program evidence and an optional isolated replay for the existing MCP host."""

from collections.abc import Callable, Mapping
import json
from threading import Lock

from .mcp_server import McpToolResult, McpToolSpec
from runtime.program.history import HistoryError, HistoryView, compare_steps
from runtime.program.review import review_recording


def _tool(name, description, properties, required=()):
    return McpToolSpec(name, description, {"type": "object", "properties": properties,
                                          "required": list(required), "additionalProperties": False})


def _validate_args(catalog, name, arguments):
    schema = next((tool.input_schema for tool in catalog if tool.name == name), None)
    if schema is None:
        raise HistoryError("history.tool_unavailable")
    if (not isinstance(arguments, Mapping) or not set(schema["required"]) <= arguments.keys()
            or not arguments.keys() <= schema["properties"].keys()):
        raise ValueError("history.invalid_query")


def _key():
    return {"type": "string", "minLength": 1, "maxLength": 256}


def _page():
    return {"after": {"type": "integer", "minimum": 0, "maximum": 2**63 - 1},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100}}


def _evidence_tools():
    return (
        _tool("program.step", "Read the evidence for one decision, including every verification.",
              {**_page(), "step_id": _key()}, ("step_id",)),
        _tool("program.events", "Read events in order. Pass the last cursor as after for the next page.", _page()),
    )


class ProgramHistoryTools:
    """Bind for the lifetime of an authorized lease. No path, execution or device argument."""

    def __init__(self, original: HistoryView, *, candidate: HistoryView | None = None,
                 review_changes: Mapping[str, str] | None = None,
                 replay: Callable[[HistoryView, str], tuple[HistoryView, str]] | None = None):
        if review_changes is not None and candidate is None:
            raise ValueError("review.candidate_required")
        self._changes = dict(review_changes) if review_changes is not None else None
        self._original = original
        self._candidate = candidate
        self._replay = replay
        self._replaying = Lock()

    def catalog(self):
        key = _key()
        tools = [
            _tool("program.steps", "List decisions of the assigned run, optionally only pending incidents.",
                  {**_page(), "incidents": {"type": "boolean"}}),
            *_evidence_tools(),
        ]
        if self._candidate is not None:
            tools.append(_tool("program.compare", "Compare against the assigned test run.",
                               {"step_id": key, "candidate_step_id": key}, ("step_id", "candidate_step_id")))
            if self._changes is not None:
                tools.append(_tool("program.review", "Validate two offline recordings against owner-pinned versions.",
                                   {"step_id": key, "candidate_step_id": key}, ("step_id", "candidate_step_id")))
        if self._replay is not None:
            tools.append(_tool("program.replay", "Reproduce a step with the owner's offline fixture. No live input.",
                               {"step_id": key}, ("step_id",)))
        return tuple(tools)

    def _compare_replay(self, step_id):
        if not self._replaying.acquire(blocking=False):
            raise HistoryError("history.replay_busy")
        try:
            self._original.step(step_id, limit=1)
            try:
                replay, sample = self._replay(self._original, step_id)
            except Exception as error:
                raise HistoryError("history.replay_failed") from error
            if replay.run_id == self._original.run_id:
                raise HistoryError("history.replay_not_isolated")
            return dict(run_id=replay.run_id, **compare_steps(self._original, step_id, replay, sample))
        finally:
            self._replaying.release()

    def call(self, name, arguments):
        try:
            _validate_args(self.catalog(), name, arguments)
            if name == "program.steps":
                result = self._original.steps(**arguments)
            elif name == "program.step":
                result = self._original.step(**arguments)
            elif name == "program.events":
                result = self._original.events(**arguments)
            elif name == "program.compare" and self._candidate is not None:
                result = compare_steps(self._original, candidate=self._candidate, **arguments)
            elif name == "program.review" and self._changes is not None:
                result = review_recording(self._original, candidate=self._candidate, expected_changes=self._changes,
                                          **arguments)
            elif name == "program.replay" and self._replay is not None:
                result = self._compare_replay(**arguments)
            else:
                raise HistoryError("history.tool_unavailable")
            return McpToolResult.text(json.dumps(result, ensure_ascii=False))
        except (HistoryError, ValueError, TypeError) as error:
            code = str(error) if isinstance(error, HistoryError) else "history.invalid_query"
            return McpToolResult.text(json.dumps({"error": code}), is_error=True)
