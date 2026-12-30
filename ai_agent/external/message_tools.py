"""Tools with which a connected agent reads and answers what the person writes in Screph (ADR-051).

They need neither a task nor an open window. The rules belong to ``ai_agent.conversations`` and the
objects to their owners; here both get the form which an agent understands without documentation.
"""

from __future__ import annotations

from base64 import b64encode
import json
import logging
from typing import Any, Callable, Iterable, Mapping, Sequence

from runtime.agent_hosts.mcp_server import McpCall, McpClient, McpToolResult, McpToolSpec
from ui_common.context_picker.objects import CHANGED, SAME, UNAVAILABLE, described, object_owners, object_target

from ..conversations.message_log import OUTCOMES, WITHDRAWN, MessageRefused
from ..conversations.service import MAX_ANSWER_CHARS, MAX_TEXT_CHARS, MAX_WAIT_SECONDS, ConversationService
from .refusals import ControlRefusal

logger = logging.getLogger(__name__)

INBOX, REPLY, RESOLVE = "screph_app_inbox", "screph_app_reply", "screph_app_resolve"
MAX_PICTURES = 4
MAX_PICTURE_BYTES = 1_500_000  # together, in one answer


def message_catalog() -> tuple[McpToolSpec, ...]:
    conversation = {"type": "string", "minLength": 1, "maxLength": 32,
                    "description": "Code of the conversation, such as k7m2q9. Needed when you have several."}
    message = {"type": "string", "minLength": 1, "maxLength": 64, "description": "Such as k7m2q9-3."}
    address = {"type": "string", "minLength": 1, "maxLength": 4096,
               "description": "Address of an object exactly as Screph gave it."}

    def numbers(description):
        return {"type": "array", "minItems": 1, "maxItems": 1000, "uniqueItems": True,
                "items": {"type": "integer", "minimum": 1}, "description": description}

    return (
        McpToolSpec(INBOX, (
            "Read what the person wrote to you in Screph: messages with the objects and pictures they point at, "
            "withdrawals, decisions and stops. Call it when an answer of any Screph tool carries pending or the "
            "person mentions a message. Needs no task. Without cursor everything unfinished comes again. A message "
            "with previously_delivered was given before: check its last_reply and tasks and do not repeat what is "
            "done. changes are linked to this message. With other_work_after_delivery or result_unknown inspect "
            "the project before retrying. Pass any *_ref to screph_app_resolve as read_ref for the rest."), _schema((), {
                "conversation_id": conversation,
                "notify": {"type": "boolean", "description": "For a bound client channel: queued text and attachment labels "
                       "in its own conversations. No claim, delivery, waiting or cursor confirmation."},
                "cursor": {"type": "string", "minLength": 1, "maxLength": 128,
                           "description": "From your last answer of this tool: confirms that you have read it."},
                "timeout_seconds": {"type": "number", "minimum": 0, "maximum": MAX_WAIT_SECONDS,
                                    "description": "Wait this long for something new."}})),
        McpToolSpec(REPLY, (
            "Answer the person in Screph, beside their message; they do not see your own chat there. Send "
            "outcome=working when you take a message without opening a task for it, then done, question or declined "
            "with a text. Use question only for interactive work. In unattended work report blockers without asking. "
            "The answer to a question comes as a new message. Without message_id the text starts a "
            "conversation or continues yours."),
            _schema(("idempotency_key", "outcome"), {
                "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128,
                                    "description": "New for each answer; the same only to repeat a lost call."},
                "outcome": {"enum": list(OUTCOMES)},
                "conversation_id": conversation, "message_id": message,
                "text": {"type": "string", "maxLength": MAX_TEXT_CHARS},
                "objects": {"type": "array", "maxItems": 100, "description": "Objects to show beside the text.",
                            "items": _schema(("address", "label"), {
                                "address": address, "label": {"type": "string", "minLength": 1, "maxLength": 200}})},
                "needs": {"type": "array", "maxItems": 20, "description": "With question: what is missing, in short.",
                          "items": {"type": "string", "minLength": 1, "maxLength": 300}},
                "results": {"type": "array", "maxItems": 1000, "description": "What became of each object.",
                            "items": _schema(("object", "status"), {
                                "object": {"type": ["integer", "string"],
                                           "description": "Its number in the message, or its address."},
                                "status": {"enum": ["done", "skipped"]},
                                "reason": {"type": "string", "maxLength": 500, "description": "Why it was skipped."},
                                "frames": {"type": "array", "maxItems": 1000,
                                           "items": {"type": ["integer", "string"]},
                                           "description": "Frames on which you checked it."}})},
                "task_id": {"type": "string", "minLength": 1, "maxLength": 128,
                            "description": "Your open task which works on this message."}})),
        McpToolSpec(RESOLVE, (
            "Read objects of a message as they are now. state: same or changed since the message was sent (changed "
            "names the facts), deleted, other_project, unavailable. Set state covers only the returned members. "
            "Also returns pictures of the message which did "
            f"not fit into {INBOX}. Pass message_id with optional numbers, addresses, or read_ref alone. "
            "For a *_ref from the inbox, append text and follow next_ref until absent. Parse JSON only at the end."
        ), _schema((), {
                "read_ref": _schema(("id", "field", "offset"), {
                    "id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "field": {"enum": ["text", "questions", "tasks", "images", "message_ids"]},
                    "offset": {"type": "integer", "minimum": 0},
                    "revision": {"type": "string", "maxLength": 64}}),
                "message_id": message,
                "objects": numbers("Numbers of the objects; all of them by default."),
                "first_member": {"type": "integer", "minimum": 1,
                                 "description": "For a set: the member to begin with, from next_member."},
                "images": numbers("Numbers of the pictures to return."),
                "addresses": {"type": "array", "minItems": 1, "maxItems": 100, "items": address}})),
    )


