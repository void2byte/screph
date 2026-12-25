from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from .external_lsp import (
    LspMessageFramer,
    build_python_lsp_provider,
    encode_lsp_message,
    python_lsp_configuration,
    python_lsp_initialize_params,
)


class _StderrTail:
    """Drain the pipe continuously while retaining bounded failure evidence."""

    def __init__(self) -> None:
        self._data = bytearray()
        self._lock = threading.Lock()

    def read(self, stream) -> None:
        while chunk := os.read(stream.fileno(), 8192):
            with self._lock:
                self._data.extend(chunk)
                del self._data[:-4000]

    def text(self) -> str:
        with self._lock:
            return bytes(self._data).decode("utf-8", errors="replace")


def run_python_lsp_stdio_smoke(
    *,
    timeout_seconds: float = 20.0,
) -> dict[str, Any]:
    """Prove the actual Screph entrypoint, pylsp plugins and stdio transport."""

    provider = build_python_lsp_provider()
    if provider is None:
        raise RuntimeError("The packaged Python LSP provider is unavailable.")
    timeout = max(5.0, float(timeout_seconds))
    with tempfile.TemporaryDirectory(prefix="screph-python-lsp-smoke-") as temp_dir:
        workspace = Path(temp_dir).resolve()
        document_uri = (workspace / "completion_demo.py").as_uri()
        process = subprocess.Popen(
            list(provider.command),
            cwd=str(workspace),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_lsp_environment(),
        )
        if process.stdin is None or process.stdout is None or process.stderr is None:
            process.kill()
            raise RuntimeError("Failed to open Python LSP stdio pipes.")

        messages: queue.Queue[dict[str, Any]] = queue.Queue()
        reader_error: list[str] = []
        received: list[dict[str, Any]] = []
        reader = threading.Thread(
            target=_read_lsp_messages,
            args=(process.stdout, messages, reader_error),
            name="screph-lsp-smoke-reader",
            daemon=True,
        )
        stderr_tail = _StderrTail()
        stderr_reader = threading.Thread(
            target=stderr_tail.read,
            args=(process.stderr,),
            name="screph-lsp-smoke-stderr",
            daemon=True,
        )
        stderr_reader.start()
        reader.start()
        started_at = time.monotonic()
        try:
            _write_message(
                process,
                {
                    "jsonrpc": "2.0",
                    "id": "initialize-smoke",
                    "method": "initialize",
                    "params": python_lsp_initialize_params(workspace),
                },
            )
            initialize = _wait_for_message(
                messages,
                received,
                lambda item: item.get("id") == "initialize-smoke",
                deadline=started_at + timeout,
                reader_error=reader_error,
                process=process,
                stderr_tail=stderr_tail.text,
            )
            if initialize.get("error") or not isinstance(
                initialize.get("result"), Mapping
            ):
                raise RuntimeError(
                    f"Python LSP initialize failed: {initialize.get('error')!r}"
                )
            _write_message(
                process,
                {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            )
            _write_message(
                process,
                {
                    "jsonrpc": "2.0",
                    "method": "workspace/didChangeConfiguration",
                    "params": {"settings": python_lsp_configuration()},
                },
            )
            source = "import sys\nimport os\nos.pa"
            _write_message(
                process,
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {
                        "textDocument": {
                            "uri": document_uri,
                            "languageId": "python",
                            "version": 1,
                            "text": source,
                        }
                    },
                },
            )
            _write_message(
                process,
                {
                    "jsonrpc": "2.0",
                    "id": "completion-smoke",
                    "method": "textDocument/completion",
                    "params": {
                        "textDocument": {"uri": document_uri},
                        "position": {"line": 2, "character": 5},
                    },
                },
            )
            completion = _wait_for_message(
                messages,
                received,
                lambda item: item.get("id") == "completion-smoke",
                deadline=started_at + timeout,
                reader_error=reader_error,
                process=process,
                stderr_tail=stderr_tail.text,
            )
            completion_items = _completion_items(completion.get("result"))
            completion_ready = any(
                str(item.get("label") or "") == "path"
                for item in completion_items
            )
            if not completion_ready:
                raise RuntimeError(
                    "Python LSP completion smoke did not return os.path. "
                    f"Response: {repr(completion)[-4000:]}; "
                    f"stderr: {stderr_tail.text()}"
                )
            diagnostics_message = _wait_for_message(
                messages,
                received,
                lambda item: (
                    item.get("method") == "textDocument/publishDiagnostics"
                    and str((item.get("params") or {}).get("uri") or "")
                    == document_uri
                    and bool((item.get("params") or {}).get("diagnostics"))
                ),
                deadline=started_at + timeout,
                reader_error=reader_error,
                process=process,
                stderr_tail=stderr_tail.text,
            )
            diagnostics = list(
                (diagnostics_message.get("params") or {}).get("diagnostics") or ()
            )
            _write_message(
                process,
                {
                    "jsonrpc": "2.0",
                    "id": "shutdown-smoke",
                    "method": "shutdown",
                    "params": None,
                },
            )
            shutdown = _wait_for_message(
                messages,
                received,
                lambda item: item.get("id") == "shutdown-smoke",
                deadline=started_at + timeout,
                reader_error=reader_error,
                process=process,
                stderr_tail=stderr_tail.text,
            )
            if shutdown.get("error"):
                raise RuntimeError(
                    f"Python LSP shutdown failed: {shutdown.get('error')!r}"
                )
            _write_message(
                process,
                {"jsonrpc": "2.0", "method": "exit", "params": None},
            )
            process.stdin.close()
            process.wait(timeout=max(1.0, started_at + timeout - time.monotonic()))
            stderr_reader.join(timeout=1)
            if process.returncode != 0:
                raise RuntimeError(
                    f"Python LSP exited with code {process.returncode}: "
                    f"{stderr_tail.text()}"
                )
            return {
                "smoke": "packaged-codegen-python-lsp",
                "provider": provider.display_name,
                "languages": list(provider.languages),
                "features": list(provider.features),
                "runtime_ready": True,
                "initialize_ready": True,
                "completion_ready": True,
                "diagnostics_ready": bool(diagnostics),
                "diagnostic_sources": sorted(
                    {
                        str(item.get("source") or "")
                        for item in diagnostics
                        if isinstance(item, Mapping) and item.get("source")
                    }
                ),
            }
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if not process.stdin.closed:
                process.stdin.close()
            reader.join(timeout=1)
            stderr_reader.join(timeout=1)
            process.stdout.close()
            process.stderr.close()


