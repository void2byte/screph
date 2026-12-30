"""Ephemeral read/approval references to the existing canonical history owner."""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
from uuid import uuid4
import weakref

from jsonschema import Draft202012Validator, ValidationError

from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectOperationStatus, ProjectUndoService,
)


_REF = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
_REVISION = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
INSPECT_HISTORY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"offset": {"type": "integer", "minimum": 0},
                   "expected_revision": _REVISION},
}
MOVE_HISTORY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"history_ref": _REF, "expected_revision": _REVISION,
                   "entry_id": {"type": "string", "minLength": 1, "maxLength": 128}},
    "required": ["history_ref", "expected_revision", "entry_id"],
}


@dataclass(frozen=True)
class _Inspection:
    owner: object
    adapter: object
    key: object
    navigation_revision: int
    canvas_revision: object
    revision: str
    state: dict


@dataclass(frozen=True)
class _Preview:
    direction: str
    arguments: dict
    inspection: _Inspection
    target_entry_id: str
    payload: dict


def _author(author):
    return f"{author.kind.value}: {author.name}" if author.name else author.kind.value


class CanvasHistoryOutcomeError(Exception):
    """Execution was entered; absence of a receipt does not prove no effect."""

    def __init__(self, code, details):
        super().__init__(code)
        self.code = code
        self.details = details