def _schema(required: Sequence[str], properties: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": dict(properties), "required": list(required),
            "additionalProperties": False}


class MessageTools:
    """Called by a worker thread; ``in_gui`` runs a function in the GUI thread, where objects are read."""

    def __init__(self, service: ConversationService, in_gui: Callable[[Callable[[], Any]], Any]) -> None:
        self._service = service
        self._in_gui = in_gui

    def call(self, name: str, arguments: Mapping[str, Any], received: McpCall) -> dict[str, Any] | McpToolResult:
        """Raises ``ControlRefusal``."""
        tool = {INBOX: self._inbox, REPLY: self._reply, RESOLVE: self._resolve}[name]
        try:
            return tool(received, **arguments)
        except MessageRefused as refused:
            raise refusal(refused) from refused

    def _inbox(self, received: McpCall, **asked: Any) -> dict[str, Any] | McpToolResult:
        if asked.pop("notify", False):
            if set(asked) - {"conversation_id"}:
                raise ControlRefusal("agent.invalid_tool_arguments")
            session = received.client.session
            return {"notifications": self._service.notifications(session, **asked) if session else []}
        answer = self._service.inbox(received.client, cancelled=received.cancelled, **asked)
        if advice := _advice(answer):
            answer["next"] = advice
        return self._with_pictures(received.client, answer, [
            (event["message_id"], image) for event in answer["events"] for image in event.get("images", ())])

    def _reply(self, received: McpCall, *, idempotency_key: str, **said: Any) -> dict[str, Any]:
        answer = self._service.reply(received.client, key=idempotency_key, **said)
        if answer["message_state"] == WITHDRAWN:  # the person sees the answer all the same
            raise MessageRefused("message_withdrawn", reply_id=answer["reply_id"])
        return {"status": "completed", **answer}

    def _resolve(self, received: McpCall, *, message_id: str = "", objects: Sequence[int] = (),
                 first_member: int = 1, images: Sequence[int] = (),
                 addresses: Sequence[str] = (), read_ref: Mapping[str, Any] | None = None) -> dict[str, Any] | McpToolResult:
        if (sum(map(bool, (message_id, addresses, read_ref))) != 1
                or not message_id and (objects or images or first_member != 1)):
            raise ControlRefusal("agent.control.resolve_subject_required",
                                 message="Choose one subject to read.",
                                 next="Pass message_id with optional numbers, addresses, or read_ref alone.")
        if read_ref:
            return {"status": "completed", **self._service.read_part(received.client, read_ref)}
        if addresses:
            return {"status": "completed", **_fitted(self._addressed(addresses), 1)}
        message = self._service.message(received.client, message_id)
        sent = {item["number"]: item for item in message["objects"]}
        pictures = {item["image"]: item for item in message["images"]}
        if unknown := [number for number in objects if number not in sent]:
            raise MessageRefused("object_unknown", numbers=unknown)
        if any(number not in pictures for number in images):
            raise MessageRefused("image_unknown")
        chosen = [sent[number] for number in objects] if objects or images else list(sent.values())
        page, later = _object_page(chosen, first_member)
        current = self._in_gui(lambda: object_owners().resolve(page)) if page else []
        answer = {"status": "completed", "message_id": message_id, **_fitted(current, first_member, later)}
        if images:
            answer["images"] = [pictures[number] for number in images]
        return self._with_pictures(received.client, answer, [(message_id, pictures[number]) for number in images],
                                   any_size=True)

    def _addressed(self, addresses: Sequence[str]) -> list[dict[str, Any]]:
        targets = []
        for address in addresses:
            try:
                targets.append(object_target(address))
            except ValueError:
                targets.append(None)
        known = [target for target in targets if target is not None]
        found = iter(self._in_gui(lambda: object_owners().read(known)) if known else ())
        rows = []
        for address, target in zip(addresses, targets):
            if target is None:
                rows.append({"address": address, "state": UNAVAILABLE, "reason": "not an address of an object"})
                continue
            state, facts = next(found)
            rows.append({"address": address, **(described(facts) if facts is not None else {}), "state": state})
        return rows

    def _with_pictures(self, client: McpClient, answer: dict[str, Any], wanted: Iterable[tuple[str, dict[str, Any]]],
                       *, any_size: bool = False) -> dict[str, Any] | McpToolResult:
        """``answer`` and after it the pictures, each under its name; the rest is only described.

        ``any_size``: the first one is given however large it is, because it was asked for by its number.
        """
        content: list[dict[str, Any]] = []
        count, left = 0, MAX_PICTURE_BYTES
        for message_id, image in wanted:
            image["attached"] = False
            if count == MAX_PICTURES:
                continue
            try:
                kind, data = self._service.image(client, message_id, image["image"])
            except (OSError, MessageRefused):  # the message is worth more than its picture
                logger.warning("agent.message.picture_unavailable message=%s", message_id, exc_info=True)
                continue
            if len(data) > left and (count or not any_size):
                continue
            image["attached"] = True
            count, left = count + 1, left - len(data)
            shown = f", objects {', '.join(map(str, image['objects']))}" if image["objects"] else ""
            content += [{"type": "text", "text": f"Picture {image['image']} of message {message_id}{shown}:"},
                        {"type": "image", "data": b64encode(data).decode("ascii"), "mimeType": kind}]
        if not content:
            return answer
        return McpToolResult([{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}, *content])


