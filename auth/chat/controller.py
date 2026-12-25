import base64
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4
from urllib.parse import urlsplit

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .api import (
    SupportChatApiError,
    redact_sensitive,
)
from .ipc_protocol import (
    OPTIONAL_CAPABILITIES,
    PROTOCOL_CAPABILITIES,
    PROTOCOL_VERSION,
    REQUEST_OPERATIONS,
    SupportChatProtocolError,
    SupportChatRequest,
    SupportChatResponse,
)
from .endpoint_policy import validate_test_endpoint
from .guest_identity import GuestIdentityStore
from .server_route import ORIGINS, REMOTE_ORIGIN

logger = logging.getLogger(__name__)

FETCH_DEADLINE_MS = 30_000
SEND_TEXT_DEADLINE_MS = 45_000
SEND_ATTACHMENT_DEADLINE_MS = 90_000
BASE_POLL_INTERVAL_MS = 20_000
MAX_POLL_BACKOFF_MS = 5 * 60_000
DOWNLOAD_DEADLINE_MS = 60_000
PROTOCOL_HANDSHAKE_DEADLINE_MS = 5_000
HELPER_STOP_MS = 3_000
HELPER_STOP_POLL_MS = 300
# Reads and separate acts on a request: a message may wait for them, and its field stays open.
BACKGROUND_OPERATIONS = REQUEST_OPERATIONS | {"protocol.describe", "chat.fetch", "attachment.download"}
SECRET_ENV_MARKERS = (
    "TOKEN",
    "API_KEY",
    "SECRET",
    "PASSWORD",
    "PRIVATE_KEY",
)


def _not_sent(op: str, error: SupportChatApiError) -> SupportChatApiError:
    """The same failure of a command that the helper never received: it did not leave this computer."""
    if not op.startswith("chat.submit-context"):
        return error
    from .context_delivery import NOT_SENT

    return SupportChatApiError(str(error), code=NOT_SENT, retryable=error.retryable, debug_detail=error.debug_detail)


