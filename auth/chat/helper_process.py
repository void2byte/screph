import base64
import json
import logging
import sys
import traceback
from typing import Any

from .api import (
    SupportChatApiError,
    SupportChatHttpClient,
    get_default_api_base_url,
    redact_sensitive,
)
from .ipc_protocol import (
    REQUEST_OPERATIONS,
    SupportChatProtocolError,
    SupportChatRequest,
    SupportChatResponse,
    protocol_description,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
        force=True,
    )
    logger.info("Support chat helper started")
    runner = SupportChatHelperRunner()
    return runner.run()


class SupportChatHelperRunner:
    def run(self) -> int:
        try:
            for raw_line in sys.stdin:
                line = raw_line.strip()
                if not line:
                    continue
                should_continue = self._handle_line(line)
                if not should_continue:
                    break
            return 0
        except KeyboardInterrupt:
            logger.info("Support chat helper interrupted")
            return 130
        except Exception as exc:
            logger.exception(
                "Support chat helper fatal error: %s",
                redact_sensitive(f"{type(exc).__name__}: {exc}"),
            )
            return 1
        finally:
            logger.info("Support chat helper stopped")

    def _handle_line(self, line: str) -> bool:
        request_id = ""
        try:
            request = SupportChatRequest.from_wire(json.loads(line))
            request_id = request.request_id
            if request.operation == "chat.shutdown":
                self._write_response(request_id, {"shutdown": True})
                return False
            result = self._dispatch(request)
            self._write_response(request_id, result)
            return True
        except SupportChatProtocolError as exc:
            request_id = request_id or exc.request_id
            self._write_error(
                request_id,
                SupportChatApiError(str(exc), code=exc.code),
            )
            return True
        except SupportChatApiError as exc:
            self._write_error(request_id, exc)
            return True
        except Exception as exc:
            logger.error(
                "Support chat helper command crashed: id=%s detail=%s\n%s",
                request_id or "<missing>",
                redact_sensitive(f"{type(exc).__name__}: {exc}"),
                redact_sensitive(traceback.format_exc()),
            )
            self._write_error(
                request_id,
                SupportChatApiError(
                    translate("AccountMessages", "Helper-процесс чата завершил команду с ошибкой."),
                    code="helper_command_crashed",
                    debug_detail=f"{type(exc).__name__}: {exc}",
                ),
            )
            return True

    def _dispatch(self, request: SupportChatRequest) -> dict[str, Any]:
        op = request.operation
        command = dict(request.payload)
        if op == "protocol.describe":
            return protocol_description()
        if op not in REQUEST_OPERATIONS | {"chat.fetch", "chat.send", "chat.submit-context",
                                           "chat.submit-context-media", "attachment.download"}:
            raise SupportChatApiError(
                translate("AccountMessages", "Неизвестная команда helper-процесса чата."),
                code="ipc_unknown_operation",
            )
        auth_context = command.get("auth") if isinstance(command.get("auth"), dict) else {}
        test_loopback = command.get("test_loopback") is True
        if test_loopback:
            from .endpoint_policy import validate_test_endpoint
            try:
                validate_test_endpoint(command.get("base_url"), auth_context)
                if op not in {"chat.fetch", "chat.submit-context"}:
                    raise ValueError("Unsupported test transport operation")
            except ValueError as error:
                raise SupportChatApiError("Invalid isolated test transport", code="invalid_test_transport") from error
        else:
            from .server_route import ORIGINS
            if command.get("base_url") not in ORIGINS.values():
                raise SupportChatApiError("Invalid support chat server", code="invalid_api_url")
        with SupportChatHttpClient(
            base_url=str(command.get("base_url") or get_default_api_base_url()),
            **({"test_loopback": True} if test_loopback else {}),
        ) as client:
            if op == "chat.fetch":
                return {"thread": client.fetch_thread(auth_context)}
            if op in REQUEST_OPERATIONS:
                from .request_transport import run_request_operation
                return run_request_operation(client, auth_context, op, command)
            if op == "chat.submit-context":
                return client.submit_context(auth_context, command.get("submission"))
            if op == "chat.submit-context-media":
                from .context_media_delivery import submit_media_context
                return submit_media_context(client, auth_context, command.get("submission"))
            if op == "chat.send":
                return {
                    "thread": client.send_message(
                        auth_context,
                        str(command.get("body") or ""),
                        file_path=str(command.get("attachment_path") or ""),
                        idempotency_key=str(command.get("idempotency_key") or ""),
                        repeatable=command.get("repeatable") is True,
                    )
                }
            if op == "attachment.download":
                payload = client.download_attachment(
                    auth_context,
                    str(command.get("url") or ""),
                )
                return {
                    "content_base64": base64.b64encode(payload).decode("ascii"),
                    "size": len(payload),
                }

    def _write_response(
        self,
        request_id: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        payload = SupportChatResponse(
            request_id=request_id,
            status="ok",
            result=result or {},
        ).to_wire()
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        sys.stdout.flush()

    def _write_error(self, request_id: str, error: SupportChatApiError) -> None:
        payload = SupportChatResponse(
            request_id=request_id,
            status="error",
            error=error.to_ipc_error(),
        ).to_wire()
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        sys.stdout.flush()


if __name__ == "__main__":
    raise SystemExit(main())