def _advice(answer: Mapping[str, Any]) -> str:
    """What to do now, in the order in which it matters."""
    events = answer["events"]
    kinds = {event["event"] for event in events}
    decisions = {event["decision"] for event in events if event["event"] == "decision"}
    return " ".join(text for applies, text in (
        (answer.get("superseded"), "Another call of yours waits for this conversation now. Do not repeat this one."),
        ("conversation_taken" in kinds, "The person gave this conversation to another agent. Stop your work in it."),
        (answer.get("stopped"), "The person stopped you. Change nothing until they press Continue in Screph or "
                                "write to you again."),
        (answer.get("all_stopped"), "The person stopped all agents. New messages wait, and changes are refused until "
                                    "they press «Разрешить продолжить» in Screph; writing to you does not lift it. "
                                    "You may read and answer."),
        ("withdrawn" in kinds, "Stop the work on the withdrawn messages; what is already changed stays. Changes are "
                               "refused until you read again with this cursor."),
        ("rejected" in decisions, "The person declined your action: it was not performed. Do not repeat it or look "
                                  "for another way to do it."),
        ("dismissed" in decisions, "The person will not answer the question. Do not ask it again."),
        ("message" in kinds, "Take a message: open a task with its message_id if the project has to change; without "
                             f"changes, or in a task which is already open, call {REPLY} with outcome=working. When "
                             "the result is checked, answer done, question or declined."),
        (answer.get("has_more"), "There is more: read again with this cursor."),
        (answer.get("other_projects") or answer.get("other_projects_total"),
         "Messages of other projects can be read when the person opens those projects."),
    ) if applies)


