import json
import logging
import os
import random
import re
import time
from urllib.parse import urljoin, urlparse
from pathlib import Path
from typing import Any, Dict

import requests

from utils.environment import is_development
from .request_contract import clean_requests
from .server_route import ORIGINS, REMOTE_ORIGIN
from utils.server_client import (
    NoRedirectSession,
    ServerClientError,
    assert_supported_download_url,
    read_response_bytes,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

GUEST_TOKEN_HEADER = "X-Guest-Chat-Key"
PROFILE_AUTH_SCHEME = "Bearer"
SUPPORT_CHAT_USER_AGENT = "ScrephDesktopSupportChat/2.0"
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_DOWNLOAD_BYTES = 8 * 1024 * 1024
MAX_JSON_RESPONSE_BYTES = 2 * 1024 * 1024

ALLOWED_ATTACHMENT_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(authorization|access[_-]?token|refresh[_-]?token|guest[_-]?token|"
    r"x-guest-chat-key)=([^&\s]+)"
)
TOKEN_VALUE_RE = re.compile(r"(?i)\b(Bearer|Token)\s+[A-Za-z0-9._~+/=-]+")


class SupportChatApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        status_code: int | None = None,
        retryable: bool = False,
        debug_detail: str = "",
    ):
        super().__init__(message)
        self.code = str(code or "").strip()
        self.status_code = status_code
        self.retryable = bool(retryable)
        self.debug_detail = redact_sensitive(debug_detail)

    @property
    def should_suspend_polling(self) -> bool:
        return self.code == "support_chat_storage_unavailable"

    def to_ipc_error(self) -> dict[str, Any]:
        return {
            "code": self.code or "support_chat_error",
            "user_message": str(self),
            "status_code": self.status_code,
            "retryable": self.retryable,
            "debug_detail": self.debug_detail,
            "should_suspend_polling": self.should_suspend_polling,
        }

    @classmethod
    def from_ipc_error(cls, payload: dict[str, Any] | None) -> "SupportChatApiError":
        data = payload if isinstance(payload, dict) else {}
        return cls(
            str(data.get("user_message") or translate("AccountMessages", "Ошибка чата поддержки.")),
            code=str(data.get("code") or "support_chat_error"),
            status_code=_optional_int(data.get("status_code")),
            retryable=bool(data.get("retryable", False)),
            debug_detail=str(data.get("debug_detail") or ""),
        )


def redact_sensitive(value: object) -> str:
    text = str(value or "")
    text = TOKEN_VALUE_RE.sub(r"\1 <redacted>", text)
    return SENSITIVE_KEY_RE.sub(r"\1=<redacted>", text)


def get_default_api_base_url() -> str:
    return REMOTE_ORIGIN


def get_default_verify_ssl(base_url: str | None = None) -> str | bool:
    if (
        base_url is not None
        and base_url.rstrip("/") == "https://127.0.0.1:8000"
        and is_development()
    ):
        from utils.dev_server_launcher import get_dev_server_cert_path

        cert_path = get_dev_server_cert_path()
        if cert_path.is_file():
            return str(cert_path)
    return True


