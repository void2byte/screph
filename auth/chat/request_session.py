"""Requests of the current conversation: the choice in the composer, delivery and actions."""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field, replace
import logging
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer

from feedback.text_references import links_as_labels
from runtime.program_changes.documents import REQUEST_KINDS, ChangeRefused
from runtime.program_changes.startup import ROOT
from runtime.program_changes.store import ChangeStore
from utils.diagnostics_upload import uploaded_report_named_in

from .request_contract import ACTIONS, NOTE_REQUIRED, OPEN_STATUSES, consent_terms, possible_actions
from .request_outbox import OutgoingRequest, RequestOutbox

logger = logging.getLogger(__name__)

QUESTION = "question"
CREATE, ACT, FETCH, DELETE = ("chat.create-request", "chat.act-request", "chat.fetch-change",
                              "chat.request-deletion")
TITLE_LENGTH = 120
# The site may answer differently later; every other refusal is final for the same request.
_TEMPORARY_REFUSALS = (401, 403, 408, 429)


@dataclass(frozen=True, slots=True)
class RequestView:
    """Everything that a card shows. ``request`` is None until the site has accepted the request."""

    key: str
    kind: str
    title: str
    message_id: int | None
    request: dict[str, Any] | None = None
    actions: tuple[str, ...] = ()
    made_here: bool = True
    busy: bool = False
    error: str = ""
    removable: bool = False

    @property
    def number(self) -> int:
        return self.request["number"] if self.request else 0

    @property
    def is_open(self) -> bool:
        return self.request is None or self.request["status"] in OPEN_STATUSES


@dataclass(slots=True)
class _Operation:
    name: str
    payload: dict[str, Any]
    number: int = 0
    message_key: str = ""
    foreign: bool = field(default=False)  # the conversation has changed since the start