class CanvasHistoryState:
    """Store bounded leases, never snapshots or commands for another history."""

    CACHE_LIMIT = 32
    PAGE_SIZE = 50

    def __init__(self, canvas, element_commands):
        self.canvas = canvas
        self.element_commands = element_commands
        self._inspections = OrderedDict()
        self._previews = OrderedDict()
        self._applying = False

    def _capture(self):
        history = getattr(self.canvas.main_window_logic, "project_undo_service", None)
        if not isinstance(history, ProjectUndoService):
            raise ElementCommandError("history_unavailable", "Canonical project history is unavailable.")
        revision = self.element_commands.capture_turn_revision()
        entries = history.entries()
        index = history.stack.index()
        manager = getattr(self.canvas, "data_manager", None) or getattr(self.canvas.main_window_logic, "data_manager", None)
        state = {
            "project_id": getattr(manager, "current_project_id", None),
            "project_path": str(self.canvas.current_project_file_path or ""),
            "history_key": asdict(history.adapter.key),
            "project_generation": history.project_generation,
            "navigation_revision": history.navigation_revision,
            "canvas_revision": revision.digest,
            "current_entry_id": history.current_entry_id(), "index": index,
            "can_undo": history.can_undo, "can_redo": history.can_redo,
            "quarantined": history.is_quarantined,
            "undo_entry_id": entries[index].entry_id if history.can_undo else None,
            "redo_entry_id": entries[index + 1].entry_id if history.can_redo else None,
            "entries": [{"entry_id": item.entry_id, "index": item.index, "label": item.label,
                         "state_kind": item.state_kind, "is_clean": item.is_clean,
                         **({"authors": [_author(author) for author in item.authors]} if item.authors else {})}
                        for item in entries],
        }
        digest = hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        return _Inspection(weakref.ref(history), weakref.ref(history.adapter), history.adapter.key,
                           history.navigation_revision, revision, digest, state)

    def inspect(self, arguments):
        _validate(arguments, INSPECT_HISTORY_SCHEMA)
        offset = arguments.get("offset", 0)
        if offset and "expected_revision" not in arguments:
            raise ElementCommandError("invalid_arguments", "Further history pages require expected_revision.")
        captured = self._capture()
        if arguments.get("expected_revision", captured.revision) != captured.revision:
            raise ElementCommandError("history_stale", "History changed before this page was read.")
        reference = uuid4().hex
        self._remember(self._inspections, reference, captured)
        output = deepcopy(captured.state)
        rows = output.pop("entries")
        output.update(history_ref=reference, revision=captured.revision,
            entries=rows[offset:offset + self.PAGE_SIZE], total_count=len(rows), offset=offset,
            next_offset=offset + self.PAGE_SIZE if offset + self.PAGE_SIZE < len(rows) else None)
        return output

    def _require_current(self, captured):
        current = self._capture()
        if (captured.owner() is not current.owner() or captured.adapter() is not current.adapter()
                or captured.revision != current.revision
                or not captured.canvas_revision.matches(current.canvas_revision)):
            raise ElementCommandError("history_stale", "The project or exact history changed after inspection.")
        return current

    def prepare(self, direction, arguments):
        _validate(arguments, MOVE_HISTORY_SCHEMA)
        captured = self._inspections.get(arguments["history_ref"])
        if captured is None:
            raise ElementCommandError("history_read_required", "Inspect the current project history first.")
        if arguments["expected_revision"] != captured.revision:
            raise ElementCommandError("history_stale", "The requested revision is not the inspected history.")
        self._require_current(captured)
        state = captured.state
        if not state[f"can_{direction}"] or arguments["entry_id"] != state[f"{direction}_entry_id"]:
            raise ElementCommandError("history_step_unavailable", "Only the exact adjacent history step may be reviewed.")
        index = state["index"]
        target = state["entries"][index + (-1 if direction == "undo" else 1)]
        operation = state["entries"][index if direction == "undo" else index + 1]
        payload = {"operation": direction, "history_ref": arguments["history_ref"],
            "revision": captured.revision, "history_key": deepcopy(state["history_key"]),
            "project_id": state["project_id"], "project_generation": state["project_generation"],
            "entry_id": operation["entry_id"], "label": operation["label"],
            "from_entry_id": state["current_entry_id"], "to_entry_id": target["entry_id"],
            "requires_confirmation": True}
        token = uuid4().hex
        self._remember(self._previews, token, _Preview(direction, deepcopy(dict(arguments)),
            captured, target["entry_id"], payload))
        return token, deepcopy(payload)

    def apply(self, token, direction, arguments):
        if self._applying:
            raise ElementCommandError("busy", "A reviewed history move is already applying.")
        plan = self._previews.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Prepare a new history preview.")
        _validate(arguments, MOVE_HISTORY_SCHEMA)
        if direction != plan.direction or dict(arguments) != plan.arguments:
            raise ElementCommandError("preview_mismatch", "History action differs from its reviewed proposal.")
        self._require_current(plan.inspection)
        history = plan.inspection.owner()
        self._applying = True
        try:
            receipt = {**deepcopy(plan.payload), "requires_confirmation": False,
                       "moved": None, "receipt_complete": False, "retry_safe": False}
            try:
                result = history.reviewed_move(direction, expected_key=plan.inspection.key,
                    expected_revision=plan.inspection.navigation_revision,
                    expected_entry_id=arguments["entry_id"],
                    validate_current=lambda: self._require_current(plan.inspection))
                status = result.status
                if not isinstance(status, ProjectOperationStatus):
                    raise ValueError("Invalid history owner status")
            except Exception:
                raise CanvasHistoryOutcomeError("history_outcome_unknown",
                    {**receipt, "quarantined": history.is_quarantined}) from None
            if status is ProjectOperationStatus.REJECTED:
                raise ElementCommandError("history_owner_rejected", result.message)
            receipt.update(owner_status=status.value, quarantined=history.is_quarantined)
            if status in {ProjectOperationStatus.FAILED, ProjectOperationStatus.QUARANTINED}:
                raise CanvasHistoryOutcomeError("history_owner_failed", receipt)
            if status is not ProjectOperationStatus.MOVED:
                raise CanvasHistoryOutcomeError("history_outcome_unknown", receipt)
            try:
                current_entry_id = history.current_entry_id()
                if current_entry_id != plan.target_entry_id:
                    try:
                        history.quarantine_document("Reviewed history navigation did not reach its approved entry")
                    finally:
                        raise CanvasHistoryOutcomeError("history_outcome_unknown",
                            {**receipt, "quarantined": history.is_quarantined,
                             "postcondition_verified": False})
                receipt.update(moved=True, current_entry_id=current_entry_id,
                               navigation_revision=history.navigation_revision)
                receipt["canvas_revision"] = self.element_commands.capture_turn_revision().digest
            except CanvasHistoryOutcomeError:
                raise
            except Exception:
                raise CanvasHistoryOutcomeError("history_outcome_unknown", receipt) from None
            return {**receipt, "receipt_complete": True}
        finally:
            self._applying = False

    def discard(self, token):
        self._previews.pop(token, None)

    def _remember(self, cache, key, value):
        cache[key] = value
        while len(cache) > self.CACHE_LIMIT:
            cache.popitem(last=False)


def _validate(arguments, schema):
    try:
        Draft202012Validator(schema).validate(arguments)
        json.dumps(arguments, allow_nan=False)
    except (ValidationError, ValueError, TypeError):
        raise ElementCommandError("invalid_arguments", "Invalid history tool arguments.") from None
