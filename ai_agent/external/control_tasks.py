"""Bounded receipts for application tasks, separate from reusable Qt views."""
from copy import deepcopy
from dataclasses import dataclass
import json


# Live receipts: the running task and terminal ones whose view is still attached.
MAX_CONTROL_TASKS = 128
MAX_TERMINAL_RECEIPT_BYTES = 65536
# A terminal receipt without a view leaves the live table when it is full and
# stays readable here; the full dialog remains in the task history (history_ref).
MAX_ARCHIVED_TASK_RECEIPTS = 1024
ARCHIVED_RECEIPT_KEYS = ("status", "error_code", "session_id", "task_id", "history_ref",
                         "receipt_truncated")


@dataclass
class ControlledTaskRecord:
    window: object
    surface: str
    conversation_id: str  # who leads this conversation, drives the task
    terminal: dict | None = None
    close_requested: bool = False
    view_state: str = "attached"
    # Display-only facts for the application chrome; never authority.
    objective: str = ""
    execution: str = ""
    mode: str = ""
    client: str = ""  # The name the opening client gave itself, if any.
    started_at: str = ""


def terminal_receipt(state):
    """Keep history authoritative; bounded transport summaries hold no grants."""
    result = deepcopy(state)
    result.pop("connection", None)
    for key in ("window_visible", "window_closed", "draft_pending"):
        result.pop(key, None)
    result["busy"] = False
    result["control_released"] = True
    if len(json.dumps(result, ensure_ascii=True).encode("utf-8")) > MAX_TERMINAL_RECEIPT_BYTES:
        task = result.get("task", {})
        result["task"] = {key: task.get(key) for key in ("task_id", "phase")}
        last = result.get("result")
        if last:
            result["result"] = {key: last.get(key) for key in ("status", "request_id", "error_code")}
            result["result"]["error_code"] = str(last.get("error_code") or "")[:512]
        result["receipt_truncated"] = True
    return result


def evictable(record):
    """Terminal and holding no view: closed, or detached by a later task."""
    return record.terminal is not None and record.window is None


def archived_receipt(record, task_id, instance_id):
    """Compact, grant-free projection kept after the live record is evicted."""
    receipt = {key: deepcopy(record.terminal[key]) for key in ARCHIVED_RECEIPT_KEYS
               if key in record.terminal}
    view_state = "detached" if record.view_state == "detached" else "closed"
    return {**receipt, "busy": False, "drained": True, "control_released": True,
            "archived": True, "objective": record.objective, "surface": record.surface,
            "control_task_id": task_id, "conversation_id": record.conversation_id, "instance_id": instance_id,
            "view": {"state": view_state, "visible": False,
                     "close_requested": record.close_requested,
                     "closed": view_state == "closed",
                     "close_outcome": "closed" if view_state == "closed" else "no_attached_view"}}
