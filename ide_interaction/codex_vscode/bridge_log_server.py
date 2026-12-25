from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional


logger = logging.getLogger(__name__)

_SERVER: Optional[ThreadingHTTPServer] = None
_ENDPOINT: Optional[str] = None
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


def get_codex_bridge_log_endpoint() -> Optional[str]:
    global _ENDPOINT
    global _SERVER
    with _LOCK:
        if _ENDPOINT:
            return _ENDPOINT
        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), _BridgeLogHandler)
            server.daemon_threads = True
            thread = threading.Thread(
                target=server.serve_forever,
                name="ScrephCodexBridgeLogServer",
                daemon=True,
            )
            thread.start()
        except Exception:
            logger.exception("Failed to start the Screph log sink for the Codex bridge")
            return None
        _SERVER = server
        host, port = server.server_address
        _ENDPOINT = f"http://{host}:{port}/codex-bridge-log"
        logger.info("Screph log sink for the Codex bridge started: %s", _ENDPOINT)
        return _ENDPOINT
