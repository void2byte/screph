from __future__ import annotations

import functools
import http.server
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote


HOST = "127.0.0.1"


@dataclass
class AssetServerHandle:
    root: Path
    host: str
    port: int
    _httpd: http.server.ThreadingHTTPServer
    _thread: threading.Thread
    _stopped: bool = False

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def url_for(self, relative_path: str | Path = "") -> str:
        clean = str(relative_path or "").replace("\\", "/").lstrip("/")
        if not clean:
            return self.base_url
        return self.base_url + quote(clean)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def start_static_asset_server(
    root: str | Path,
    *,
    host: str = HOST,
    port: int = 0,
) -> AssetServerHandle:
    root_path = Path(root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise FileNotFoundError(f"Asset server root does not exist: {root_path}")

    handler = functools.partial(
        _QuietSimpleHTTPRequestHandler,
        directory=str(root_path),
    )
    httpd = http.server.ThreadingHTTPServer((host, int(port)), handler)
    actual_port = int(httpd.server_address[1])
    thread = threading.Thread(
        target=httpd.serve_forever,
        name=f"screph-codegen-assets:{actual_port}",
        daemon=True,
    )
    thread.start()
    return AssetServerHandle(
        root=root_path,
        host=host,
        port=actual_port,
        _httpd=httpd,
        _thread=thread,
    )


class _QuietSimpleHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return
