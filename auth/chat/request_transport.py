"""HTTP operations on requests, run in the helper process. All of them are safe to repeat.

The site recognizes the document of a request and the state version of an action, so a repeat
after a lost answer creates nothing new.
"""

from __future__ import annotations

import base64
from typing import Any

import requests

from runtime.program_changes.documents import MAX_SIGNED_BYTES, ChangeRefused, read_request as read_document
from screph_process.messages import translate
from utils.server_client import ServerClientError, read_response_bytes

from .request_contract import ACTIONS, MAX_NOTE, NOTE_REQUIRED, clean_requests, read_request


def run_request_operation(client, auth_context: dict[str, Any], operation: str,
                          command: dict[str, Any]) -> dict[str, Any]:
    return {
        "chat.create-request": _create, "chat.act-request": _act,
        "chat.fetch-change": _fetch_change, "chat.request-deletion": _ask_deletion,
    }[operation](client, auth_context, command)


def _refuse(code: str):
    from .api import SupportChatApiError

    return SupportChatApiError(translate("AccountMessages", "Сервер не выполнил действие с запросом."), code=code)


def _call(client, auth_context: dict[str, Any], method: str, path: str, *, operation: str, json=None):
    from .api import _auth_mode

    mode = _auth_mode(auth_context)
    request = client._request_profile if mode == "profile" else client._request_guest
    return request(method, f"/api/user_management/{mode}/support-chat/{path}", auth_context,
                   operation=operation, repeatable=True, **({"json": json} if json is not None else {}))


def _create(client, auth_context, command) -> dict[str, Any]:
    document, message_id = command.get("document"), command.get("message_id")
    try:
        expected = read_document(document.encode("utf-8")).sha256
    except (AttributeError, UnicodeEncodeError, ChangeRefused) as error:
        raise _refuse("request_invalid") from error
    diagnostics = command.get("diagnostics")
    if type(message_id) is not int or message_id <= 0 or not (
            diagnostics is None or type(diagnostics) is dict and set(diagnostics) == {"report_id", "bundle_sha256"}):
        raise _refuse("request_invalid")
    answer = client._decode_json_response(_call(
        client, auth_context, "POST", "requests/", operation="send",
        json={"document": document, "message_id": message_id, "ai_consent": command.get("ai_consent") is True,
              "diagnostics": diagnostics}))
    request = read_request(answer.get("request"))
    if request is None or request["document_sha256"] != expected:
        raise _refuse("request_answer_mismatch")
    return {"request": request}


def _request_number(command: dict[str, Any]) -> int:
    number = command.get("number")
    if type(number) is not int or number <= 0:
        raise _refuse("request_invalid")
    return number


def _act(client, auth_context, command) -> dict[str, Any]:
    number, action, version = _request_number(command), command.get("action"), command.get("state_version")
    note = str(command.get("note") or "").strip()
    if (action not in ACTIONS or type(version) is not int or len(note) > MAX_NOTE
            or action in NOTE_REQUIRED and not note):
        raise _refuse("request_invalid")
    response = _call(client, auth_context, "POST", f"requests/{number}/actions/", operation="send",
                     json={"action": action, "state_version": version, "note": note})
    try:
        if response.status_code == 409:
            # The refusal carries the current state, which replaces the outdated card.
            answer = client._read_json_response(response)
            request = read_request(answer.get("request"))
            if answer.get("code") != "state_changed" or request is None or request["number"] != number:
                raise client._error_from_payload(response.status_code, answer)
            return {"request": request, "state_changed": True}
        answer = client._decode_json_response(response)
    finally:
        response.close()
    request = read_request(answer.get("request"))
    if request is None or request["number"] != number:
        raise _refuse("request_answer_mismatch")
    return {"request": request, "state_changed": False}


def _fetch_change(client, auth_context, command) -> dict[str, Any]:
    """Exact bytes of the signed file. The site is not trusted: the signature is checked by the store."""
    from .api import SupportChatApiError

    response = _call(client, auth_context, "GET", f"requests/{_request_number(command)}/change/",
                     operation="download")
    try:
        if not 200 <= response.status_code < 300:
            raise client._error_from_response(response)
        data = read_response_bytes(response, max_bytes=MAX_SIGNED_BYTES, label="Signed program change")
    except (ServerClientError, requests.RequestException) as error:
        raise SupportChatApiError(
            translate("AccountMessages", "Не удалось загрузить изменение целиком."),
            code="change_download_failed", debug_detail=type(error).__name__) from None
    finally:
        response.close()
    return {"content_base64": base64.b64encode(data).decode("ascii")}


def _ask_deletion(client, auth_context, command) -> dict[str, Any]:
    requested = command.get("requested")
    if type(requested) is not bool:
        raise _refuse("request_invalid")
    answer = client._decode_json_response(_call(
        client, auth_context, "POST", "deletion/", operation="send", json={"requested": requested}))
    clean_requests(answer)
    moment = answer.get("deletion_requested_at")
    if moment is None or bool(moment) is not requested:
        raise _refuse("request_answer_mismatch")
    return {"deletion_requested_at": moment}