class RequestDelivery(QObject):
    def __init__(self, session, delivery, store: ChangeStore | None = None) -> None:
        super().__init__(session)
        self._session, self._controller, self._delivery = session, session.controller, delivery
        # Beside the pending submission: a test scope that replaces that store gets its own file here.
        self.outbox = RequestOutbox(delivery.store.path.with_name("request-outbox.json"),
                                    store or ChangeStore(ROOT))
        self.capability: dict[str, Any] | None = None
        self.kind, self.ai_consent = QUESTION, False
        # None: the site cannot take the wish to delete the conversation. Empty: nothing is asked.
        self.deletion_requested_at: str | None = None
        self.deletion_error = ""
        self._requests: list[dict[str, Any]] = []
        self._queue: deque[_Operation] = deque()
        self._active: _Operation | None = None
        self._errors: dict[object, tuple[str, bool]] = {}  # number or message key -> code, final refusal
        self._leaving: OutgoingRequest | None = None
        self._closed = False
        self._controller.request_answered.connect(self._answered)
        self._controller.context_submitted.connect(self._context_accepted)
        # The message never reached the site: its next sending asks for the request anew.
        delivery.withdrawn.connect(self.outbox.remove)
        # Queued: a message that waited for the same moment goes first.
        session.busy_changed.connect(self._pump, Qt.ConnectionType.QueuedConnection)

    # --- The choice in the composer -------------------------------------------------------------

    def choose(self, kind: str, ai_consent: bool = False) -> None:
        if kind not in REQUEST_KINDS or self.capability is None:
            kind = QUESTION
        # Consent belongs to one request and to the provider that was shown beside it.
        consent = bool(ai_consent and kind != QUESTION and consent_terms(self.capability))
        if (kind, consent) != (self.kind, self.ai_consent):
            self.kind, self.ai_consent = kind, consent
            self._session.request_choice_changed.emit()

    def refusal(self) -> str:
        """Why the draft cannot leave as a request now."""
        if self.kind == QUESTION:
            return ""
        if not self._session.draft.text.strip():
            return "request_without_words"
        opened = sum(item["status"] in OPEN_STATUSES for item in self._requests)
        return "too_many_open_requests" if opened >= self.capability["open_limit"] else ""

    # --- Delivery of a new request --------------------------------------------------------------

    def message_leaves(self, key: str, text: str, *, context_sha256: str | None = None) -> None:
        """Remember what the message asks for: the program may stop before the site answers."""
        self._leaving = None
        for earlier in self.outbox.items(self._controller.base_url, self._recipient):
            if earlier.message_id is None and earlier.context_sha256 is None:
                self.outbox.remove(earlier.message_key)  # A changed draft leaves with another key.
        if self.kind == QUESTION:
            self.outbox.remove(key)
            return
        item = OutgoingRequest(key, self.outbox.copy, self._controller.base_url, self._recipient, self.kind,
                               text, consent_terms(self.capability) if self.ai_consent else "",
                               context_sha256)
        if context_sha256 is None:
            self._leaving = item
        self.outbox.put(item)

    def _restore_choice(self) -> None:
        """After a restart the same unconfirmed message keeps the choice that was made for it."""
        pending = self._delivery.pending
        if pending is None:
            key = self._session.message_key()
        elif pending.source_sha256 == pending.source_digest(self._session.draft):
            key = pending.wire["idempotency_key"]
        else:
            return
        item = self.outbox.get(key)
        if item is not None and item.recipient == self._recipient:
            self.choose(item.kind, bool(item.consent) and item.consent == consent_terms(self.capability))

    def message_refused(self) -> None:
        self._leaving = None

    def message_accepted(self, thread: dict[str, Any]) -> None:
        item, self._leaving = self._leaving, None
        if item is None:
            return
        own = [message for message in thread.get("messages") or [] if isinstance(message, dict)
               and message.get("author_role") == "user" and type(message.get("id")) is int]
        same = [message for message in own if str(message.get("body") or "").strip() == item.text]
        if not own:
            logger.error("The accepted message is absent from the conversation; its request is not created")
            return
        self._message_known(replace(item, message_id=(same or own)[-1]["id"]))

    def _context_accepted(self, result: dict[str, Any]) -> None:
        receipt = result["receipt"]
        item, record = self.outbox.get(receipt["key"]), self._delivery.record
        # The record is confirmed only after the receipt has been checked and saved.
        if (item is not None and item.message_id is None and record is not None and record[1]
                and record[0].wire["idempotency_key"] == receipt["key"]):
            self._message_known(replace(item, message_id=receipt["message_id"]))

    def _message_known(self, item: OutgoingRequest) -> None:
        self.outbox.put(item)
        if item.recipient == self._recipient and not self._session.discarding:
            self.choose(QUESTION)
            self._post(item)
        self._session.requests_changed.emit()

    def _post(self, item: OutgoingRequest) -> None:
        # The card has said that the site has no such report and that the next attempt goes without it.
        no_report = self._errors.pop(item.message_key, ("", False))[0] == "diagnostics_not_found"
        try:
            item, document = self.outbox.document(item)
            report = None if no_report else uploaded_report_named_in(item.text, origin=item.origin)
        except (ChangeRefused, OSError) as error:
            logger.error("The request document is not created: %s", getattr(error, "code", type(error).__name__))
            self._errors[item.message_key] = ("request_not_saved", isinstance(error, ChangeRefused))
            return
        # A provider that has changed since then needs a new consent, given in the card.
        consent = bool(item.consent) and item.consent == consent_terms(self.capability)
        self._start(_Operation(CREATE, {"document": document, "message_id": item.message_id,
                                        "ai_consent": consent, "diagnostics": report and {
                                            "report_id": report.report_id, "bundle_sha256": report.bundle_sha256}},
                               message_key=item.message_key))

    def retry(self, key: str) -> None:
        item = self._unconfirmed(key)
        if item is not None and not self._is_busy(message_key=item.message_key):
            self._post(item)
            self._session.requests_changed.emit()

    def discard(self, key: str) -> None:
        item = self._unconfirmed(key)
        if item is not None and self._errors.get(item.message_key, ("", False))[1]:
            self._errors.pop(item.message_key)
            self.outbox.discard(item)
            self._session.requests_changed.emit()

    @property
    def _recipient(self) -> str:
        return self._session.recipient_scope or ""

    def _waiting(self) -> tuple[OutgoingRequest, ...]:
        return tuple(item for item in self.outbox.items(self._controller.base_url, self._recipient)
                     if item.message_id is not None)

    def _unconfirmed(self, key: str) -> OutgoingRequest | None:
        return next((item for item in self._waiting() if _key(item) == key), None)

    # --- The state of the site ------------------------------------------------------------------

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self._requests

    def find(self, number: int) -> dict[str, Any] | None:
        return next((item for item in self._requests if item["number"] == number), None)

    def update(self, thread: dict[str, Any]) -> bool:
        """Take the requests of a loaded conversation; True if something has changed."""
        before = (self._requests, self.capability, self.deletion_requested_at)
        versions = {item["number"]: item["state_version"] for item in self._requests}
        terms = consent_terms(self.capability)
        # Without a known recipient an unsent request could go to another conversation.
        self.capability = (thread.get("change_requests")
                           if self._recipient and not self._session.test_transport else None)
        self._requests = list(thread.get("requests") or []) if self.capability else []
        self.deletion_requested_at = thread.get("deletion_requested_at")
        self.choose(self.kind, self.ai_consent and terms == consent_terms(self.capability))
        if before[1] is None and self.capability is not None:
            self._restore_choice()
        for item in self._requests:
            if versions.get(item["number"], item["state_version"]) != item["state_version"]:
                self._errors.pop(item["number"], None)  # It was about the previous state.
        confirmed = self._confirm_lost_answers()
        return confirmed or before != (self._requests, self.capability, self.deletion_requested_at)

    def _confirm_lost_answers(self) -> bool:
        numbers = {item["document_sha256"]: item["number"] for item in self._requests}
        found = [item for item in self._waiting() if item.document_sha256 in numbers]
        for item in found:
            self._errors.pop(item.message_key, None)
            self.outbox.accepted(item, numbers[item.document_sha256])
        return bool(found)

    def clear(self) -> None:
        """Another conversation: its operations go on, but they no longer belong to this view."""
        self._requests, self.capability, self.deletion_requested_at = [], None, None
        self.deletion_error = ""
        self._errors.clear()
        self._queue.clear()
        if self._active is not None:
            self._active.foreign = True
        self.choose(QUESTION)

    def close(self) -> None:
        """What was not sent stays in the outbox."""
        self._closed = True
        self._queue.clear()

    def views(self) -> list[RequestView]:
        ai = bool(self.capability and self.capability["ai"])
        confirmed = {item["document_sha256"] for item in self._requests}
        result = []
        for request in sorted(self._requests, key=lambda item: item["number"]):
            sha256 = request["document_sha256"]
            words = self.outbox.text(sha256)
            result.append(RequestView(
                key=sha256, kind=request["kind"], message_id=request["message_id"], request=request,
                title=request["title"] or _title(words or self._message_text(request["message_id"])),
                actions=possible_actions(request, ai=ai), made_here=words is not None,
                busy=self._is_busy(number=request["number"]),
                error=self._errors.get(request["number"], ("", False))[0]))
        for item in self._waiting() if self.capability else ():
            if item.document_sha256 not in confirmed:
                error, final = self._errors.get(item.message_key, ("", False))
                busy = self._is_busy(message_key=item.message_key)
                result.append(RequestView(
                    key=_key(item), kind=item.kind, title=_title(item.text), message_id=item.message_id,
                    busy=busy, error="" if busy else error or "request_not_sent", removable=final))
        return result

    def _message_text(self, message_id: int | None) -> str:
        messages = (self._session.thread or {}).get("messages") or []
        return next((str(item.get("body") or "") for item in messages
                     if isinstance(item, dict) and item.get("id") == message_id), "")

    # --- Actions --------------------------------------------------------------------------------

    def act(self, number: int, action: str, note: str = "") -> bool:
        """Ask the site for an action on the state that is shown now."""
        request, note = self.find(number), str(note or "").strip()
        if request is None or action not in ACTIONS or action in NOTE_REQUIRED and not note:
            self._fail(number, "request_invalid")
            return False
        return self._start_on(number, ACT, {
            "number": number, "action": action, "state_version": request["state_version"], "note": note})

    def fetch(self, number: int) -> bool:
        request = self.find(number)
        if request is None or request["change"] is None:
            self._fail(number, "change_not_offered")
            return False
        return self._start_on(number, FETCH, {"number": number})

    def ask_deletion(self, requested: bool) -> bool:
        if self.deletion_requested_at is None or self.deletion_busy:
            return False
        self.deletion_error = ""
        self._start(_Operation(DELETE, {"requested": bool(requested)}))
        self._session.requests_changed.emit()
        return True

    @property
    def deletion_busy(self) -> bool:
        return any(item.name == DELETE for item in self._running())

    def _start_on(self, number: int, name: str, payload: dict[str, Any]) -> bool:
        if self._is_busy(number=number):
            self._session.request_failed.emit(number, "operation_in_progress")
            return False
        self._errors.pop(number, None)
        self._start(_Operation(name, payload, number=number))
        self._session.requests_changed.emit()
        return True

    # --- One operation at a time ----------------------------------------------------------------

    def _running(self) -> list[_Operation]:
        active = [self._active] if self._active is not None and not self._active.foreign else []
        return active + list(self._queue)

    def _is_busy(self, *, number: int = 0, message_key: str = "") -> bool:
        return any((item.number, item.message_key) == (number, message_key)
                   for item in self._running() if item.name != DELETE)

    def _start(self, operation: _Operation) -> None:
        self._queue.append(operation)
        self._pump()

    def _pump(self, *_args) -> None:
        if (self._closed or self._active or not self._queue or not self._controller.idle
                or self._session.discarding):
            return
        self._active = self._queue.popleft()
        self._controller.run_request_operation(self._active.name, self._active.payload)

    def _answered(self, name: str, result: dict[str, Any]) -> None:
        operation, self._active = self._active, None
        if operation is None:
            return
        if name == CREATE:
            self._created(operation, result["request"])
        elif operation.foreign:
            return
        elif name == ACT:
            self._acted(operation, result)
        elif name == FETCH:
            try:
                data = base64.b64decode(str(result.get("content_base64") or ""), validate=True)
            except ValueError:
                self._fail(operation.number, "change_download_failed")
                return
            self._session.requests_changed.emit()
            self._session.change_fetched.emit(operation.number, data)
        else:
            self.deletion_requested_at = str(result.get("deletion_requested_at") or "")
            self._session.requests_changed.emit()

    def _created(self, operation: _Operation, request: dict[str, Any]) -> None:
        item = self.outbox.get(operation.message_key)
        if item is not None:
            self.outbox.accepted(item, request["number"])
        if not operation.foreign:
            self._merge(request)

    def _acted(self, operation: _Operation, result: dict[str, Any]) -> None:
        outdated = result.get("state_changed") is True
        if outdated:
            self._errors[operation.number] = ("state_changed", False)
        self._merge(result["request"], own=not outdated)
        if outdated:
            self._session.request_failed.emit(operation.number, "state_changed")

    def _merge(self, request: dict[str, Any], *, own: bool = True) -> None:
        if self.find(request["number"]) is None:
            self._requests = [request, *self._requests]
        else:
            self._requests = [request if item["number"] == request["number"] else item
                              for item in self._requests]
        self._session.request_state_known(request, own=own)
        self._session.requests_changed.emit()

    def failed(self, payload: dict[str, Any]) -> None:
        """The operation that is running has ended with an error."""
        operation, self._active = self._active, None
        # An error before the helper has started does not change the busy state.
        QTimer.singleShot(0, self, self._pump)
        if operation is None or operation.foreign:
            return
        code, status = str(payload.get("code") or "support_chat_error"), payload.get("status_code")
        if operation.name == DELETE:
            self.deletion_error = code
            self._session.requests_changed.emit()
        elif operation.name == CREATE:
            final = (type(status) is int and 400 <= status < 500 and status not in _TEMPORARY_REFUSALS
                     and code != "diagnostics_not_found")
            self._errors[operation.message_key] = (code, final)
            self._session.requests_changed.emit()
        else:
            self._fail(operation.number, code)

    def _fail(self, number: int, code: str) -> None:
        self._errors[number] = (code, False)
        self._session.requests_changed.emit()
        self._session.request_failed.emit(number, code)


def _key(item: OutgoingRequest) -> str:
    return item.document_sha256 or item.message_key


def _title(text: str | None) -> str:
    line = " ".join(links_as_labels(text or "").split())
    return line if len(line) <= TITLE_LENGTH else line[:TITLE_LENGTH - 1].rstrip() + "…"
