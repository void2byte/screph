"""HTTP context delivery kept separate from legacy text/image transport.

The caller must be able to tell a message that the server certainly does not have
from one with an unknown result, because only the second needs a decision of the
person. The error code carries that difference out of the helper process.
"""

from feedback.submission import validate_wire, validate_receipt
from screph_process.messages import translate

NOT_SENT = "context_not_sent"
REFUSED = "context_refused"
RESULT_UNKNOWN = "context_result_unknown"
# The guest storage of the server is full; nothing was written.
_NO_SPACE = 507


def submit_context(client, auth_context: dict, wire: object) -> dict:
    from .api import SupportChatApiError

    try:
        validate_wire(wire)
        # Refresh scope/capability in this authenticated helper request; cached
        # desktop capability cannot authorize another account or old server.
        thread = current_thread(client, auth_context)
        if thread.get("context_support") is None:
            raise ValueError("Context delivery capability unavailable")
        validate_wire(wire, thread["context_support"])
    except ValueError as exc:
        raise SupportChatApiError(
            translate(
                "AccountMessages",
                "Отправка контекста недоступна: проверьте сервер и получателя.",
            ),
            code=NOT_SENT) from exc
    return post_submission(client, auth_context, "context-submissions", wire, json=wire)


def current_thread(client, auth_context: dict) -> dict:
    """Read the conversation before sending; a failure here proves that nothing was sent."""
    from .api import SupportChatApiError

    try:
        return client.fetch_thread(auth_context)
    except SupportChatApiError as exc:
        if exc.should_suspend_polling:
            raise
        raise SupportChatApiError(
            translate("AccountMessages", "{reason} Сообщение осталось в программе.").format(reason=exc),
            code=NOT_SENT, status_code=exc.status_code, retryable=exc.retryable,
            debug_detail=f"{exc.code}: {exc.debug_detail}") from exc


def post_submission(client, auth_context: dict, endpoint: str, wire: dict, **body) -> dict:
    """Send the exact submission and repeat it once: the server knows its key and keeps one copy."""
    from .api import SupportChatApiError, _auth_mode, sanitize_thread_payload

    result = _post(client, auth_context, f"/api/user_management/{_auth_mode(auth_context)}/support-chat/{endpoint}/",
                   body)
    try:
        validate_receipt(result, wire)
    except ValueError as exc:
        raise SupportChatApiError(
            translate(
                "AccountMessages",
                "Результат отправки неизвестен: подтверждение не совпало. Повторите "
                "прежнюю отправку.",
            ),
            code="context_receipt_mismatch") from exc
    return {"receipt": result["receipt"], "thread": sanitize_thread_payload(result["thread"])}


def _post(client, auth_context, path, body):
    from .api import SupportChatApiError, _auth_mode, _sleep_before_retry

    request = client._request_profile if _auth_mode(auth_context) == "profile" else client._request_guest
    lost = False
    while True:
        try:
            return client._decode_json_response(request("POST", path, auth_context, operation="send", **body))
        except SupportChatApiError as exc:
            status = exc.status_code or 0
            refused = exc.should_suspend_polling or status == _NO_SPACE or 400 <= status < 500 and status != 408
            if refused and lost:
                # The refusal is about the repetition; the first copy may have been accepted.
                raise SupportChatApiError(
                    translate("AccountMessages", "Результат отправки неизвестен. Повторите прежнюю отправку."),
                    code=RESULT_UNKNOWN, status_code=exc.status_code, debug_detail=f"{exc.code}: {exc}") from exc
            if refused and not exc.should_suspend_polling:
                raise SupportChatApiError(
                    translate("AccountMessages", "Сервер не принял сообщение: {reason}").format(reason=exc),
                    code=REFUSED, status_code=exc.status_code, retryable=exc.retryable,
                    debug_detail=f"{exc.code}: {exc.debug_detail}") from exc
            if refused or lost or not (exc.retryable or exc.code == "invalid_json"):
                raise
            lost = True
            _sleep_before_retry(1)