class SupportChatController(QObject):
    thread_loaded = Signal(dict)
    message_sent = Signal(dict)
    context_submitted = Signal(dict)
    attachment_loaded = Signal(str, bytes)
    request_answered = Signal(str, dict)
    error_occurred = Signal(str, dict)
    busy_changed = Signal(bool)
    helper_state_changed = Signal(str)

    def __init__(self, *, auth_manager, settings_manager, parent: QObject | None = None,
                 api_base_url: str | None = None, test_guest_token: str | None = None):
        super().__init__(parent)
        if api_base_url is not None:
            if not isinstance(api_base_url, str):
                raise ValueError("Support endpoint override must be a URL")
            parsed = urlsplit(api_base_url)
            loopback = parsed.scheme == "http" and test_guest_token is not None and auth_manager is None
            if loopback:
                validate_test_endpoint(api_base_url, {"mode": "guest", "guest_token": test_guest_token})
            configured = parsed.scheme == "https" and api_base_url.rstrip("/") in ORIGINS.values()
            if (not (loopback or configured) or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
                raise ValueError("Support endpoint override must be loopback or the configured HTTPS origin")
        if test_guest_token is not None and (api_base_url is None or not loopback):
            raise ValueError("Synthetic guest identity requires explicit test loopback transport")
        self._test_guest_token = test_guest_token
        self._api_base_url = api_base_url.rstrip("/") if api_base_url is not None else REMOTE_ORIGIN
        self.auth_manager = auth_manager
        self.settings_manager = settings_manager
        self._guest_identities = GuestIdentityStore()
        self._process: QProcess | None = None
        self._process_retiring = False
        self._stdout_buffer = bytearray()
        self._pending: dict[str, dict[str, Any]] = {}
        self._queued_commands: list[dict[str, Any]] = []
        self._ignored_response_ids: set[str] = set()
        self._poll_timer = QTimer(self)
        self._poll_timer.setSingleShot(True)
        self._poll_timer.timeout.connect(self._poll_tick)
        self._polling_enabled = False
        self._poll_error_count = 0
        self._polling_suspended = False
        self._busy = False
        self._helper_ready = False
        self._helper_capabilities: set[str] = set()

    @property
    def base_url(self) -> str:
        return self._api_base_url

    @property
    def idle(self) -> bool:
        return not self._pending and not self._busy and not self._process_retiring

    @property
    def background_busy(self) -> bool:
        """What is running may delay a message but cannot reject it."""
        return bool(self._pending) and all(
            item["op"] in BACKGROUND_OPERATIONS for item in self._pending.values())

    @property
    def retiring(self) -> bool:
        return self._process_retiring

    def set_base_url(self, base_url: str) -> None:
        if base_url not in ORIGINS.values() or self._pending or self._busy or self._process_retiring:
            raise ValueError("Support chat route can change only when idle")
        self._api_base_url = base_url
        self._poll_error_count = 0
        self._polling_suspended = False

    def start_polling(self) -> None:
        self._polling_enabled = True
        if self._polling_suspended:
            return
        if self._process_retiring:
            self._poll_timer.start(HELPER_STOP_POLL_MS)
        elif not self._pending:
            self.refresh(manual=False)

    def stop_polling(self) -> None:
        self._polling_enabled = False
        self._poll_timer.stop()

    def refresh(self, *, manual: bool = True) -> None:
        if self._pending:
            if manual:
                self._emit_controller_error(
                    "chat.fetch",
                    QCoreApplication.translate(
                        "AccountMessages",
                        "Дождитесь завершения текущей операции чата.",
                    ),
                    code="operation_in_progress",
                )
            return
        self._send_command(
            "chat.fetch",
            {},
            deadline_ms=FETCH_DEADLINE_MS,
            on_success=self._handle_thread_loaded,
        )

    def download_attachment(self, url: str) -> None:
        def received(result: dict[str, Any]) -> None:
            try:
                data = base64.b64decode(str(result.get("content_base64") or ""), validate=True)
            except ValueError:
                self._emit_controller_error("attachment.download", self.tr(
                    "Не удалось загрузить изображение."), code="attachment_preview_invalid")
                return
            self.attachment_loaded.emit(url, data)

        self._send_command("attachment.download", {"url": url},
                           deadline_ms=DOWNLOAD_DEADLINE_MS, on_success=received)

    def send_message(self, body: str, *, file_path: str = "", idempotency_key: str = "",
                     repeatable: bool = False) -> None:
        """Send plain text or an image.

        ``repeatable`` means that the server recognizes the key of a repeated
        message, so the helper may repeat the request after a lost reply.
        """
        if self._pending:
            self._emit_controller_error(
                "chat.send",
                QCoreApplication.translate(
                    "AccountMessages",
                    "Дождитесь завершения текущей операции чата.",
                ),
                code="operation_in_progress",
            )
            return
        text = str(body or "").strip()
        attachment_path = str(file_path or "").strip()
        if not text and not attachment_path:
            self._emit_controller_error(
                "chat.send",
                QCoreApplication.translate(
                    "AccountMessages",
                    "Нужно отправить текст сообщения или прикрепить изображение.",
                ),
                code="empty_message",
            )
            return
        deadline_ms = SEND_ATTACHMENT_DEADLINE_MS if attachment_path else SEND_TEXT_DEADLINE_MS
        self._send_command(
            "chat.send",
            {
                "body": text,
                "attachment_path": attachment_path,
                "idempotency_key": idempotency_key or uuid4().hex,
                "repeatable": bool(repeatable and idempotency_key),
            },
            deadline_ms=deadline_ms,
            on_success=self._handle_message_sent,
        )

    def submit_context(self, submission) -> None:
        from feedback.submission import validate_receipt
        op = "chat.submit-context-media" if submission.wire["schema"] == "feedback-submission.v2" else "chat.submit-context"
        if self._pending:
            self._emit_controller_error(op, self.tr("Дождитесь завершения текущей операции чата."),
                                        code="operation_in_progress")
            return
        if submission.base_url != self.base_url:
            self._emit_controller_error(op, self.tr("Сервер отправки изменился."),
                                        code="context_scope_changed")
            return

        def accepted(result):
            try:
                validate_receipt(result, submission.wire)
            except ValueError:
                self._emit_controller_error(op, self.tr(
                    "Результат отправки неизвестен: подтверждение не совпало."),
                    code="context_receipt_mismatch")
                return
            self.context_submitted.emit(result)
            self._schedule_next_poll()

        self._send_command(op, {"submission": submission.wire},
                           deadline_ms=SEND_ATTACHMENT_DEADLINE_MS if op.endswith("-media") else SEND_TEXT_DEADLINE_MS,
                           on_success=accepted)

    def run_request_operation(self, operation: str, payload: dict[str, Any]) -> None:
        """Start one operation on requests. ``request_answered`` or ``error_occurred`` ends it."""
        if self._pending:
            self._emit_controller_error(operation, self.tr("Дождитесь завершения текущей операции чата."),
                                        code="operation_in_progress")
            return
        self._send_command(
            operation, payload,
            deadline_ms=DOWNLOAD_DEADLINE_MS if operation == "chat.fetch-change" else SEND_TEXT_DEADLINE_MS,
            on_success=lambda result: self.request_answered.emit(operation, result))

    def has_identity(self) -> bool:
        """Whether the server already knows this person. Never issues a guest key."""
        if self._test_guest_token is not None:
            return True
        token_getter = getattr(self.auth_manager, "get_access_token_for_origin", None)
        try:
            if callable(token_getter) and token_getter(self.base_url):
                return True
        except Exception:
            return False
        return self._guest_identities.existing_analytics_identity(self.base_url) is not None

    def stop_idle_helper(self) -> None:
        """End the helper after a single check at start; the next request starts another one."""
        process = self._process
        if (process is None or not self.idle or not self._helper_ready
                or process.state() != QProcess.ProcessState.Running):
            return
        self._process_retiring = True
        shutdown_id = uuid4().hex
        self._ignored_response_ids.add(shutdown_id)
        self._write_raw_command(SupportChatRequest(shutdown_id, "chat.shutdown", {}).to_wire())
        process.closeWriteChannel()
        QTimer.singleShot(HELPER_STOP_MS, process, process.kill)

    def cleanup(self) -> None:
        self.stop_polling()
        for request_id, pending in list(self._pending.items()):
            timer = pending.get("timer")
            if isinstance(timer, QTimer):
                timer.stop()
            self._pending.pop(request_id, None)
        self._set_busy(False)

        process = self._process
        if process is None:
            return
        if process.state() != QProcess.ProcessState.NotRunning:
            try:
                shutdown_id = uuid4().hex
                self._ignored_response_ids.add(shutdown_id)
                self._write_raw_command(
                    SupportChatRequest(shutdown_id, "chat.shutdown", {}).to_wire()
                )
            except Exception:
                logger.warning("Support chat helper shutdown command failed")
            process.closeWriteChannel()
            if not process.waitForFinished(1500):
                logger.warning("Support chat helper did not stop gracefully; killing it")
                process.kill()
                process.waitForFinished(2000)

    def reset_auth_state(self) -> None:
        self._polling_suspended = False
        self._poll_error_count = 0
        if self._polling_enabled:
            self.refresh(manual=False)

    def _send_command(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        deadline_ms: int,
        on_success: Callable[[dict[str, Any]], None],
    ) -> None:
        if self._process_retiring:
            self._emit_controller_error(op, self.tr("Helper-процесс чата завершается. Повторите действие после его остановки."),
                                        code="helper_retiring")
            return
        request_id = uuid4().hex
        try:
            auth_context = self._build_auth_context()
        except SupportChatApiError as exc:
            self._handle_operation_error(op, exc)
            return

        command_payload = {
            "auth": auth_context,
            "base_url": self.base_url,
            **payload,
        }
        if self._test_guest_token is not None:
            validate_test_endpoint(self.base_url, auth_context)
            command_payload["test_loopback"] = True
        command = SupportChatRequest(request_id, op, command_payload).to_wire()

        deadline_timer = QTimer(self)
        deadline_timer.setSingleShot(True)
        deadline_timer.timeout.connect(lambda rid=request_id: self._handle_deadline(rid))
        self._pending[request_id] = {
            "op": op,
            "timer": deadline_timer,
            "on_success": on_success,
        }
        deadline_timer.start(deadline_ms)
        self._set_busy(True)
        logger.info("Support chat request queued: op=%s request_id=%s", op, request_id)
        self._queued_commands.append(command)
        self._ensure_process()
        self._flush_outgoing_queue()

    def _build_auth_context(self) -> dict[str, str]:
        if self._test_guest_token is not None:
            return {"mode": "guest", "guest_token": self._test_guest_token}
        try:
            token_getter = getattr(self.auth_manager, "get_access_token_for_origin", None)
            token = str(token_getter(self.base_url) or "").strip() if callable(token_getter) else ""
        except Exception as exc:
            raise SupportChatApiError(
                QCoreApplication.translate(
                    "AccountMessages",
                    "Не удалось проверить токен авторизации для чата.",
                ),
                code="auth_token_read_failed",
                debug_detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        if token:
            return {"mode": "profile", "access_token": token}

        return {"mode": "guest", "guest_token": self._guest_identities.get_or_create(self.base_url)}

    def _ensure_process(self) -> None:
        if self._process is not None:
            if self._process.state() != QProcess.ProcessState.NotRunning:
                return
            self._process.deleteLater()
            self._process = None

        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.setProcessEnvironment(_build_helper_environment())
        process.started.connect(lambda p=process: self._handle_process_started() if self._process is p else None)
        process.readyReadStandardOutput.connect(
            lambda p=process: self._read_stdout() if self._process is p else None)
        process.readyReadStandardError.connect(
            lambda p=process: self._read_stderr() if self._process is p else None)
        process.errorOccurred.connect(
            lambda error, p=process: self._handle_process_error(error) if self._process is p else None)
        process.finished.connect(
            lambda code, status, p=process: self._handle_process_finished(code, status)
            if self._process is p else None)
        self._process = process
        self._helper_ready = False

        program, args, working_dir = _resolve_helper_command()
        process.setWorkingDirectory(str(working_dir))
        logger.info(
            "Starting support chat helper: program=%s args=%s",
            Path(program).name,
            _redacted_args(args),
        )
        self.helper_state_changed.emit("starting")
        process.start(program, args)

    def _handle_process_started(self) -> None:
        logger.info("Support chat helper started")
        self.helper_state_changed.emit("negotiating")
        self._start_protocol_handshake()

    def _start_protocol_handshake(self) -> None:
        request_id = uuid4().hex
        deadline_timer = QTimer(self)
        deadline_timer.setSingleShot(True)
        deadline_timer.timeout.connect(lambda rid=request_id: self._handle_deadline(rid))
        self._pending[request_id] = {
            "op": "protocol.describe",
            "timer": deadline_timer,
            "on_success": self._handle_protocol_description,
        }
        deadline_timer.start(PROTOCOL_HANDSHAKE_DEADLINE_MS)
        self._write_raw_command(
            SupportChatRequest(request_id, "protocol.describe", {}).to_wire()
        )

    def _handle_protocol_description(self, result: dict[str, Any]) -> None:
        protocol = str(result.get("protocol") or "").strip()
        capabilities = {
            str(item).strip()
            for item in list(result.get("capabilities") or [])
            if str(item).strip()
        }
        required = PROTOCOL_CAPABILITIES - OPTIONAL_CAPABILITIES
        if protocol != PROTOCOL_VERSION or not required.issubset(capabilities):
            missing = sorted(required - capabilities)
            error = SupportChatApiError(
                QCoreApplication.translate(
                    "AccountMessages",
                    "Helper-процесс чата использует несовместимый IPC protocol.",
                ),
                code="ipc_capability_mismatch",
                debug_detail=f"protocol={protocol!r} missing={missing}",
            )
            process = self._process
            if process is not None:
                self._process_retiring = True
                process.kill()
            self._fail_pending_due_to_helper(error)
            return
        self._helper_ready = True
        self._helper_capabilities = capabilities
        self.helper_state_changed.emit("running")
        self._flush_outgoing_queue()

    def _flush_outgoing_queue(self) -> None:
        process = self._process
        if (
            process is None
            or process.state() != QProcess.ProcessState.Running
            or not self._helper_ready
        ):
            return
        while self._queued_commands:
            command = self._queued_commands.pop(0)
            operation = command["operation"]
            if operation in OPTIONAL_CAPABILITIES and operation not in self._helper_capabilities:
                pending = self._pending.pop(command["id"], None)
                if pending:
                    pending["timer"].stop()
                if operation in REQUEST_OPERATIONS:
                    self._emit_controller_error(operation, self.tr(
                        "Перезапустите программу, чтобы работать с запросами."),
                        code="request_helper_unavailable")
                else:
                    self._emit_controller_error(operation, self.tr(
                        "Этот helper-процесс не поддерживает отправку контекста."),
                        code="context_helper_unavailable")
                self._set_busy(bool(self._pending))
                continue
            self._write_raw_command(command)

    def _write_raw_command(self, command: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.state() != QProcess.ProcessState.Running:
            raise RuntimeError("Support chat helper is not running.")
        payload = json.dumps(command, ensure_ascii=False, separators=(",", ":"))
        data = payload.encode("utf-8") + b"\n"
        written = process.write(data)
        if written < 0:
            raise RuntimeError("Could not write to support chat helper.")

    def _read_stdout(self) -> None:
        process = self._process
        if process is None:
            return
        # An image is one line of several megabytes: search only the new part of it.
        searched = len(self._stdout_buffer)
        self._stdout_buffer += bytes(process.readAllStandardOutput())
        while (end := self._stdout_buffer.find(b"\n", searched)) >= 0:
            text = self._stdout_buffer[:end].decode("utf-8", errors="replace").strip()
            del self._stdout_buffer[:end + 1]
            searched = 0
            if text:
                self._handle_response_line(text)

    def _read_stderr(self) -> None:
        process = self._process
        if process is None:
            return
        text = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
        for line in text.splitlines():
            if line.strip():
                logger.info("Support chat helper stderr: %s", redact_sensitive(line))

    def _handle_response_line(self, line: str) -> None:
        try:
            response = SupportChatResponse.from_wire(json.loads(line))
        except (json.JSONDecodeError, SupportChatProtocolError) as exc:
            logger.error(
                "Support chat helper returned invalid protocol response: %s",
                type(exc).__name__,
            )
            process = self._process
            if process is not None:
                self._process_retiring = True
                process.kill()
            self._fail_pending_due_to_helper(
                SupportChatApiError(
                    QCoreApplication.translate(
                        "AccountMessages",
                        "Helper-процесс чата вернул несовместимый IPC response.",
                    ),
                    code="ipc_invalid_response",
                    debug_detail=f"{type(exc).__name__}: {exc}",
                )
            )
            return
        request_id = response.request_id
        pending = self._pending.pop(request_id, None)
        if pending is None:
            if request_id in self._ignored_response_ids:
                self._ignored_response_ids.discard(request_id)
                return
            logger.warning("Support chat helper returned unknown request id: %s", request_id)
            return
        timer = pending.get("timer")
        if isinstance(timer, QTimer):
            timer.stop()

        op = str(pending.get("op") or "chat")
        if response.status == "ok":
            result = dict(response.result or {})
            try:
                callback = pending.get("on_success")
                if callable(callback):
                    callback(result)
            finally:
                self._set_busy(bool(self._pending))
            return

        error = SupportChatApiError.from_ipc_error(dict(response.error or {}))
        if op == "protocol.describe":
            process = self._process
            if process is not None:
                self._process_retiring = True
                process.kill()
            self._fail_pending_due_to_helper(error)
            return
        self._handle_operation_error(op, error)

    def _handle_thread_loaded(self, result: dict[str, Any]) -> None:
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        self._poll_error_count = 0
        self._polling_suspended = False
        self.thread_loaded.emit(thread)
        self._schedule_next_poll()

    def _handle_message_sent(self, result: dict[str, Any]) -> None:
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        self._poll_error_count = 0
        self._polling_suspended = False
        self.message_sent.emit(thread)
        self._schedule_next_poll()

    def _handle_operation_error(self, op: str, error: SupportChatApiError) -> None:
        logger.warning(
            "Support chat operation failed: op=%s code=%s status=%s retryable=%s detail=%s",
            op,
            error.code,
            error.status_code,
            error.retryable,
            redact_sensitive(error.debug_detail or str(error)),
        )
        # A card shows the failure of its own request; the next poll tells about the whole chat.
        if error.should_suspend_polling and op not in REQUEST_OPERATIONS:
            self._polling_suspended = True
            self._poll_timer.stop()
        elif (
            op == "chat.fetch"
            and self._polling_enabled
            and error.code != "operation_in_progress"
        ):
            self._poll_error_count += 1
            self._schedule_next_poll(error_backoff=True)
        self.error_occurred.emit(op, error.to_ipc_error())
        self._set_busy(bool(self._pending))

    def _handle_deadline(self, request_id: str) -> None:
        if request_id not in self._pending:
            return
        # A busy GUI can deliver its overdue timer before readyRead even though
        # the helper already replied. Pump only this pipe, without waiting or
        # processing the application event queue, then use the normal parser.
        process = self._process
        if process is not None:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.waitForReadyRead(0)
            if self._process is process:
                self._read_stdout()
        pending = self._pending.pop(request_id, None)
        if pending is None:
            return
        # A command still waiting for the helper must not reach the next one after its deadline.
        waiting = [item for item in self._queued_commands if item["id"] != request_id]
        never_left = len(waiting) != len(self._queued_commands)
        self._queued_commands = waiting
        op = str(pending.get("op") or "chat")
        logger.error("Support chat helper deadline exceeded: op=%s id=%s", op, request_id)
        process = self._process
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            self._process_retiring = True
            process.kill()
        error = SupportChatApiError(
            QCoreApplication.translate(
                "AccountMessages",
                "Операция чата превысила лимит времени. Helper-процесс перезапущен.",
            ),
            code="operation_deadline_exceeded",
            retryable=True,
        )
        self._handle_operation_error(op, _not_sent(op, error) if never_left else error)

    def _handle_process_error(self, error: QProcess.ProcessError) -> None:
        logger.error("Support chat helper process error: %s", error)
        self._process_retiring = self._process is not None
        self.helper_state_changed.emit("error")
        self._fail_pending_due_to_helper(
            SupportChatApiError(
                QCoreApplication.translate("AccountMessages", "Helper-процесс чата не запустился."),
                code="helper_process_error",
                retryable=True,
                debug_detail=str(error),
            )
        )
        if self._process is not None and self._process.state() == QProcess.ProcessState.NotRunning:
            self._process_retiring = False
            self.busy_changed.emit(self._busy)

    def _handle_process_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        logger.info(
            "Support chat helper finished: exit_code=%s exit_status=%s",
            exit_code,
            exit_status,
        )
        self.helper_state_changed.emit("stopped")
        self._helper_ready = False
        if self._pending:
            self._fail_pending_due_to_helper(
                SupportChatApiError(
                    QCoreApplication.translate(
                        "AccountMessages",
                        "Helper-процесс чата завершился во время операции.",
                    ),
                    code="helper_process_finished",
                    retryable=True,
                    debug_detail=f"exit_code={exit_code} exit_status={exit_status}",
                )
            )
        self._stdout_buffer.clear()
        self._process_retiring = False
        self.busy_changed.emit(self._busy)

    def _fail_pending_due_to_helper(self, error: SupportChatApiError) -> None:
        pending_items = list(self._pending.items())
        self._pending.clear()
        queued = {command["id"] for command in self._queued_commands}
        self._queued_commands.clear()
        for request_id, pending in pending_items:
            timer = pending.get("timer")
            if isinstance(timer, QTimer):
                timer.stop()
            op = str(pending.get("op") or "chat")
            self._handle_operation_error(op, _not_sent(op, error) if request_id in queued else error)
        self._set_busy(False)

    def _poll_tick(self) -> None:
        if not self._polling_enabled or self._polling_suspended:
            return
        if self._pending:
            self._schedule_next_poll()
            return
        if self._process_retiring:
            self._poll_timer.start(HELPER_STOP_POLL_MS)
            return
        self.refresh(manual=False)

    def _schedule_next_poll(self, *, error_backoff: bool = False) -> None:
        if not self._polling_enabled or self._polling_suspended:
            return
        if error_backoff:
            delay = min(
                MAX_POLL_BACKOFF_MS,
                BASE_POLL_INTERVAL_MS * (2 ** max(0, self._poll_error_count - 1)),
            )
        else:
            delay = BASE_POLL_INTERVAL_MS
        jitter = int(delay * 0.1)
        delay = delay + (os.getpid() % max(1, jitter))
        self._poll_timer.start(delay)

    def _emit_controller_error(self, op: str, message: str, *, code: str) -> None:
        self._handle_operation_error(op, SupportChatApiError(message, code=code))

    def _set_busy(self, value: bool) -> None:
        value = bool(value)
        if self._busy == value:
            return
        self._busy = value
        self.busy_changed.emit(value)


def _resolve_helper_command() -> tuple[str, list[str], Path]:
    project_root = Path(__file__).resolve().parents[2]
    executable = Path(sys.executable)
    sibling_helper = executable.with_name("screph-chat-helper.exe")
    if sibling_helper.exists():
        return str(sibling_helper), [], sibling_helper.parent

    if _looks_like_python_executable(executable):
        return str(executable), [str(project_root / "main.py"), "--support-chat-helper"], project_root

    return str(executable), ["--support-chat-helper"], executable.parent


def _looks_like_python_executable(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith("python") or name in {"py.exe", "pyw.exe"}


def _redacted_args(args: list[str]) -> list[str]:
    return [redact_sensitive(arg) for arg in args]


def _build_helper_environment() -> QProcessEnvironment:
    environment = QProcessEnvironment.systemEnvironment()
    for assignment in environment.toStringList():
        name = assignment.split("=", 1)[0]
        upper_name = name.upper()
        if any(marker in upper_name for marker in SECRET_ENV_MARKERS):
            environment.remove(name)
        elif upper_name.startswith(("SCREPH_SUPPORT_CHAT_GUEST_", "SCREPH_TOKEN_ORIGINS_")):
            environment.remove(name)
    environment.insert("PYTHONIOENCODING", "utf-8")
    environment.insert("PYTHONUNBUFFERED", "1")
    return environment