def _size(row: Mapping[str, Any]) -> int:
    return len(json.dumps(row, ensure_ascii=False)) + 2


def _object_page(objects: Sequence[dict[str, Any]], first: int) -> tuple[list[dict[str, Any]], list[int]]:
    """Estimate a page from the immutable snapshot before asking the GUI for today's facts."""
    page = []
    left = MAX_ANSWER_CHARS - 512  # envelope, continuation and instructions
    for index, item in enumerate(objects):
        members = item.get("members")
        row = dict(item) if members is None else {**item, "members": []}
        left -= _size({**_public(row), "state": SAME})
        if left < 0 and page:
            return page, [other["number"] for other in objects[index:]]
        if members is not None:
            for offset in range(first - 1, len(members)):
                member = members[offset]
                size = _size({**_public(member), "state": SAME})
                if size > left and (page or row["members"]):
                    if not row["members"]:
                        return page, [other["number"] for other in objects[index:]]
                    row["next_member"] = offset + 1
                    return [*page, row], [other["number"] for other in objects[index + 1:]]
                row["members"].append(member)
                left -= size
        page.append(row)
    return page, []


def _fitted(rows: Iterable[dict[str, Any]], first_member: int, later: Sequence[int] = ()) -> dict[str, Any]:
    """As many objects as one answer holds. A set that is too large for it is read in parts."""
    shown: list[dict[str, Any]] = []
    rest: list[Any] = []
    left = MAX_ANSWER_CHARS - 384

    for row in rows:
        members = row.pop("members", None)
        row = _public(row)
        if members is not None:
            row["members"] = []
        if rest or shown and _size(row) > left:
            rest.append(row["number"] if "number" in row else row["address"])
            continue
        shown.append(row)
        left -= _size(row)
        for number, member in enumerate(members or (), first_member):
            member = _public(member)
            if _size(member) > left and (row["members"] or len(shown) > 1):
                row["next_member"] = number
                row["state"] = CHANGED if any(m["state"] != SAME for m in row["members"]) else SAME
                break
            row["members"].append(member)
            left -= _size(member)
    rest.extend(later)
    advice = []
    if any("next_member" in row for row in shown):
        advice.append("For the rest of a set pass its number and first_member=next_member.")
    if rest:
        advice.append("Call again for objects_left.")
    return {"objects": shown, **({"objects_left": rest} if rest else {}),
            **({"next": " ".join(advice)} if advice else {})}


def _public(row: Mapping[str, Any]) -> dict[str, Any]:
    """Without the reference by which the program finds the object again."""
    return {name: value for name, value in row.items() if name != "target"}


def with_mark(output: Any, counts: Mapping[str, int]) -> Any:
    """Add to the answer of any other tool that the person waits; ``counts`` come from ``service.pending``."""
    if not counts:
        return output
    mark = {"pending": {**counts, "tool": INBOX}}
    if not isinstance(output, McpToolResult):
        return {**output, **mark}
    first, *others = output.content
    try:
        text = json.dumps({**json.loads(first["text"]), **mark}, ensure_ascii=False)
    except (KeyError, TypeError, ValueError):  # not an object: leave it as it is
        return McpToolResult([first, *others, {"type": "text", "text": json.dumps(mark)}], output.is_error)
    return McpToolResult([{"type": "text", "text": text}, *others], output.is_error)


