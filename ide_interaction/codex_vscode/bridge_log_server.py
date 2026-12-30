from __future__ import annotations

import atexit
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


logger = logging.getLogger(__name__)

_RUNNING: tuple[ThreadingHTTPServer, threading.Thread] | None = None
_LOCK = threading.Lock()


class _BridgeLogHandler(BaseHTTPRequestHandler):
    server_version = "ScrephCodexBridgeLog/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/codex-bridge-log":
            self._send_json(404, {"ok": False, "error": "unknown path"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(max(0, min(length, 262_144)))
            data = json.loads(raw.decode("utf-8") if raw else "{}")
        except Exception as exc:
            logger.exception("Invalid Codex bridge log: %s", exc)
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        level = str(data.get("level") or "info").strip().lower()
        request_id = str(data.get("request_id") or "").strip() or "unknown"
        message = str(data.get("message") or "").strip()
        details = str(data.get("details") or "").strip()
        workspace = str(data.get("workspace") or "").strip()
        request_path = str(data.get("request_path") or "").strip()

        line = f"Codex bridge[{request_id}]: {message or '<empty>'}"
        if details:
            line += f"; {details}"
        if workspace:
            line += f"; workspace={workspace}"
        if request_path:
            line += f"; request={request_path}"

        if level in {"error", "critical"}:
            logger.error(line)
        elif level in {"warning", "warn"}:
            logger.warning(line)
        elif level == "debug":
            logger.debug(line)
        else:
            logger.info(line)
        self._send_json(200, {"ok": True})


def start_codex_bridge_log_server() -> str | None:
    """Share one process listener so delayed VS Code callbacks survive handoff."""
    global _RUNNING
    with _LOCK:
        if _RUNNING is None:
            try:
                server = ThreadingHTTPServer(("127.0.0.1", 0), _BridgeLogHandler)
                try:
                    thread = threading.Thread(
                        target=server.serve_forever,
                        kwargs={"poll_interval": 0.05},
                        name="ScrephCodexBridgeLogServer",
                        daemon=True,
                    )
                    thread.start()
                except BaseException:
                    server.server_close()
                    raise
            except (OSError, RuntimeError):
                logger.exception("Failed to start the Screph log sink for the Codex bridge")
                return None
            _RUNNING = server, thread
        host, port = _RUNNING[0].server_address
        return f"http://{host}:{port}/codex-bridge-log"


def stop_codex_bridge_log_server() -> None:
    """Stop accepting callbacks and release the process listener and its thread."""
    global _RUNNING
    with _LOCK:
        if _RUNNING is None:
            return
        server, thread = _RUNNING
        server.shutdown()
        server.server_close()
        thread.join()
        _RUNNING = None


atexit.register(stop_codex_bridge_log_server)
