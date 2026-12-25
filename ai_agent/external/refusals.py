"""Why the application refused an external agent and what the agent does next.

The code is the stable contract. The other fields are for the agent which reads
them: they name the task in its way without its number, connection or history.
"""

from datetime import datetime

from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED


class ControlRefusal(ValueError):
    """A stable code; ``details`` are the fields which explain it to the caller."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.details = details


def details(exc) -> dict:
    """The fields which explain ``exc`` to the caller; other errors may carry private data."""
    from ui_common.agent_dialogs import DialogAccessError
    return dict(exc.details) if isinstance(exc, (ControlRefusal, DialogAccessError)) else {}


_EXPLANATIONS = {
    "agent.control.ui_busy": (
        "The window thread of Screph is busy and did not take this call. Nothing was done.",
        "Repeat it in a few seconds. On the application connection screph_app_status, screph_app_cancel_task and "
        "screph_app_input_emergency_stop answer meanwhile."),
    "agent.control.dispatch_timeout": (
        "The call has started, but its result is unknown: it did not finish in time or was stopped.",
        "Read the state before you repeat it: screph_status inside a task, otherwise screph_app_status and the "
        "status of the task or document operation."),
    "agent.control.cancelled": (
        "The client withdrew the call before it started. Nothing was done.",
        "Repeat the call if it is still needed."),
    "agent.control.closed": (
        "This Screph instance is closing its connection. The call was not started.",
        "Connect to a running instance of Screph."),
    "agent.control.task_call_failed": (
        "The task tool failed inside Screph: whether it changed something is unknown.",
        "Read screph_app_task_status and the task's receipts; do not repeat the action before that."),
    "agent.control.application_starting": (
        "Screph is still starting.",
        "Read screph_app_status until ui_ready is true; screph_app_dialogs shows a startup question."),
    "agent.control.shutting_down": (
        "Screph is closing and starts no new work.",
        "Read screph_app_status. Repeat the call only if the status returns to ready."),
    "agent.control.task_unknown": (
        "This Screph instance has no task with this number.",
        "Use the control_task_id returned by screph_app_open_task of this instance."),
    "agent.control.task_inactive": (
        "The task has ended and its connection is revoked.",
        "Read its result with screph_app_task_status of the application connection. Open a new task if more work "
        "is needed."),
    "agent.control.task_connection_unavailable": (
        "The task has no open connection now: it is starting, or it already ended.",
        "Read screph_app_task_status: call again when it contains connection, stop when the task has ended."),
    "agent.control.task_draining": (
        "The previous task has ended; Screph is still saving its history and closing its view.",
        "Repeat the call in a few seconds."),
    "agent.control.task_receipt_limit": (
        "Too many finished tasks still hold a view.",
        "Close your finished tasks with screph_app_close_task and repeat the call."),
    "agent.control.idempotency_conflict": (
        "This idempotency_key already belongs to a task with other arguments.",
        "Use a new idempotency_key for a new task."),
    "agent.disabled": (
        "This needs Screph's own agent, the model which Screph calls itself, and the person keeps it switched off.",
        "Do the work yourself in a task with execution external, or ask the person: only they switch it on, with the "
        "Agents window or in the Agents section of the settings."),
    ALL_STOPPED: (
        "The person stopped all agents: no task opens and nothing in the project changes. A change which had begun is "
        "finished, and what is already changed stays.",
        "Reading and answering still work. Only the person lifts the stop, with the button «Разрешить продолжить» in "
        "Screph: tell them in your own chat and wait. Do not look for another way to make the change."),
    "agent.connected_agents_disabled": (
        "The person has closed Screph to connected agents: it shows them neither the project nor the screen and "
        "takes no task, message or change from them. Messages of the person wait.",
        "Tell the person in your own chat: only they open the access, in the Agents section of the settings. Do not "
        "look for another way. screph_app_status still works, and screph_app_cancel_task still ends your task with the "
        "job it waits for."),
}


def explanation(code) -> dict:
    """The text of a refusal which needs no facts about the current state."""
    message, following = _EXPLANATIONS.get(code, ("", ""))
    return {"message": message, "next": following} if message else {}


def refusal(code, **details) -> dict:
    """The answer to a refused call."""
    return {"status": "blocked", "error_code": code, **explanation(code), **details}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _by(client) -> str:
    return f"agent {client}" if client else "an agent which gave no name"


def busy(operation, client, started_at) -> dict:
    """The change of ``client`` which is still in progress."""
    return {"message": (f"Screph makes one change at a time and is still running {operation} "
                        f"of {_by(client)}, started at {started_at}."),
            "running_call": {"operation": operation, "agent": client, "started_at": started_at},
            "next": ("This call did nothing. Repeat it in a few seconds; reads, answers to dialogs and stopping "
                     "work meanwhile.")}


def held_file() -> dict:
    """Another program keeps the lock of a file, such as the messages of a conversation."""
    return {"message": "Another program holds a file which this call needs. The call did nothing.",
            "next": "Repeat it in a few seconds with the same idempotency_key."}


def stop_requested() -> dict:
    return {"status": "stop_requested",
            "message": ("No further action of this task starts. An action which has already started finishes, "
                        "then Screph closes the task."),
            "next": "Read screph_app_task_status until it shows how the task ended."}


def occupied(record, state, *, own=False) -> dict:
    """A task holds the project, the document or the only live task slot.

    Only its own agent learns the objective; the others learn who holds it and since when.
    """
    status, explained = str(state.get("status") or ""), ""
    if state.get("error_code") == "agent.control.review_required":
        status, explained = "awaiting_person", " It waits for the person's decision on its action."
    elif status in {"completed", "failed", "cancelled"}:
        status, explained = "finishing", " It has ended and is still stopping its last work."
    return {
        "message": (f"The project is held by {f'your task {record.objective!r}' if own else 'a task'} of "
                    f"{_by(record.client)}, started at {record.started_at}, status {status}.{explained}"),
        "active_task": {**({"objective": record.objective} if own else {}), "agent": record.client,
                        "started_at": record.started_at, "status": status},
        "next": ("Finish it or end it with screph_app_cancel_task, then repeat the call." if own else
                 "Wait until it ends and repeat the call; do not cancel it or answer for its agent. If it is your "
                 "own earlier task, name its number in screph_app_task_status: a new connection of the same agent "
                 "takes it over when the former one is gone."),
    }


def still_running(record, state) -> dict:
    """The caller's own task cannot be closed yet."""
    return {**occupied(record, state, own=True),
            "next": ("Finish the task or end it with screph_app_cancel_task, read screph_app_task_status "
                     "until it has ended, then close it.")}


