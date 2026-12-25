"""Durable context delivery lifecycle for the shared support session."""

import json
import logging

from PySide6.QtCore import QObject, Signal

from feedback.delivery_store import DeliveryStore
from feedback.media_contract import USER_IMAGE_SCHEMA
from feedback.paths import get_feedback_dir
from feedback.server_support import additional_schemas
from feedback.submission import Submission, capability, validate_receipt
from feedback.media_submission import MediaSubmission, media_capability, validate_submission_wire, SCHEMA as MEDIA_SCHEMA
from ui_common.support_message_edit import reviewed_limit_text
from .api import SupportChatApiError
from .context_delivery import NOT_SENT, REFUSED

logger = logging.getLogger(__name__)

# The server certainly has no copy after one of these. Every other error leaves the result unknown.
_NOT_ACCEPTED = frozenset({NOT_SENT, REFUSED, "support_chat_storage_unavailable", "context_helper_unavailable"})
_OPERATIONS = frozenset({"chat.submit-context", "chat.submit-context-media"})


class ContextDelivery(QObject):
    # The key of a message that never reached the server; its content is still in the draft.
    withdrawn = Signal(str)

    def __init__(self, session, store=None):
        super().__init__(session)
        self.session = session
        self.store = store or DeliveryStore(get_feedback_dir() / "pending-submission.json")
        self.record = None
        self.storage_error = False
        self.inflight = None
        self._starting = False
        try:
            self.record = self.store.load()
        except (OSError, ValueError, TypeError, RecursionError):
            self.storage_error = True
        # A message found at start may have been on its way when the program closed.
        self._may_be_accepted = self.pending is not None
        session.controller.context_submitted.connect(self.accepted)
        session.controller.error_occurred.connect(self._failed)

    @property
    def pending(self):
        return self.record[0] if self.record and not self.record[1] else None

    @property
    def unresolved(self):
        """The pending message that waits for the person, not one on its way right now."""
        return self.pending if self.inflight is None else None

    @property
    def support(self):
        try:
            with_media = bool(self.session.draft.delivery_media)
        except ValueError:
            with_media = False
        return (self.session.thread or {}).get("context_media_support" if with_media else "context_support")

    @property
    def status(self):
        if self.storage_error:
            return self.tr("Не удалось прочитать сохранённую отправку. Черновик сохранён; проверьте локальное хранилище.")
        if self.session.draft.image_file_path:
            return self._plain_file_status()
        if too_much := reviewed_limit_text(self.session.draft):
            return too_much
        try:
            context = self.session.draft.delivery_context
            media = self.session.draft.delivery_media
        except ValueError:
            return self.tr("Снимок одной из ссылок отсутствует. Удалите эту ссылку или выберите объект заново.")
        try:
            (media_capability if media else capability)(self.support)
        except ValueError:
            return self.tr("Отправка контекста недоступна на этом сервере. Обновите чат или сохраните контекст локально.")
        if context.observations:
            try:
                (MediaSubmission if media else Submission).freeze(
                    self.session.draft, self.support, self.session.controller.base_url)
            except (ValueError, TypeError):
                # An owner gives no schema to an object which only agents understand.
                names = dict.fromkeys(f"«{item.label}»" for item in context.observations
                                      if item.target.kind == "domain" and "schema" not in json.loads(item.properties_json))
                if names:
                    return self.tr("Поддержка не принимает: {names}. Такие объекты понимает только агент, уберите их "
                                   "из сообщения. При новом выборе клавиша Tab переключает на элемент интерфейса."
                                   ).format(names=", ".join(names))
                return self.tr("Этот контекст не соответствует поддерживаемой сервером политике отправки метаданных.")
        return ""

    def _plain_file_status(self):
        """The interface moves the file among the objects itself where the server accepts that."""
        try:
            accepted = USER_IMAGE_SCHEMA in additional_schemas(
                (self.session.thread or {}).get("context_media_support"))
        except ValueError:
            accepted = False
        if accepted:
            return self.tr("Изображение добавляется к объектам. Если это не удалось, уберите его и добавьте снова.")
        return self.tr("Этот сервер принимает изображение только без объектов. "
                       "Уберите изображение или ссылки на объекты.")

    def error(self, message, code="context_delivery_unresolved"):
        self.session._on_error("chat.submit-context", SupportChatApiError(
            message, code=code).to_ipc_error())
        return False

    def _clear_matching_draft(self, submission):
        try:
            matches = submission.matches(self.session.draft, self.support,
                                         self.session.controller.base_url)
        except (ValueError, TypeError, RecursionError):
            matches = False
        if matches:
            self.session.draft.clear()

    def send(self, *, origin=None, retry=False):
        session = self.session
        if session._closed or session.busy or session._discard_inflight_results or session.scope_review_required:
            return False
        session._send_origin_id = id(origin) if origin is not None else None
        if self.storage_error:
            return self.error(self.status)
        try:
            if retry:
                submission = self.pending
                if submission is None:
                    return False
                support = (session.thread or {}).get("context_media_support" if submission.wire["schema"] == MEDIA_SCHEMA else "context_support")
                (media_capability if submission.wire["schema"] == MEDIA_SCHEMA else capability)(support)
                validate_submission_wire(submission.wire, support)
                if submission.base_url != session.controller.base_url:
                    raise ValueError("Server changed")
            else:
                if self.status:
                    return self.error(self.status, "context_unavailable")
                candidate = (MediaSubmission if session.draft.delivery_media else Submission).freeze(
                    session.draft, self.support, session.controller.base_url)
                accepted = self.store.accepted_submission(candidate)
                if accepted is not None:
                    self._clear_matching_draft(accepted)
                    return True
                if self.record and (self.record[0].draft_id, self.record[0].revision, self.record[0].base_url,
                                    self.record[0].wire["sha256"]) == (candidate.draft_id, candidate.revision,
                                                                    candidate.base_url, candidate.wire["sha256"]):
                    submission, already_accepted = self.record
                    if already_accepted:
                        self._clear_matching_draft(submission)
                        return True
                elif self.pending:
                    return self.error(self.tr("Прежняя отправка не подтверждена. Проверьте и повторите её либо переместите в локальный архив перед новой отправкой."))
                else:
                    submission = candidate
                    self._may_be_accepted = False
            # The immutable snapshot is durable before any IPC/network side effect.
            self.store.save(submission)
            self.record = (submission, False)
        except (OSError, ValueError, TypeError, RecursionError):
            return self.error(self.tr("Отправка не начата: сохранённый контекст, сервер или получатель не совпадает, либо хранилище недоступно."))
        self.inflight = submission
        session._send_result = "pending"
        session.delivery_changed.emit()
        self._starting = True
        try:
            session.controller.submit_context(submission)
        finally:
            self._starting = False
        return session._send_result != "error"

    def _failed(self, op, payload):
        """Give the draft back when nothing arrived; keep the record when that is not certain."""
        submission = self.inflight
        if submission is None or op not in _OPERATIONS:
            return
        self.inflight = None
        # An error before the call returns means that the helper has not received the message.
        not_accepted = not self._may_be_accepted and (self._starting or payload.get("code") in _NOT_ACCEPTED)
        # A draft that was edited or cleared meanwhile no longer holds this message; only the record does.
        if not_accepted and submission.source_sha256 == submission.source_digest(self.session.draft):
            try:
                self.store.withdraw(submission)
            except (OSError, ValueError):
                logger.warning("A message that was not sent stays pending: its record is not removed", exc_info=True)
            else:
                self.record = None
                self.withdrawn.emit(submission.wire["idempotency_key"])
        elif not not_accepted:
            self._may_be_accepted = True
        self.session.delivery_changed.emit()

    def accepted(self, result):
        session = self.session
        submission = self.inflight
        self.inflight = None
        if submission is None:
            return
        try:
            validate_receipt(result, submission.wire)
            self.store.save(submission, receipt=result["receipt"])
        except (OSError, ValueError, TypeError, RecursionError):
            self._may_be_accepted = True
            session.delivery_changed.emit()
            self.error(self.tr("Результат отправки неизвестен: подтверждение не проверено или не сохранено. Повторите прежнюю отправку."))
            return
        self.record, self._may_be_accepted = (submission, True), False
        session.delivery_changed.emit()
        if session._discard_inflight_results:
            session._send_result = "error"
            session._send_origin_id = None
            return
        self._clear_matching_draft(submission)
        session._send_revision = None
        session._on_message_sent(result["thread"])

    def archive(self):
        if self.session.busy or (self.pending is None and not self.storage_error):
            return False
        try:
            if self.storage_error:
                self.store.archive_unreadable()
            else:
                self.store.archive(self.pending)
        except (OSError, ValueError):
            return self.error(self.tr("Не удалось переместить прежнюю отправку в локальный архив."))
        self.record, self.inflight, self._may_be_accepted = None, None, False
        self.storage_error = False
        self.session.delivery_changed.emit()
        return True
