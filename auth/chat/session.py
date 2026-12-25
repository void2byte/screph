"""Shared lifetime and draft owner for support chat views."""

from __future__ import annotations

import hashlib
import json
import os
import weakref
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from feedback.draft import FeedbackDraft
from feedback.paths import get_feedback_dir
from ui_common.support_message_edit import reviewed_limit_text

from .api import SupportChatApiError
from .attachments import AttachmentLoader
from .controller import SupportChatController
from .images import discard_pasted_image
from .ipc_protocol import REQUEST_OPERATIONS
from .reply_watch import FILE_NAME as REPLY_RECORD_NAME, ReplyRecord, ReplyRecordStore
from .request_contract import OPEN_STATUSES
from .server_route import ORIGINS, REMOTE, SERVER_TARGET_KEY, initial_target, local_server_available


REPLY_WATCH_INTERVAL_MS = 3 * 60_000
# A request may stay open for weeks, so it is not worth frequent questions.
REQUEST_WATCH_INTERVAL_MS = 15 * 60_000


def pasted_images_dir():
    return get_feedback_dir() / "pasted"


class SupportChatSession(QObject):
    thread_loaded = Signal(dict)
    message_sent = Signal(dict)
    thread_reset = Signal()
    error_occurred = Signal(str, dict)
    busy_changed = Signal(bool)
    draft_changed = Signal()
    scope_review_changed = Signal(bool)
    account_state_changed = Signal(dict)
    delivery_changed = Signal()
    server_target_changed = Signal(str)
    unread_replies_changed = Signal(int)
    requests_changed = Signal()
    request_choice_changed = Signal()
    change_fetched = Signal(int, bytes)
    request_failed = Signal(int, str)

    def __init__(self, *, auth_manager, settings_manager, parent: QObject | None = None,
                 draft: FeedbackDraft | None = None, delivery_store=None, api_base_url: str | None = None,
                 test_guest_token: str | None = None, change_store=None):
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._test_transport = test_guest_token is not None
        self._server_target = (next((key for key, value in ORIGINS.items()
                                     if isinstance(api_base_url, str) and value == api_base_url.rstrip("/")), REMOTE)
                               if api_base_url is not None else initial_target(settings_manager))
        self.controller = SupportChatController(
            auth_manager=auth_manager, settings_manager=settings_manager, parent=self,
            api_base_url=api_base_url if api_base_url is not None else ORIGINS[self._server_target],
            test_guest_token=test_guest_token,
        )
        self._auth_manager = auth_manager
        self.attachments = AttachmentLoader(self)
        self.thread_reset.connect(self.attachments.clear)
        self.draft = draft if draft is not None else FeedbackDraft()
        self._draft_image_path = self.draft.image_file_path
        self.draft.subscribe(self._on_draft_changed)
        self._views: dict[int, weakref.ReferenceType[QObject]] = {}
        self._visible_views: set[int] = set()
        self._thread: dict[str, Any] | None = None
        self._recipient_scope = None
        self._busy = False
        self._polling_suspended = False
        self._suspension_message = ""
        self._send_revision: int | None = None
        self._send_result = ""
        self._send_origin_id: int | None = None
        self._deferred_send = None
        self._read_message_id: int | None = None
        self._seen_requests: dict[int, int] = {}
        self._unread_replies = 0
        self._opened = False
        self._saved_reply_check = False
        self._reply_watch = QTimer(self)
        self._reply_watch.setSingleShot(True)
        self._reply_watch.timeout.connect(self._check_for_reply)
        self._start_scope()
        self._scope_review_required = draft is not None and self._has_draft()
        self._discard_inflight_results = False
        self._closed = False
        self._account_update_signal = getattr(auth_manager, "account_updated", None)
        if self._account_update_signal is not None:
            self._account_update_signal.connect(self.set_account_state)
        self.controller.thread_loaded.connect(self._on_thread_loaded)
        self.controller.message_sent.connect(self._on_message_sent)
        self.controller.error_occurred.connect(self._on_error)
        self.controller.busy_changed.connect(self._on_busy_changed)
        from .context_session import ContextDelivery
        from .request_session import RequestDelivery
        self._delivery = ContextDelivery(self, delivery_store)
        self._requests = RequestDelivery(self, self._delivery, change_store)
        self._reply_records = ReplyRecordStore(self._delivery.store.path.with_name(REPLY_RECORD_NAME))

    @property
    def pending_context_submission(self):
        return self._delivery.pending

    @property
    def recipient_scope(self) -> str | None:
        return self._recipient_scope

    @property
    def test_transport(self) -> bool:
        return self._test_transport

    @property
    def discarding(self) -> bool:
        """The running request still belongs to the previous recipient."""
        return self._discard_inflight_results

    # Requests of this conversation. The owner of their state is RequestDelivery.

    def requests(self) -> list[dict[str, Any]]:
        """What the site keeps, newest state known here. An offered change is only named, never enabled."""
        return [dict(item) for item in self._requests.requests]

    def request_capability(self) -> dict[str, Any] | None:
        return self._requests.capability

    def request_views(self):
        return self._requests.views()

    def act_on_request(self, number: int, action: str, note: str = "") -> bool:
        return self._requests.act(number, action, note)

    def fetch_change(self, number: int) -> bool:
        return self._requests.fetch(number)

    def retry_request(self, key: str) -> None:
        self._requests.retry(key)

    def discard_request(self, key: str) -> None:
        self._requests.discard(key)

    @property
    def request_kind(self) -> str:
        return self._requests.kind

    @property
    def request_ai_consent(self) -> bool:
        return self._requests.ai_consent

    def choose_request(self, kind: str, ai_consent: bool = False) -> None:
        self._requests.choose(kind, ai_consent)

    @property
    def request_refusal(self) -> str:
        return self._requests.refusal()

    @property
    def deletion(self) -> tuple[str | None, bool, str]:
        """When the deletion was asked for (None: the site cannot take it), is it being sent, an error."""
        return (self._requests.deletion_requested_at, self._requests.deletion_busy,
                self._requests.deletion_error)

    def ask_deletion(self, requested: bool) -> bool:
        return self._requests.ask_deletion(requested)

    @property
    def server_target(self) -> str:
        return self._server_target

    @property
    def server_switch_available(self) -> bool:
        return local_server_available() and not self._test_transport and not self._closed

    @property
    def can_switch_server(self) -> bool:
        return (self.server_switch_available and not self._busy and not self.controller._pending
                and not self.controller._queued_commands and not self.controller._process_retiring
                and not self._discard_inflight_results
                and self._delivery.pending is None and self._delivery.inflight is None
                and not self._delivery.storage_error)

    @property
    def effective_logged_in(self) -> bool:
        return bool(self._access_token())

    def _access_token(self) -> str:
        getter = getattr(self._auth_manager, "get_access_token_for_origin", None)
        if callable(getter):
            try:
                return getter(self.controller.base_url) or ""
            except Exception:
                return ""
        return ""

    def _start_scope(self) -> None:
        """The name of the account comes later; its token already tells one account from another."""
        self._scope_token = self._access_token()
        self._auth_scope: tuple[str, str, str] = (
            self.controller.base_url, "profile" if self._scope_token else "guest", "")

    def set_server_target(self, target: str) -> bool:
        if not isinstance(target, str) or target not in ORIGINS or not self.can_switch_server:
            return False
        if target == self._server_target:
            return True
        try:
            saved = bool(self._settings_manager.set_setting(SERVER_TARGET_KEY, target))
        except Exception:
            saved = False
        if not saved:
            self._on_error("chat.route", SupportChatApiError(
                self.tr("Не удалось сохранить выбранный сервер чата."),
                code="route_preference_save_failed").to_ipc_error())
            return False
        self.controller.stop_polling()
        self.controller.set_base_url(ORIGINS[target])
        self._server_target = target
        self._thread = None
        self._forget_replies()
        self._requests.clear()
        self._recipient_scope = None
        self._polling_suspended = False
        self._suspension_message = ""
        self._send_revision = None
        self._send_result = ""
        self._send_origin_id = None
        self._start_scope()
        if self._has_draft() and not self._scope_review_required:
            self._scope_review_required = True
            self.scope_review_changed.emit(True)
        self.thread_reset.emit()
        self.delivery_changed.emit()
        self.server_target_changed.emit(target)
        if self._visible_views:
            self.controller.start_polling()
        return True

    @property
    def context_status(self) -> str:
        return self._delivery.status

    def retry_pending_context(self, *, origin=None) -> bool:
        return self._delivery.send(origin=origin, retry=True)

    def archive_pending_context(self) -> bool:
        """Called only after an explicit warning about the unknown outcome."""
        pending = self._delivery.pending
        archived = self._delivery.archive()
        if archived and pending is not None:
            self._requests.outbox.remove(pending.wire["idempotency_key"])
        return archived

    @property
    def thread(self) -> dict[str, Any] | None:
        return self._thread

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def sending(self) -> bool:
        """A message is on its way; reading the conversation does not count."""
        return self._deferred_send is not None or (self._busy and not self.controller.background_busy)

    @property
    def repeat_is_safe(self) -> bool:
        """The server recognizes a repeated message by its key."""
        return bool((self._thread or {}).get("idempotent_send"))

    @property
    def unread_replies(self) -> int:
        return self._unread_replies

    @property
    def polling_suspended(self) -> bool:
        return self._polling_suspended

    @property
    def suspension_message(self) -> str:
        return self._suspension_message

    @property
    def scope_review_required(self) -> bool:
        return self._scope_review_required

    def attach_view(self, view: QObject) -> None:
        if self._closed:
            raise RuntimeError("Support chat session is closed")
        key = id(view)
        if key in self._views:
            return
        self._views[key] = weakref.ref(view)
        view.destroyed.connect(lambda _obj=None, view_key=key: self._detach_id(view_key))

    def detach_view(self, view: QObject) -> None:
        self._detach_id(id(view))

    def _detach_id(self, key: int) -> None:
        self._views.pop(key, None)
        if key in self._visible_views:
            self._detach_visibility(key)

    def set_view_visible(self, view: QObject, visible: bool) -> None:
        key = id(view)
        if key not in self._views:
            return
        if visible:
            was_empty = not self._visible_views
            self._visible_views.add(key)
            self._opened = True
            self._reply_watch.stop()
            self.view_activation_changed()
            if was_empty and not self._polling_suspended and not self._discard_inflight_results:
                self.controller.start_polling()
        else:
            self._detach_visibility(key)

    def _chat_in_front(self) -> bool:
        """An open chat behind another window still receives answers, but nobody reads them there."""
        views = [self._views[key]() for key in self._visible_views]
        return any(view is not None and view.isActiveWindow() for view in views)

    def view_activation_changed(self) -> None:
        if self._chat_in_front():
            self._mark_replies_read()

    def _detach_visibility(self, key: int) -> None:
        self._visible_views.discard(key)
        if not self._visible_views:
            self.controller.stop_polling()
            self._watch_for_reply()

    def _awaiting_reply(self) -> bool:
        return bool((self._thread or {}).get("waiting_for_reply"))

    def _request_open(self) -> bool:
        """An offered change is watched for good: the developer may still have to take it back."""
        return any(item["status"] in OPEN_STATUSES or item["change"] for item in self._requests.requests)

    def _watch_for_reply(self) -> None:
        """Keep a rare check while the chat is hidden and the user waits for an answer.

        After a restart there is one check only: regular ones start when the chat has been opened.
        """
        if (self._closed or self._visible_views or not self._opened or self._polling_suspended
                or not (self._awaiting_reply() or self._request_open())):
            self._reply_watch.stop()
        else:
            self._reply_watch.start(REPLY_WATCH_INTERVAL_MS if self._awaiting_reply()
                                    else REQUEST_WATCH_INTERVAL_MS)

    def _check_for_reply(self) -> None:
        if self._closed or self._visible_views:
            return
        if self.controller.idle:
            self.controller.refresh(manual=False)
        # A failed or postponed check is repeated; a loaded thread decides again.
        self._reply_watch.start()

    @staticmethod
    def _reply_ids(thread: dict[str, Any] | None) -> list[int]:
        return [item["id"] for item in (thread or {}).get("messages") or []
                if isinstance(item, dict) and type(item.get("id")) is int
                and item.get("author_role") == "developer"]

    def _set_unread(self, count: int) -> None:
        if count != self._unread_replies:
            self._unread_replies = count
            self.unread_replies_changed.emit(count)

    def _request_versions(self) -> dict[int, int]:
        return {item["number"]: item["state_version"] for item in self._requests.requests}

    def _mark_replies_read(self) -> None:
        if self._thread is not None:
            self._read_message_id = max([0, *self._reply_ids(self._thread)])
            self._seen_requests = self._request_versions()
        self._set_unread(0)
        self._remember_awaited()

    def _forget_replies(self) -> None:
        self._read_message_id = None
        self._seen_requests = {}
        self._reply_watch.stop()
        self._set_unread(0)

    def _count_replies(self) -> None:
        in_front = self._chat_in_front()
        if self._read_message_id is None and not in_front:
            self._restore_read_position()
        if in_front or self._read_message_id is None:
            # The first loaded conversation is the baseline, not a set of news.
            self._mark_replies_read()
        else:
            self._count_unread()
            self._watch_for_reply()

    def _count_unread(self) -> None:
        versions = self._request_versions()
        # A request seen for the first time was made by the person, perhaps on another computer.
        self._seen_requests = {**versions, **self._seen_requests}
        self._set_unread(
            sum(item > self._read_message_id for item in self._reply_ids(self._thread))
            + sum(version > self._seen_requests[number] for number, version in versions.items()))
        self._remember_awaited()

    def request_state_known(self, request: dict[str, Any], *, own: bool) -> None:
        """The person's own action is not news even while the chat is hidden."""
        if self._read_message_id is None:
            return
        if own or self._chat_in_front():
            self._seen_requests[request["number"]] = request["state_version"]
        self._count_unread()

    def _remember_awaited(self) -> None:
        """Keep the read position on disk only while something is awaited or unread."""
        if self._thread is None or self._test_transport or not self._recipient_scope:
            return
        if self._awaiting_reply() or self._request_open() or self._unread_replies:
            self._reply_records.keep(ReplyRecord(
                self.controller.base_url, self._recipient_scope, self._read_message_id or 0,
                dict(self._seen_requests)))
        else:
            self._reply_records.forget(self.controller.base_url, self._recipient_scope)

    def _restore_read_position(self) -> None:
        record = self._reply_records.load()
        if (record is not None and self._recipient_scope
                and (record.origin, record.recipient) == (self.controller.base_url, self._recipient_scope)):
            self._read_message_id, self._seen_requests = record.read_message_id, dict(record.requests)

    def check_saved_replies(self) -> bool:
        """One read after a restart. It issues no guest key and sends nothing that was left unsent."""
        if self._closed or self._thread is not None or self._visible_views or not self.controller.idle:
            return False
        record = self._reply_records.load()
        if record is None or record.origin != self.controller.base_url or not self.controller.has_identity():
            return False
        self._saved_reply_check = True
        self.controller.refresh(manual=False)
        return True

    def _saved_reply_check_ended(self) -> None:
        self._saved_reply_check = False
        # The helper is not needed until the person opens the chat.
        QTimer.singleShot(0, self, lambda: None if self._opened else self.controller.stop_idle_helper())

    def set_draft_text(self, text: str) -> None:
        self.draft.set_text(text)

    def set_attachment(self, path: str) -> None:
        self.draft.set_image_file_path(path)

    def add_observations(self, observations) -> None:
        self.draft.add_observations(observations)

    def set_account_state(self, account_data: dict[str, Any]) -> None:
        # Never carry a prepared draft to a different recipient without review.
        if account_data.get("status") == "error":
            # A failed profile refresh reports logged_in=False while the
            # existing token may still represent the same account.
            return
        token = self._access_token()
        logged_in = bool(token)
        normalized_data = {**account_data, "logged_in": logged_in}
        account_id = str(
            account_data.get("id") or account_data.get("user_id")
            or account_data.get("username") or account_data.get("email") or ""
        ) if logged_in else ""
        scope = (self.controller.base_url, "profile" if logged_in else "guest", account_id)
        only_named = self._auth_scope == (*scope[:2], "") and token == self._scope_token
        changed = scope != self._auth_scope and not only_named
        if changed and self._has_draft():
            if not self._scope_review_required:
                self._scope_review_required = True
                self.scope_review_changed.emit(True)
        self._auth_scope, self._scope_token = scope, token
        if changed:
            self._thread = None
            self._deferred_send = None
            self._forget_replies()
            self._requests.clear()
            self.thread_reset.emit()
            self._polling_suspended = False
            self._suspension_message = ""
            # A reply to a request made under the previous scope must not
            # repopulate the new scope or consume its draft.
            self._discard_inflight_results = self._busy
            self.controller.stop_polling()
            if self._discard_inflight_results:
                self.account_state_changed.emit(normalized_data)
                return
        self.controller.reset_auth_state()
        if self._visible_views and changed:
            self.controller.start_polling()
        self.account_state_changed.emit(normalized_data)

    def review_draft_for_current_account(self) -> None:
        if self._scope_review_required:
            self._scope_review_required = False
            self.scope_review_changed.emit(False)

    def send_draft(self, *, origin: QObject | None = None) -> bool:
        if self._closed or self._scope_review_required or self._discard_inflight_results:
            return False
        if self._busy or self._deferred_send is not None:
            if self._deferred_send is None and self.controller.background_busy:
                # The helper handles one request at a time. The message follows
                # the current read instead of making the user press Send again.
                self._deferred_send = weakref.ref(origin) if origin is not None else (lambda: None)
                return True
            return False
        if self.request_refusal:
            return False
        if self.has_context:
            return self._send_context(origin)
        if self.pending_context_submission or self._delivery.storage_error:
            self._send_origin_id = id(origin) if origin is not None else None
            return self._delivery.error(self.tr("Прежняя отправка контекста не подтверждена. Проверьте её перед новой отправкой."))
        if too_much := reviewed_limit_text(self.draft):
            self._send_origin_id = id(origin) if origin is not None else None
            return self._delivery.error(too_much, "context_unavailable")
        body = self.draft.text.strip()
        file_path = self.draft.image_file_path
        if not body and not file_path:
            return False
        self._send_revision = self.draft.revision
        self._send_result = "pending"
        self._send_origin_id = id(origin) if origin is not None else None
        key = self.message_key()
        self._requests.message_leaves(key, body)
        self.controller.send_message(body, file_path=file_path, idempotency_key=key,
                                     repeatable=self.repeat_is_safe)
        return self._send_result != "error"

    def _send_context(self, origin: QObject | None) -> bool:
        before = self._delivery.pending
        sent = self._delivery.send(origin=origin)
        pending = self._delivery.pending
        if pending is not None and (sent or pending != before):
            wire = pending.wire
            self._requests.message_leaves(wire["idempotency_key"], wire["body"].strip(),
                                          context_sha256=wire["sha256"])
        return sent

    def message_key(self) -> str:
        """The same unsent draft keeps its key across attempts and restarts."""
        path = self.draft.image_file_path
        try:
            stat = os.stat(path) if path else None
        except OSError:
            stat = None
        value = ["support-message.v1", self.draft.draft_id, self.draft.revision,
                 self.draft.text.strip(), path, [stat.st_size, stat.st_mtime_ns] if stat else None]
        return hashlib.sha256(json.dumps(value).encode("utf-8")).hexdigest()

    def _run_deferred_send(self) -> bool:
        """Start the message that waited for a read; False leaves the session idle."""
        deferred, self._deferred_send = self._deferred_send, None
        return deferred is not None and self.send_draft(origin=deferred()) and self._busy

    @property
    def has_context(self) -> bool:
        try:
            return bool(self.draft.delivery_context.observations)
        except ValueError:
            # A broken reference must be fixed, not sent via the plain endpoint.
            return True

    def is_send_origin(self, view: QObject) -> bool:
        return self._send_origin_id is None or self._send_origin_id == id(view)

    def refresh(self, *, manual: bool = True) -> None:
        if not self._closed and not self._discard_inflight_results:
            self.controller.refresh(manual=manual)

    def _on_draft_changed(self, _draft: FeedbackDraft) -> None:
        previous, self._draft_image_path = self._draft_image_path, self.draft.image_file_path
        if previous != self._draft_image_path:
            discard_pasted_image(previous, pasted_images_dir())
        if not self._has_draft() and self._scope_review_required:
            self.review_draft_for_current_account()
        self.draft_changed.emit()

    def _has_draft(self) -> bool:
        return bool(self.draft.text or self.draft.image_file_path or self.draft.observations)

    def _on_thread_loaded(self, thread: dict[str, Any]) -> None:
        if self._discard_inflight_results:
            return
        support = thread.get("context_support")
        recipient_scope = support.get("recipient_scope") if isinstance(support, dict) else None
        if recipient_scope:
            if (self._recipient_scope is not None and recipient_scope != self._recipient_scope
                    and self._has_draft() and not self._scope_review_required):
                self._scope_review_required = True
                self.scope_review_changed.emit(True)
            self._recipient_scope = recipient_scope
        self._thread = thread
        self._polling_suspended = False
        self._suspension_message = ""
        requests_changed = self._requests.update(thread)
        self._count_replies()
        self.thread_loaded.emit(thread)
        self.delivery_changed.emit()
        if requests_changed:
            self.requests_changed.emit()
        if self._saved_reply_check:
            self._saved_reply_check_ended()

    def _on_message_sent(self, thread: dict[str, Any]) -> None:
        if self._discard_inflight_results:
            self._send_revision = None
            self._send_result = "error"
            self._send_origin_id = None
            self._requests.message_accepted(thread)
            return
        self._thread = thread
        requests_changed = self._requests.update(thread)
        self._polling_suspended = False
        self._suspension_message = ""
        if self._send_revision == self.draft.revision:
            self.draft.set_text("")
            self.draft.set_image_file_path("")
        self._send_revision = None
        self._send_result = "accepted"
        self._count_replies()
        self.message_sent.emit(thread)
        self._send_origin_id = None
        if requests_changed:
            self.requests_changed.emit()
        self._requests.message_accepted(thread)

    def _on_error(self, op: str, payload: dict[str, Any]) -> None:
        if op in REQUEST_OPERATIONS:
            self._requests.failed(payload)  # Its card shows the reason.
            return
        if op in {"chat.send", "chat.submit-context", "chat.submit-context-media"}:
            self._send_revision = None
            self._send_result = "error"
            self._requests.message_refused()
        if self._discard_inflight_results:
            self._send_origin_id = None
            return
        if op == "chat.fetch" and self._saved_reply_check:
            self._saved_reply_check_ended()
            if not self._opened:
                self.controller.reset_auth_state()
                return  # Nobody asked for this check; the first opening starts anew.
        exc = SupportChatApiError.from_ipc_error(payload)
        if exc.should_suspend_polling or payload.get("should_suspend_polling"):
            self._polling_suspended = True
            self._suspension_message = str(exc)
            self.controller.stop_polling()
        self.error_occurred.emit(op, payload)
        if op in {"chat.send", "chat.submit-context", "chat.submit-context-media"}:
            self._send_origin_id = None

    def _on_busy_changed(self, busy: bool) -> None:
        self._busy = busy
        if not busy and self._discard_inflight_results:
            self._discard_inflight_results = False
            self.busy_changed.emit(False)
            self.controller.reset_auth_state()
            if self._visible_views:
                self.controller.start_polling()
            elif self._saved_reply_check:
                # The account became known during the check, and its answer was not used.
                self.controller.refresh(manual=False)
            return
        if not busy and self._deferred_send is not None:
            if self.controller.retiring:
                return  # The finished helper reports idle once more.
            if self._run_deferred_send():
                return
        self.busy_changed.emit(busy)

    def cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._account_update_signal is not None:
            try:
                self._account_update_signal.disconnect(self.set_account_state)
            except (RuntimeError, TypeError):
                pass
            self._account_update_signal = None
        self._deferred_send = None
        self._requests.close()
        self._reply_watch.stop()
        self._visible_views.clear()
        self._views.clear()
        self.draft.unsubscribe(self._on_draft_changed)
        self.controller.cleanup()