def _lsp_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _write_message(process: subprocess.Popen, payload: Mapping[str, Any]) -> None:
    if process.stdin is None:
        raise RuntimeError("Python LSP stdin is closed.")
    process.stdin.write(encode_lsp_message(payload))
    process.stdin.flush()


def _read_lsp_messages(stream, messages, reader_error) -> None:
    framer = LspMessageFramer()
    try:
        while True:
            chunk = os.read(stream.fileno(), 8192)
            if not chunk:
                return
            for message in framer.feed(chunk):
                messages.put(message)
    except Exception as exc:
        reader_error.append(str(exc))


def _wait_for_message(
    messages: queue.Queue,
    received: list[dict[str, Any]],
    predicate: Callable[[dict[str, Any]], bool],
    *,
    deadline: float,
    reader_error: list[str],
    process: subprocess.Popen,
    stderr_tail: Callable[[], str],
) -> dict[str, Any]:
    for message in received:
        if predicate(message):
            return message
    while True:
        if reader_error:
            raise RuntimeError(f"Python LSP reader failed: {reader_error[-1]}")
        if process.poll() is not None:
            raise RuntimeError(
                f"Python LSP exited before the expected response: "
                f"{process.returncode}; {stderr_tail()}"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                "Timed out waiting for Python LSP response. "
                f"stderr: {stderr_tail()}"
            )
        try:
            message = messages.get(timeout=min(remaining, 0.25))
        except queue.Empty:
            continue
        received.append(message)
        if predicate(message):
            return message


def _completion_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    if isinstance(value, Mapping) and isinstance(value.get("items"), list):
        return [
            dict(item)
            for item in value.get("items") or ()
            if isinstance(item, Mapping)
        ]
    return []


__all__ = ["run_python_lsp_stdio_smoke"]