def draft_pending() -> dict:
    return {"message": ("The person has an unsent draft (text or attachments) in the window of this task. "
                        "Screph never clears it."),
            "next": "Leave the window open: it holds up no other task. Repeat the call later if it has to close."}


def document_operation(operation) -> dict:
    return {"message": (f"The document operation {operation['kind']} has not finished "
                        f"(state {operation['state']}); one runs at a time."),
            "operation_id": operation["operation_id"],
            "next": ("Read screph_app_document_operation_status with operation_id until state is completed, "
                     "then repeat the call.")}


def rejected_by_person(task, *, in_dialogue=False) -> dict:
    """The explanation for a task snapshot which the person's refusal ended, otherwise empty.

    ``in_dialogue``: the task belongs to a conversation in Screph, so the person may never see the agent's own chat.
    """
    decisions = task.get("decisions") or ()
    if task.get("phase") != "cancelled" or not decisions or decisions[-1].get("decision") != "rejected":
        return {}
    return {"message": ("The person rejected your last action (or closed your question without an answer), so Screph "
                        "closed the task. The action was not performed; changes which were applied earlier stay."),
            "next": ("Do not repeat the action or look for another way to perform it. " + (
                "Ask what they want by screph_app_reply with outcome=question or read screph_app_inbox for their next "
                "message;" if in_dialogue else "Ask the person in your own chat what they want and"
            ) + " open a new task only after their new request.")}


def ended_task(task, *, in_dialogue=False) -> dict:
    """What the task's own connection answers after the task has ended; empty while it goes on."""
    phase = task.get("phase")
    if phase not in {"completed", "cancelled", "failed", "blocked"}:
        return {}
    rejected = rejected_by_person(task, in_dialogue=in_dialogue)
    answer = {"status": "rejected", "error_code": "agent.action_rejected", **rejected} if rejected else {
        "status": "closed", "error_code": "agent.task_closed",
        "message": f"The task has ended ({phase}) and accepts no more actions.",
        "next": "Read the decisions and receipts in screph_status. Further work needs a new task."}
    return {**answer, "next": answer["next"] + (
        " New requests of the person come through screph_app_inbox." if in_dialogue else
        " If the person continues this dialogue in Screph, screph_status becomes ready with a new request_id.")}


__all__ = ["ControlRefusal", "busy", "details", "document_operation", "draft_pending", "ended_task", "explanation",
           "now", "occupied", "refusal", "rejected_by_person", "still_running", "stop_requested"]