def marked(output: Any, service: ConversationService, client: McpClient, conversation_id: str) -> Any:
    """The answer of any tool as it leaves Screph. ``conversation_id`` serves a client without a session."""
    try:
        return with_mark(output, service.pending(client, "" if client.session else conversation_id))
    except Exception:  # the answer is worth more than its mark
        logger.warning("agent.message.answer_not_marked", exc_info=True)
        return output


_REFUSALS = {
    "agent_stopped": (
        "The person stopped you in this conversation. What is already changed stays.",
        "Change nothing. Ask them in your own chat to press Continue in Screph or to write to you there again."),
    "conversation_in_use": (
        "Another connected agent, {agent}, works in this conversation.",
        "Leave it alone. If the person wants you to take over, ask them to hand the conversation to you in Screph."),
    "conversation_required": (
        "Screph cannot tell which conversation you mean.",
        "Repeat the call with conversation_id: take it from conversations or from the words of the person."),
    "conversation_unknown": (
        "This Screph has no conversation with this code.",
        f"Check the code with the person. {INBOX} without conversation_id shows your own messages."),
    "cursor_invalid": (
        "This cursor does not belong to the conversation.",
        f"Call {INBOX} without cursor: everything unfinished comes again."),
    "idempotency_conflict": (
        "This idempotency_key already belongs to another answer.",
        "Use a new key for a new answer."),
    "image_unknown": (
        "The message has no picture with this number.",
        "Take the numbers from images of the message."),
    "message_answered": (
        "This message is already answered.",
        f"Read {INBOX} for what is left. More work on it needs a new request of the person."),
    "message_not_read": (
        "You have not read this message, and the person can still change it.",
        f"Read it with {INBOX}, then repeat the call."),
    "message_unknown": (
        "You were given no message with this number.",
        f"Take message_id from {INBOX}."),
    "message_withdrawn": (
        "The person withdrew a message which you were given. What is already changed stays.",
        f"Stop the work on it. Read {INBOX}, then once more with the cursor it returned: after that Screph accepts "
        "changes for other messages again."),
    "object_unknown": (
        "The message has no objects with these numbers.",
        f"Use the message_id and integer object numbers from the same message in {INBOX}."),
    "object_address_invalid": (
        "This is not an address of an object. The answer was not sent.",
        f"Take addresses from {INBOX}, {RESOLVE} or screph_app_view and never compose them."),
    "other_project": (
        "This conversation belongs to another project: project_path, empty for one that was never saved.",
        "Ask the person to open that project, or start another conversation by leaving conversation_id out."),
    "outcome_invalid": (
        "There is no such outcome.",
        f"Use one of: {', '.join(OUTCOMES)}."),
    "task_active": (
        "You already have an open task in this conversation.",
        f"Go on in it: call {REPLY} with outcome=working, the message and its number as task_id."),
    "task_closed": (
        "This task has ended.",
        "Open a new one if a message still needs changes. To answer only, leave task_id out."),
    "text_required": (
        "The answer has no text.",
        "Say in short what is done, what you need or why you decline."),
    "text_too_long": (
        "The text is longer than {limit} characters.",
        "Shorten it; name the objects in results or objects instead."),
}


def refusal(refused: MessageRefused) -> ControlRefusal:
    """The same refusal for the agent: what happened and what to do next."""
    message, following = _REFUSALS.get(refused.code, ("", ""))
    explained = {"message": message.format(**refused.details), "next": following} if message else {}
    return ControlRefusal("agent.control." + refused.code, **refused.details, **explained)


__all__ = ["INBOX", "MessageTools", "REPLY", "RESOLVE", "marked", "message_catalog", "refusal", "with_mark"]