def validate_attachment_path(file_path: str) -> tuple[Path, str, int]:
    raw_path = str(file_path or "").strip()
    if not raw_path:
        raise SupportChatApiError(
            translate("AccountMessages", "Файл вложения не выбран."),
            code="attachment_missing",
        )

    path = Path(raw_path).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except Exception as exc:
        raise SupportChatApiError(
            translate("AccountMessages", "Файл вложения не найден."),
            code="attachment_missing",
            debug_detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    if not resolved.is_file():
        raise SupportChatApiError(
            translate("AccountMessages", "Вложение должно быть обычным файлом."),
            code="attachment_not_file",
        )

    suffix = resolved.suffix.lower()
    mime_type = ALLOWED_ATTACHMENT_MIME_TYPES.get(suffix)
    if not mime_type:
        raise SupportChatApiError(
            translate(
                "AccountMessages",
                "Поддерживаются только изображения PNG, JPG, GIF, WEBP и BMP.",
            ),
            code="attachment_type_not_allowed",
        )

    try:
        size = resolved.stat().st_size
    except OSError as exc:
        raise SupportChatApiError(
            translate("AccountMessages", "Не удалось прочитать размер вложения."),
            code="attachment_stat_failed",
            debug_detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    if size <= 0:
        raise SupportChatApiError(
            translate("AccountMessages", "Вложение пустое."),
            code="attachment_empty",
        )
    if size > MAX_ATTACHMENT_BYTES:
        raise SupportChatApiError(
            translate("AccountMessages", "Изображение должно быть не больше 8 МБ."),
            code="attachment_too_large",
        )

    try:
        with resolved.open("rb") as handle:
            header = handle.read(16)
    except OSError as exc:
        raise SupportChatApiError(
            translate("AccountMessages", "Не удалось открыть вложение."),
            code="attachment_open_failed",
            debug_detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    if not _matches_image_signature(suffix, header):
        raise SupportChatApiError(
            translate("AccountMessages", "Тип изображения не совпадает с содержимым файла."),
            code="attachment_signature_mismatch",
        )

    return resolved, mime_type, size


def sanitize_thread_payload(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise SupportChatApiError(
            translate("AccountMessages", "Сервер вернул некорректную структуру чата."),
            code="invalid_thread_payload",
        )
    payload = dict(payload)
    payload.pop("guest_token", None)
    clean_requests(payload)
    messages = payload.get("messages")
    if messages is None:
        payload["messages"] = []
        return payload
    if not isinstance(messages, list):
        raise SupportChatApiError(
            translate("AccountMessages", "Сервер вернул некорректный список сообщений."),
            code="invalid_thread_messages",
        )
    return payload


class SupportChatHttpClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        verify_ssl: str | bool | None = None,
        session: requests.Session | None = None,
        test_loopback: bool = False,
    ):
        self.base_url = str(base_url or get_default_api_base_url()).rstrip("/")
        expected_verify = get_default_verify_ssl(self.base_url)
        if verify_ssl is None:
            self.verify_ssl = expected_verify
        elif verify_ssl is True or (
            isinstance(verify_ssl, str) and verify_ssl == expected_verify
        ):
            self.verify_ssl = verify_ssl
        else:
            raise SupportChatApiError(
                translate("AccountMessages", "Недопустимая настройка проверки сертификата чата."),
                code="invalid_tls_verification",
            )
        self._test_loopback = test_loopback is True
        if self._test_loopback:
            if session is not None:
                raise SupportChatApiError("Test transport requires a fresh isolated session", code="invalid_test_identity")
            from .endpoint_policy import validate_test_endpoint
            try:
                validate_test_endpoint(self.base_url)
            except ValueError as error:
                raise SupportChatApiError("Invalid loopback test endpoint", code="invalid_api_url") from error
        elif self.base_url not in ORIGINS.values():
            raise SupportChatApiError("Unknown support chat server", code="invalid_api_url")
        self._absolute_url(self.base_url)
        self._owns_session = session is None
        self.session = NoRedirectSession() if session is None else session
        if self._test_loopback and self._owns_session:
            # No ambient proxy or .netrc credentials may enter the isolated fixture.
            self.session.trust_env = False

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def fetch_thread(self, auth_context: dict[str, Any]) -> Dict[str, Any]:
        mode = _auth_mode(auth_context)
        if mode == "profile":
            response = self._request_profile(
                "GET",
                "/api/user_management/profile/support-chat/",
                auth_context,
                operation="fetch",
            )
        else:
            response = self._request_guest(
                "GET",
                "/api/user_management/guest/support-chat/",
                auth_context,
                operation="fetch",
            )
        return sanitize_thread_payload(self._decode_json_response(response))

    def submit_context(self, auth_context: dict[str, Any], submission: dict) -> dict:
        from .context_delivery import submit_context
        return submit_context(self, auth_context, submission)

    def send_message(
        self,
        auth_context: dict[str, Any],
        body: str = "",
        *,
        file_path: str = "",
        idempotency_key: str = "",
        repeatable: bool = False,
    ) -> Dict[str, Any]:
        text = str(body or "").strip()
        file_path = str(file_path or "").strip()
        if not text and not file_path:
            raise SupportChatApiError(
                translate(
                    "AccountMessages",
                    "Нужно отправить текст сообщения или прикрепить изображение.",
                ),
                code="empty_message",
            )

        files = None
        data = None
        json_payload = None
        mode = _auth_mode(auth_context)
        endpoint = (
            "/api/user_management/profile/support-chat/"
            if mode == "profile"
            else "/api/user_management/guest/support-chat/"
        )

        if file_path:
            path, mime_type, expected_size = validate_attachment_path(file_path)
            try:
                with path.open("rb") as handle:
                    before = os.fstat(handle.fileno())
                    content = handle.read(MAX_ATTACHMENT_BYTES + 1)
                    after = os.fstat(handle.fileno())
            except OSError as exc:
                raise SupportChatApiError(
                    translate("AccountMessages", "Не удалось прочитать вложение."), code="attachment_open_failed",
                ) from exc
            if (len(content) != expected_size or len(content) > MAX_ATTACHMENT_BYTES
                    or before.st_mtime_ns != after.st_mtime_ns
                    or not _matches_image_signature(path.suffix, content[:16])):
                raise SupportChatApiError(
                    translate("AccountMessages", "Вложение изменилось во время чтения."), code="attachment_changed",
                )
            files = {"image": (path.name, content, mime_type)}
            data = {"body": text}
        else:
            json_payload = {"body": text}

        headers = {}
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)

        if mode == "profile":
            response = self._request_profile(
                "POST",
                endpoint,
                auth_context,
                data=data,
                json=json_payload,
                files=files,
                headers=headers,
                operation="send",
                repeatable=repeatable and bool(idempotency_key),
            )
        else:
            if data is not None:
                data.update({"source": "desktop_guest", "display_name": ""})
            else:
                json_payload = {
                    "source": "desktop_guest",
                    "display_name": "",
                    "body": text,
                }
            response = self._request_guest(
                "POST",
                endpoint,
                auth_context,
                data=data,
                json=json_payload,
                files=files,
                headers=headers,
                operation="send",
                repeatable=repeatable and bool(idempotency_key),
            )
        return sanitize_thread_payload(self._decode_json_response(response))

    def download_attachment(self, auth_context: dict[str, Any], url: str) -> bytes:
        absolute_url = self._absolute_url(url)
        mode = _auth_mode(auth_context)
        if mode == "profile":
            response = self._request_profile(
                "GET",
                absolute_url,
                auth_context,
                operation="download",
                stream=True,
            )
        else:
            response = self._request_guest(
                "GET",
                absolute_url,
                auth_context,
                operation="download",
                stream=True,
            )
        try:
            if not 200 <= response.status_code < 300:
                raise self._error_from_response(response)
            return read_response_bytes(
                response, max_bytes=MAX_PREVIEW_DOWNLOAD_BYTES, label="Support attachment",
            )
        except (ServerClientError, requests.RequestException) as exc:
            raise SupportChatApiError(
                translate(
                    "AccountMessages",
                    "Не удалось загрузить вложение целиком в пределах 8 МБ.",
                ),
                code="attachment_preview_invalid", debug_detail=str(exc),
            ) from exc
        finally:
            response.close()

    def _request_profile(
        self,
        method: str,
        path_or_url: str,
        auth_context: dict[str, Any],
        *,
        operation: str,
        repeatable: bool = False,
        **kwargs,
    ):
        if self._test_loopback:
            raise SupportChatApiError("Test transport is guest-only", code="invalid_test_identity")
        token = str(auth_context.get("access_token") or "").strip()
        if not token:
            raise SupportChatApiError(
                translate("AccountMessages", "Требуется авторизация для чата аккаунта."),
                code="auth_token_missing",
            )
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"{PROFILE_AUTH_SCHEME} {token}"
        return self._safe_request(
            method,
            path_or_url,
            headers=headers,
            operation=operation,
            repeatable=repeatable or method.upper() == "GET",
            **kwargs,
        )

    def _request_guest(
        self,
        method: str,
        path_or_url: str,
        auth_context: dict[str, Any],
        *,
        operation: str,
        repeatable: bool = False,
        **kwargs,
    ):
        if self._test_loopback:
            from .endpoint_policy import validate_test_endpoint
            try:
                validate_test_endpoint(self.base_url, auth_context)
            except ValueError as error:
                raise SupportChatApiError("Invalid test identity", code="invalid_test_identity") from error
        token = str(auth_context.get("guest_token") or "").strip()
        if not token:
            raise SupportChatApiError(
                translate("AccountMessages", "Гостевой ключ чата не найден."),
                code="guest_token_missing",
            )
        headers = dict(kwargs.pop("headers", {}) or {})
        headers[GUEST_TOKEN_HEADER] = token
        return self._safe_request(
            method,
            path_or_url,
            headers=headers,
            operation=operation,
            repeatable=repeatable or method.upper() == "GET",
            **kwargs,
        )

    def _safe_request(
        self,
        method: str,
        path_or_url: str,
        *,
        headers: dict[str, str] | None = None,
        operation: str,
        repeatable: bool,
        **kwargs,
    ):
        url = self._absolute_url(path_or_url)
        request_headers = dict(headers or {})
        if self._test_loopback and any(key.lower() == "authorization" for key in request_headers):
            raise SupportChatApiError("Test transport is guest-only", code="invalid_test_identity")
        request_headers.setdefault("Accept", "application/json")
        request_headers.setdefault("User-Agent", SUPPORT_CHAT_USER_AGENT)

        timeout = _timeout_for_operation(operation, bool(kwargs.get("files")))
        kwargs["stream"] = True
        kwargs["allow_redirects"] = False
        reading = method.upper() == "GET"
        # A message is repeated once: the user is waiting next to the Send button.
        attempts = (3 if reading else 2) if repeatable else 1
        last_exc: Exception | None = None

        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                response = self.session.request(
                    method=method,
                    url=url,
                    headers=request_headers,
                    timeout=timeout,
                    verify=self.verify_ssl,
                    **kwargs,
                )
                duration_ms = int((time.monotonic() - started) * 1000)
                logger.info(
                    "Support chat HTTP %s completed: operation=%s status=%s duration_ms=%s",
                    method.upper(),
                    operation,
                    getattr(response, "status_code", "?"),
                    duration_ms,
                )
                if 300 <= response.status_code < 400:
                    response.close()
                    raise SupportChatApiError(
                        translate("AccountMessages", "Сервер чата вернул перенаправление."), code="redirect_rejected",
                        status_code=response.status_code,
                    )
                if (
                    response.status_code in RETRYABLE_STATUS_CODES
                    and (reading or response.status_code != 429)
                    and attempt < attempts
                ):
                    response.close()
                    _sleep_before_retry(attempt)
                    continue
                return response
            except requests.Timeout as exc:
                last_exc = exc
                logger.warning(
                    "Support chat HTTP timeout: operation=%s attempt=%s/%s detail=%s",
                    operation,
                    attempt,
                    attempts,
                    redact_sensitive(exc),
                )
                if attempt < attempts:
                    _sleep_before_retry(attempt)
                    continue
            except requests.RequestException as exc:
                last_exc = exc
                if _is_local_https_protocol_mismatch(self.base_url, exc):
                    logger.error(
                        "Support chat local API protocol mismatch: base_url=%s "
                        "operation=%s detail=%s",
                        self.base_url,
                        operation,
                        redact_sensitive(exc),
                    )
                    raise SupportChatApiError(
                        "Local API is not serving HTTPS on the configured URL. "
                        "Stop the process on port 8000 or restart the Screph HTTPS "
                        "development server.",
                        code="local_dev_https_protocol_mismatch",
                        retryable=True,
                        debug_detail=f"{type(exc).__name__}: {exc}",
                    ) from exc
                if isinstance(exc, requests.exceptions.SSLError):
                    logger.error(
                        "Support chat TLS verification failed: operation=%s detail=%s",
                        operation,
                        redact_sensitive(exc),
                    )
                    local_dev = self.base_url == "https://127.0.0.1:8000" and is_development()
                    message = (
                        translate(
                            "AccountMessages",
                            "Не удалось проверить сертификат локального HTTPS-сервера "
                            "чата. Проверьте сертификат сервера разработки.",
                        )
                        if local_dev else
                        translate(
                            "AccountMessages",
                            "Не удалось проверить HTTPS-сертификат сервера чата. Проверьте "
                            "адрес сервера и подключение.",
                        )
                    )
                    raise SupportChatApiError(
                        message,
                        code="tls_verification_failed",
                        retryable=False,
                        debug_detail=f"{type(exc).__name__}: {exc}",
                    ) from exc
                logger.warning(
                    "Support chat HTTP request failed: operation=%s attempt=%s/%s detail=%s",
                    operation,
                    attempt,
                    attempts,
                    redact_sensitive(exc),
                )
                if attempt < attempts:
                    _sleep_before_retry(attempt)
                    continue

        if isinstance(last_exc, requests.Timeout):
            raise SupportChatApiError(
                translate("AccountMessages", "Сервер долго не отвечает. Попробуйте ещё раз."),
                code="timeout",
                retryable=True,
                debug_detail=f"{type(last_exc).__name__}: {last_exc}",
            ) from last_exc
        if last_exc is not None:
            raise SupportChatApiError(
                translate("AccountMessages", "Не удалось подключиться к серверу чата."),
                code="network_error",
                retryable=True,
                debug_detail=f"{type(last_exc).__name__}: {last_exc}",
            ) from last_exc
        raise SupportChatApiError(translate("AccountMessages", "Ошибка запроса к серверу."), code="request_failed")

    def _read_json_response(self, response) -> Dict[str, Any]:
        try:
            payload = json.loads(read_response_bytes(
                response, max_bytes=MAX_JSON_RESPONSE_BYTES, label="Support response",
            ))
        except (ValueError, ServerClientError, requests.RequestException) as exc:
            raise SupportChatApiError(
                translate("AccountMessages", "Сервер вернул некорректный JSON."), code="invalid_json",
                debug_detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        if not isinstance(payload, dict):
            raise SupportChatApiError(
                translate("AccountMessages", "Сервер вернул некорректный JSON."), code="invalid_json_shape",
            )
        return payload

    def _decode_json_response(self, response) -> Dict[str, Any]:
        if response is None:
            raise SupportChatApiError(translate("AccountMessages", "Сервер не ответил."), code="empty_response")
        try:
            if not 200 <= response.status_code < 300:
                raise self._error_from_response(response)
            return self._read_json_response(response)
        finally:
            response.close()

    def _error_from_response(self, response) -> SupportChatApiError:
        payload: dict[str, Any] = {}
        try:
            parsed = self._read_json_response(response)
            if isinstance(parsed, dict):
                payload = parsed
        except Exception:
            payload = {}
        return self._error_from_payload(response.status_code, payload)

    @staticmethod
    def _error_from_payload(status_code: int, payload: dict[str, Any]) -> SupportChatApiError:
        code = str(payload.get("code") or "").strip()
        detail = str(payload.get("detail") or payload.get("message") or "").strip()
        return SupportChatApiError(
            detail or f"HTTP {status_code}",
            code=code or f"http_{status_code}",
            status_code=status_code,
            retryable=status_code in RETRYABLE_STATUS_CODES,
            debug_detail=f"HTTP {status_code}",
        )

    def _absolute_url(self, path_or_url: str) -> str:
        text = str(path_or_url or "").strip()
        url = urljoin(self.base_url + "/", text)
        try:
            if not self._test_loopback:
                assert_supported_download_url(url, label="Support chat URL")
            base = urlparse(self.base_url)
            parsed = urlparse(url)
            if self._test_loopback and (parsed.username is not None or parsed.password is not None):
                raise ValueError("Test transport forbids URL credentials")
            if (parsed.scheme, parsed.hostname, parsed.port or 443) != (
                base.scheme, base.hostname, base.port or 443,
            ):
                raise ValueError("Support chat URL must use the configured API origin")
        except (ValueError, ServerClientError) as exc:
            raise SupportChatApiError(
                translate("AccountMessages", "Адрес чата или вложения не относится к серверу API."),
                code="invalid_api_url", debug_detail=str(exc),
            ) from exc
        return url


def _auth_mode(auth_context: dict[str, Any]) -> str:
    mode = str((auth_context or {}).get("mode") or "").strip().lower()
    if mode not in {"profile", "guest"}:
        raise SupportChatApiError(
            translate("AccountMessages", "Неизвестный режим авторизации чата."),
            code="auth_mode_invalid",
        )
    return mode


def _optional_int(value: object) -> int | None:
    try:
        if value is None:
            return None
        return int(value)
    except Exception:
        return None


def _matches_image_signature(suffix: str, header: bytes) -> bool:
    suffix = suffix.lower()
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if suffix == ".bmp":
        return header.startswith(b"BM")
    return False


def _timeout_for_operation(operation: str, has_file: bool) -> tuple[float, float]:
    if operation == "send" and has_file:
        return (5.0, 30.0)
    if operation == "send":
        return (5.0, 15.0)
    if operation == "download":
        return (5.0, 15.0)
    return (5.0, 12.0)


def _sleep_before_retry(attempt: int) -> None:
    delay = min(4.0, 0.5 * (2 ** max(0, attempt - 1)))
    delay += random.uniform(0.0, 0.25)
    time.sleep(delay)


def _is_local_https_protocol_mismatch(base_url: str, exc: BaseException) -> bool:
    parsed = urlparse(str(base_url or ""))
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        return False
    detail = f"{type(exc).__name__}: {exc}".lower()
    return "wrong_version_number" in detail or "wrong version number" in detail
