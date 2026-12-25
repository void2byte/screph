from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
import weakref
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from PySide6.QtCore import QMetaObject, QObject, QProcess, QProcessEnvironment, QTimer, Signal
from shiboken6 import isValid

from ui_common.application_shutdown import application_shutdown_barrier
from utils.runtime_detection import is_packaged_runtime

from .configuration import MonacoLanguageServiceCapability
from .monaco_bridge import MonacoBridgeEvent


logger = logging.getLogger(__name__)

PYTHON_LSP_FEATURES = (
    "completion",
    "diagnostics",
    "hover",
    "definitions",
    "formatting",
    "signature_help",
)
_INITIALIZE_REQUEST_ID = "screph-lsp-initialize"
_SHUTDOWN_REQUEST_ID = "screph-lsp-shutdown"
_SHUTDOWN_TIMEOUT_MS = 2000
_TERMINATE_TIMEOUT_MS = 250
_MAX_HEADER_BYTES = 16 * 1024
_MAX_MESSAGE_BYTES = 16 * 1024 * 1024


class ExternalLspProtocolError(RuntimeError):
    """Raised when an external language server violates the LSP boundary."""


@dataclass(frozen=True)
class ExternalLspProvider:
    provider_id: str
    display_name: str
    languages: tuple[str, ...]
    features: tuple[str, ...]
    command: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.provider_id.strip():
            raise ValueError("External LSP provider_id is required.")
        if not self.languages:
            raise ValueError("External LSP languages are required.")
        if not self.features:
            raise ValueError("External LSP features are required.")
        if not self.command or not str(self.command[0]).strip():
            raise ValueError("External LSP command is required.")

    @property
    def capability(self) -> MonacoLanguageServiceCapability:
        return MonacoLanguageServiceCapability(
            capability_id=f"screph.external_lsp.{self.provider_id}",
            languages=tuple(self.languages),
            mode="external_lsp",
            provider=self.display_name,
            features=tuple(self.features),
        )


@dataclass(frozen=True)
class PythonLspRuntimeDiagnostics:
    ready: bool
    command: tuple[str, ...] = ()
    reason: str = ""


def inspect_python_lsp_runtime() -> PythonLspRuntimeDiagnostics:
    required_modules = (
        "pylsp",
        "pylsp_jsonrpc",
        "jedi",
        "flake8",
        "yapf",
        "pylsp.plugins.jedi_completion",
        "pylsp.plugins.flake8_lint",
        "pylsp.plugins.yapf_format",
    )
    missing_modules: list[str] = []
    for module_name in required_modules:
        try:
            available = importlib.util.find_spec(module_name) is not None
        except Exception as exc:
            return PythonLspRuntimeDiagnostics(
                ready=False,
                reason=f"Python LSP probe failed for {module_name}: {exc}",
            )
        if not available:
            missing_modules.append(module_name)
    if missing_modules:
        return PythonLspRuntimeDiagnostics(
            ready=False,
            reason=(
                "Python LSP runtime is incomplete; missing modules: "
                + ", ".join(missing_modules)
            ),
        )

    executable = str(getattr(sys, "executable", "") or "").strip()
    if not executable:
        return PythonLspRuntimeDiagnostics(
            ready=False,
            reason="Python executable is unavailable for the LSP process.",
        )

    if is_packaged_runtime(module_globals=globals()):
        command = (executable, "--codegen-python-lsp")
    else:
        main_path = Path(__file__).resolve().parents[3] / "main.py"
        if not main_path.is_file():
            return PythonLspRuntimeDiagnostics(
                ready=False,
                reason=f"Screph LSP entrypoint is missing: {main_path}",
            )
        command = (executable, str(main_path), "--codegen-python-lsp")
    return PythonLspRuntimeDiagnostics(ready=True, command=command)


def build_python_lsp_provider() -> ExternalLspProvider | None:
    diagnostics = inspect_python_lsp_runtime()
    if not diagnostics.ready:
        return None
    return ExternalLspProvider(
        provider_id="python",
        display_name="python-lsp-server",
        languages=("python",),
        features=PYTHON_LSP_FEATURES,
        command=diagnostics.command,
    )


def python_lsp_initialize_params(workspace_root: Path) -> dict[str, Any]:
    root = Path(workspace_root).expanduser().resolve()
    root_uri = root.as_uri()
    return {
        "processId": os.getpid(),
        "clientInfo": {"name": "Screph Code", "version": "1"},
        "rootUri": root_uri,
        "workspaceFolders": [{"uri": root_uri, "name": root.name}],
        "capabilities": {
            "workspace": {"workspaceFolders": True},
            "textDocument": {
                "completion": {
                    "contextSupport": True,
                    "completionItem": {
                        "documentationFormat": ["markdown", "plaintext"],
                        "snippetSupport": True,
                        "insertReplaceSupport": True,
                    }
                },
                "hover": {"contentFormat": ["markdown", "plaintext"]},
                "publishDiagnostics": {
                    "relatedInformation": True,
                    "versionSupport": True,
                },
                "signatureHelp": {
                    "signatureInformation": {
                        "documentationFormat": ["markdown", "plaintext"]
                    }
                },
            },
        },
    }


def python_lsp_configuration() -> dict[str, Any]:
    return {
        "pylsp": {
            "configurationSources": ["flake8"],
            # pylsp formats signatures with "python -m black", which would
            # import black.py from the opened folder. An empty name disables it.
            "signature": {"formatter": ""},
            "plugins": {
                "flake8": {"enabled": True},
                "pyflakes": {"enabled": False},
                "pycodestyle": {"enabled": False},
                "mccabe": {"enabled": False},
                "autopep8": {"enabled": False},
                "yapf": {"enabled": True},
            },
        }
    }


class LspMessageFramer:
    """Incremental Content-Length framing for LSP stdio messages."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes | bytearray) -> tuple[dict[str, Any], ...]:
        self._buffer.extend(bytes(data))
        messages: list[dict[str, Any]] = []
        while True:
            header_end = self._buffer.find(b"\r\n\r\n")
            if header_end < 0:
                if len(self._buffer) > _MAX_HEADER_BYTES:
                    raise ExternalLspProtocolError("LSP header exceeds the size limit.")
                break
            raw_header = bytes(self._buffer[:header_end])
            content_length = _parse_content_length(raw_header)
            if content_length > _MAX_MESSAGE_BYTES:
                raise ExternalLspProtocolError("LSP message exceeds the size limit.")
            body_start = header_end + 4
            body_end = body_start + content_length
            if len(self._buffer) < body_end:
                break
            raw_body = bytes(self._buffer[body_start:body_end])
            del self._buffer[:body_end]
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception as exc:
                raise ExternalLspProtocolError(
                    f"Invalid JSON from language server: {exc}"
                ) from exc
            if not isinstance(payload, dict):
                raise ExternalLspProtocolError(
                    "Language server message must be a JSON object."
                )
            messages.append(dict(payload))
        return tuple(messages)


def encode_lsp_message(payload: Mapping[str, Any]) -> bytes:
    body = json.dumps(
        dict(payload),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(body) > _MAX_MESSAGE_BYTES:
        raise ExternalLspProtocolError("Outbound LSP message exceeds the size limit.")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


def _parse_content_length(raw_header: bytes) -> int:
    value: str | None = None
    for raw_line in raw_header.split(b"\r\n"):
        try:
            line = raw_line.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ExternalLspProtocolError("LSP header must be ASCII.") from exc
        name, separator, raw_value = line.partition(":")
        if not separator:
            raise ExternalLspProtocolError("Malformed LSP header line.")
        if name.strip().lower() == "content-length":
            if value is not None:
                raise ExternalLspProtocolError("Duplicate LSP Content-Length header.")
            value = raw_value.strip()
    if value is None:
        raise ExternalLspProtocolError("Missing LSP Content-Length header.")
    try:
        length = int(value)
    except ValueError as exc:
        raise ExternalLspProtocolError("Invalid LSP Content-Length header.") from exc
    if length < 0:
        raise ExternalLspProtocolError("Negative LSP Content-Length header.")
    return length


class LanguageServerTransport(Protocol):
    provider: ExternalLspProvider
    state: str
    message_received: Any
    state_changed: Any
    error_received: Any

    def start(self, workspace_root: Path) -> None: ...
    def send_request(
        self,
        request_id: str,
        method: str,
        params: Mapping[str, Any],
    ) -> None: ...
    def send_notification(self, method: str, params: Mapping[str, Any]) -> None: ...
    def close(self, *, done: Callable[[], None] | None = None) -> None: ...


class LspJsonRpcProcess(QObject):
    """App-owned LSP transport retained until its native process has stopped."""

    message_received = Signal(object)
    state_changed = Signal(str)
    error_received = Signal(str)

    def __init__(self, provider: ExternalLspProvider) -> None:
        barrier = application_shutdown_barrier()
        super().__init__(barrier)
        self._shutdown_barrier = barrier
        self.provider = provider
        self.state = "stopped"
        self.workspace_root: Path | None = None
        self._process = QProcess(self)
        self._framer = LspMessageFramer()
        self._pending: deque[dict[str, Any]] = deque()
        self._retained = False
        self._close_requested = False
        self._close_completed = False
        self._close_callbacks: list[Callable[[], None]] = []
        self._initialize_pending = False
        self._initialized = False
        self._shutdown_sent = False
        self._exit_sent = False
        self._termination_requested = False
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setSingleShot(True)
        self._shutdown_timer.setInterval(_SHUTDOWN_TIMEOUT_MS)
        self._shutdown_timer.timeout.connect(self._terminate_if_running)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.setInterval(_TERMINATE_TIMEOUT_MS)
        self._kill_timer.timeout.connect(self._kill_if_running)
        self._process.started.connect(self._on_started)
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._process.errorOccurred.connect(self._on_process_error)
        self._process.finished.connect(self._on_finished)

    def start(self, workspace_root: Path) -> None:
        if self._close_requested:
            raise RuntimeError("Cannot restart a closing language server transport.")
        target = Path(workspace_root).expanduser().resolve()
        if not target.is_dir():
            self._fail(f"LSP workspace is not a directory: {target}")
            return
        if self._process.state() != QProcess.ProcessState.NotRunning:
            if self.workspace_root == target:
                return
            raise RuntimeError("Language server is already running for another workspace.")
        self.workspace_root = target
        self._pending.clear()
        self._framer = LspMessageFramer()
        self._initialize_pending = False
        self._initialized = False
        self._termination_requested = False
        self._shutdown_timer.stop()
        self._kill_timer.stop()
        self._process.setProgram(self.provider.command[0])
        self._process.setArguments(list(self.provider.command[1:]))
        self._process.setWorkingDirectory(os.fspath(target))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        environment.insert("PYTHONIOENCODING", "utf-8")
        self._process.setProcessEnvironment(environment)
        self._shutdown_barrier.retain(
            self,
            request_stop=self._request_shutdown,
            is_stopped=self._process_stopped,
        )
        self._retained = True
        self._set_state("starting")
        # A state observer may synchronously close this transport before start.
        if self._close_requested:
            return
        self._process.start()

    def send_request(
        self,
        request_id: str,
        method: str,
        params: Mapping[str, Any],
    ) -> None:
        self._send_or_queue(
            {
                "jsonrpc": "2.0",
                "id": str(request_id),
                "method": str(method),
                "params": dict(params),
            }
        )

    def send_notification(self, method: str, params: Mapping[str, Any]) -> None:
        self._send_or_queue(
            {
                "jsonrpc": "2.0",
                "method": str(method),
                "params": dict(params),
            }
        )

    def close(self, *, done: Callable[[], None] | None = None) -> None:
        if done is not None:
            self._close_callbacks.append(done)
        if self._close_completed:
            _run_close_callbacks(self._close_callbacks, "Language-server")
            return
        if self._close_requested:
            return
        if self._retained:
            self._shutdown_barrier.release(self)
        else:
            self._request_shutdown()

    def _request_shutdown(self) -> None:
        if self._close_requested:
            return
        self._close_requested = True
        self._pending.clear()
        if self.state != "failed":
            self._set_state("stopping")
        if self._process_stopped():
            self._complete_close()
            return
        if self.state == "failed" or self._termination_requested:
            self._terminate_if_running()
            return
        self._shutdown_timer.start()
        if self._initialized:
            self._send_shutdown_request()

    def _send_shutdown_request(self) -> None:
        if self._shutdown_sent or self._termination_requested:
            return
        self._shutdown_sent = True
        try:
            self._write(
                {"jsonrpc": "2.0", "id": _SHUTDOWN_REQUEST_ID,
                 "method": "shutdown", "params": None}
            )
        except Exception as exc:
            self._fail(str(exc))

    def _on_started(self) -> None:
        if self.workspace_root is None:
            self._fail("LSP process started without a workspace root.")
            return
        if self.state == "failed" or self._termination_requested:
            self._terminate_if_running()
            return
        self._initialize_pending = True
        if not self._close_requested:
            self._set_state("initializing")
        try:
            self._write(
                {"jsonrpc": "2.0", "id": _INITIALIZE_REQUEST_ID,
                 "method": "initialize",
                 "params": python_lsp_initialize_params(self.workspace_root)}
            )
        except Exception as exc:
            self._fail(str(exc))

    def _send_or_queue(self, payload: dict[str, Any]) -> None:
        if self._close_requested:
            raise RuntimeError("Language server is closing.")
        if self.state == "ready":
            self._write(payload)
            return
        if self.state in {"starting", "initializing"}:
            self._pending.append(payload)
            return
        raise RuntimeError(
            f"Language server is not ready: {self.provider.provider_id}/{self.state}"
        )

    def _write(self, payload: Mapping[str, Any]) -> None:
        if self._process.state() == QProcess.ProcessState.NotRunning:
            raise RuntimeError("Cannot write to a stopped language server process.")
        written = self._process.write(encode_lsp_message(payload))
        if written < 0:
            self._fail("Failed to write to the language server process.")
            raise RuntimeError("Failed to write to the language server process.")

    def _read_stdout(self) -> None:
        try:
            data = bytes(self._process.readAllStandardOutput())
            for payload in self._framer.feed(data):
                self._handle_message(payload)
        except Exception as exc:
            self._fail(str(exc))

    def _read_stderr(self) -> None:
        raw = bytes(self._process.readAllStandardError()).decode(
            "utf-8", errors="replace"
        )
        message = raw.strip()
        if message:
            logger.info(
                "codegen.external_lsp.stderr provider=%s message=%s",
                self.provider.provider_id,
                message[-4000:],
            )

    def _handle_message(self, payload: dict[str, Any]) -> None:
        request_id = payload.get("id")
        if request_id == _INITIALIZE_REQUEST_ID:
            if (not self._initialize_pending or self.state == "failed"
                    or self._termination_requested or self._process_stopped()):
                return
            self._initialize_pending = False
            if payload.get("error"):
                self._fail(f"Language server initialization failed: {payload['error']}")
                return
            self._initialized = True
            self._write({"jsonrpc": "2.0", "method": "initialized", "params": {}})
            if self._close_requested:
                self._send_shutdown_request()
                return
            self._write(
                {
                    "jsonrpc": "2.0",
                    "method": "workspace/didChangeConfiguration",
                    "params": {"settings": python_lsp_configuration()},
                }
            )
            self._set_state("ready")
            while self._pending and not self._close_requested:
                self._write(self._pending.popleft())
            return
        if request_id == _SHUTDOWN_REQUEST_ID:
            if (not self._close_requested or not self._shutdown_sent
                    or self._exit_sent or self.state == "failed"
                    or self._termination_requested or self._process_stopped()):
                return
            if payload.get("error"):
                self._fail(f"Language server shutdown failed: {payload['error']}")
                return
            self._exit_sent = True
            self._write({"jsonrpc": "2.0", "method": "exit", "params": None})
            self._process.closeWriteChannel()
            return
        if not self._close_requested and self.state != "failed":
            self.message_received.emit(dict(payload))

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        if self._close_requested:
            if self._process_stopped():
                self._complete_close()
            return
        error_value = getattr(error, "value", error)
        self._fail(
            "Language server process error "
            f"{error_value}: {self._process.errorString()}"
        )

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._shutdown_timer.stop()
        self._kill_timer.stop()
        if self._close_requested:
            self._complete_close()
        elif self.state != "failed":
            self._fail(f"Language server exited unexpectedly with code {exit_code}.")

    def _terminate_if_running(self) -> None:
        self._shutdown_timer.stop()
        self._termination_requested = True
        self._initialize_pending = False
        self._pending.clear()
        if self._process_stopped():
            if self._close_requested:
                self._complete_close()
            return
        self._process.terminate()
        if not self._process_stopped():
            self._kill_timer.start()

    def _kill_if_running(self) -> None:
        if not self._process_stopped():
            self._process.kill()
        elif self._close_requested:
            self._complete_close()

    def _process_stopped(self) -> bool:
        return self._process.state() == QProcess.ProcessState.NotRunning

    def _complete_close(self) -> None:
        if self._close_completed or not self._process_stopped():
            return
        self._close_completed = True
        self._shutdown_timer.stop()
        self._kill_timer.stop()
        self._pending.clear()
        self._initialize_pending = False
        if self.state != "failed":
            self._set_state("stopped")
        if self._retained:
            self._shutdown_barrier.forget(self)
            self._retained = False
        _run_close_callbacks(self._close_callbacks, "Language-server")
        self.deleteLater()

    def _fail(self, message: str) -> None:
        self._pending.clear()
        self._initialize_pending = False
        if self.state == "failed":
            self._terminate_if_running()
            return
        self._set_state("failed")
        self.error_received.emit(str(message))
        self._terminate_if_running()

    def _set_state(self, state: str) -> None:
        if self.state == state:
            return
        self.state = state
        self.state_changed.emit(state)


@dataclass
class _SyncedDocument:
    uri: str
    language: str
    text: str
    version: int


def _run_close_callbacks(callbacks: list[Callable[[], None]], label: str) -> None:
    pending = tuple(callbacks)
    callbacks.clear()
    for callback in pending:
        try:
            callback()
        except Exception:
            logger.exception("%s close callback failed", label)


def _complete_service_close(
    retiring_ids: set[int], callbacks: list[Callable[[], None]],
) -> None:
    if not retiring_ids:
        _run_close_callbacks(callbacks, "Language-service")


def _close_transports(
    transports: dict[str, LanguageServerTransport],
    connections: dict[str, tuple[QMetaObject.Connection, ...]],
    retiring_ids: set[int],
    callbacks: list[Callable[[], None]],
) -> None:
    active = tuple(transports.values())
    transports.clear()
    handles = tuple(connections.values())
    connections.clear()
    # Only acknowledgement metadata belongs to the controller. The app barrier
    # retains each native process, including after its controller is destroyed.
    retiring_ids.update(id(transport) for transport in active)
    for group in handles:
        for connection in group:
            try:
                QObject.disconnect(connection)
            except RuntimeError:
                pass  # Qt may already have disconnected a destroyed sender.
    for transport in active:
        def closed(transport_id=id(transport)):
            retiring_ids.discard(transport_id)
            _complete_service_close(retiring_ids, callbacks)

        try:
            transport.close(done=closed)
        except Exception:
            # A failed stop request cannot prove that its process is gone.
            # Continue requesting cleanup of the other admitted transports.
            logger.exception("Failed to request language-server close")
    _complete_service_close(retiring_ids, callbacks)


class MonacoExternalLspController(QObject):
    """Routes Monaco provider requests to one external LSP process per language."""

    status_changed = Signal(object)

    def __init__(
        self,
        *,
        editor: Any,
        providers: tuple[ExternalLspProvider, ...],
        workspace_root: Path,
        transport_factory: Callable[
            [ExternalLspProvider], LanguageServerTransport
        ] = LspJsonRpcProcess,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._editor = editor
        self._providers = tuple(providers)
        self._workspace_root = Path(workspace_root).expanduser().resolve()
        self._transport_factory = transport_factory
        self._transports: dict[str, LanguageServerTransport] = {}
        self._transport_connections: dict[str, tuple[QMetaObject.Connection, ...]] = {}
        self._retiring_transport_ids: set[int] = set()
        self._close_callbacks: list[Callable[[], None]] = []
        self._accepting_events = True
        # Destruction also releases transports, without calling the deleted UI.
        # The transport and QProcess have independent app-owned Qt lifetimes.
        self.destroyed.connect(
            lambda *_args, transports=self._transports,
            connections=self._transport_connections,
            retiring_ids=self._retiring_transport_ids,
            callbacks=self._close_callbacks: _close_transports(
                transports, connections, retiring_ids, callbacks
            )
        )
        self._documents: dict[str, _SyncedDocument] = {}
        self._pending_provider_by_request: dict[str, str] = {}
        self._provider_by_language = {
            language: provider
            for provider in self._providers
            for language in provider.languages
        }

    @property
    def providers(self) -> tuple[ExternalLspProvider, ...]:
        return self._providers

    def set_workspace_root(self, workspace_root: Path) -> None:
        target = Path(workspace_root).expanduser().resolve()
        if target == self._workspace_root:
            self._accepting_events = True
            return
        self.close()
        self._workspace_root = target
        self._documents.clear()
        self._accepting_events = True

    def handle_bridge_event(self, event: MonacoBridgeEvent) -> None:
        if not self._accepting_events:
            return
        if event.kind in {"snapshot", "documentChanged"}:
            self._sync_document_payload(event.payload)
            return
        if event.kind == "languageServiceRequest":
            self._handle_language_service_request(event.payload)

    def close_document(self, uri: str) -> None:
        document = self._documents.pop(str(uri), None)
        if document is None:
            return
        provider = self._provider_by_language.get(document.language)
        if provider is None:
            return
        transport = self._transports.get(provider.provider_id)
        if transport is not None:
            self._send_document_notification(
                provider,
                transport,
                "textDocument/didClose",
                {"textDocument": {"uri": document.uri}},
            )

    def close(self, *, done: Callable[[], None] | None = None) -> None:
        self._accepting_events = False
        if done is not None:
            self._close_callbacks.append(done)
        pending_request_ids = tuple(self._pending_provider_by_request)
        self._pending_provider_by_request.clear()
        self._documents.clear()
        if isValid(self):
            for request_id in pending_request_ids:
                try:
                    self._dispatch_error(request_id, "Language service was closed.")
                except Exception:
                    logger.exception("Failed to publish language-service close response")
        _close_transports(
            self._transports, self._transport_connections,
            self._retiring_transport_ids, self._close_callbacks,
        )

    def diagnostics(self) -> tuple[dict[str, Any], ...]:
        records: list[dict[str, Any]] = []
        for provider in self._providers:
            transport = self._transports.get(provider.provider_id)
            records.append(
                {
                    "provider": provider.provider_id,
                    "languages": list(provider.languages),
                    "state": transport.state if transport is not None else "idle",
                    "workspace": str(self._workspace_root),
                }
            )
        return tuple(records)

    def _sync_document_payload(self, payload: Mapping[str, Any]) -> None:
        uri = str(payload.get("uri") or "").strip()
        language = str(payload.get("language") or "").strip().lower()
        if not uri or language not in self._provider_by_language:
            return
        text = str(payload.get("text") or "")
        try:
            version = max(1, int(payload.get("version") or 1))
        except Exception:
            version = 1
        provider = self._provider_by_language[language]
        transport = self._ensure_transport(provider)
        if transport.state not in {"starting", "initializing", "ready"}:
            return
        previous = self._documents.get(uri)
        if previous is None:
            if self._send_document_notification(
                provider,
                transport,
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": language,
                        "version": version,
                        "text": text,
                    }
                },
            ):
                self._documents[uri] = _SyncedDocument(uri, language, text, version)
            return
        next_version = max(previous.version + 1, version)
        if previous.text == text and previous.language == language:
            return
        if self._send_document_notification(
            provider,
            transport,
            "textDocument/didChange",
            {
                "textDocument": {"uri": uri, "version": next_version},
                "contentChanges": [{"text": text}],
            },
        ):
            self._documents[uri] = _SyncedDocument(uri, language, text, next_version)

    def _send_document_notification(
        self,
        provider: ExternalLspProvider,
        transport: LanguageServerTransport,
        method: str,
        params: Mapping[str, Any],
    ) -> bool:
        if transport.state not in {"starting", "initializing", "ready"}:
            return False
        try:
            transport.send_notification(method, params)
        except RuntimeError as exc:
            self._on_error(provider.provider_id, transport, str(exc))
            return False
        return True

    def _handle_language_service_request(self, payload: Mapping[str, Any]) -> None:
        request_id = str(payload.get("requestId") or "").strip()
        language = str(payload.get("language") or "").strip().lower()
        method = str(payload.get("method") or "").strip()
        uri = str(payload.get("uri") or "").strip()
        params = payload.get("params")
        if not request_id or not method or not uri or not isinstance(params, Mapping):
            self._dispatch_error(request_id, "Invalid Monaco language-service request.")
            return
        provider = self._provider_by_language.get(language)
        if provider is None:
            self._dispatch_error(
                request_id,
                f"No external LSP provider for language '{language}'.",
            )
            return
        if not _method_allowed(method, provider.features):
            self._dispatch_error(
                request_id,
                f"LSP method is not enabled for {provider.provider_id}: {method}",
            )
            return
        try:
            document_payload = payload.get("document")
            if isinstance(document_payload, Mapping):
                self._sync_document_payload(document_payload)
            transport = self._ensure_transport(provider)
            self._pending_provider_by_request[request_id] = provider.provider_id
            transport.send_request(request_id, method, dict(params))
        except Exception as exc:
            self._pending_provider_by_request.pop(request_id, None)
            self._dispatch_error(request_id, str(exc))

    def _ensure_transport(
        self,
        provider: ExternalLspProvider,
    ) -> LanguageServerTransport:
        transport = self._transports.get(provider.provider_id)
        if transport is not None:
            return transport
        transport = self._transport_factory(provider)
        owner_ref = weakref.ref(self)

        def on_message(payload):
            owner = owner_ref()
            if owner is not None and isValid(owner):
                owner._on_message(provider.provider_id, transport, payload)

        def on_state_changed(_state):
            owner = owner_ref()
            if owner is not None and isValid(owner):
                owner._on_state_changed(provider.provider_id, transport)

        def on_error(message):
            owner = owner_ref()
            if owner is not None and isValid(owner):
                owner._on_error(provider.provider_id, transport, message)

        connections = (
            transport.message_received.connect(on_message),
            transport.state_changed.connect(on_state_changed),
            transport.error_received.connect(on_error),
        )
        self._transports[provider.provider_id] = transport
        self._transport_connections[provider.provider_id] = tuple(
            handle for handle in connections
            if isinstance(handle, QMetaObject.Connection)
        )
        transport.start(self._workspace_root)
        self.status_changed.emit(self.diagnostics())
        return transport

    def _on_message(
        self,
        provider_id: str,
        source: LanguageServerTransport,
        payload: Mapping[str, Any],
    ) -> None:
        if self._transports.get(provider_id) is not source:
            return
        method = str(payload.get("method") or "").strip()
        if method == "textDocument/publishDiagnostics":
            params = payload.get("params")
            if isinstance(params, Mapping):
                self._dispatch_diagnostics(provider_id, params)
            return
        request_id = str(payload.get("id") or "").strip()
        if not request_id:
            return
        expected_provider = self._pending_provider_by_request.pop(request_id, None)
        if expected_provider != provider_id:
            logger.warning(
                "codegen.external_lsp.unexpected_response provider=%s request=%s expected=%s",
                provider_id,
                request_id,
                expected_provider,
            )
            return
        command: dict[str, Any] = {
            "type": "languageServiceResponse",
            "requestId": request_id,
            "providerId": provider_id,
        }
        if "error" in payload:
            command["error"] = payload.get("error")
        else:
            command["result"] = payload.get("result")
        self._dispatch(command)

    def _dispatch_diagnostics(
        self,
        provider_id: str,
        params: Mapping[str, Any],
    ) -> None:
        uri = str(params.get("uri") or "").strip()
        raw_diagnostics = params.get("diagnostics")
        if not uri or not isinstance(raw_diagnostics, list):
            return
        diagnostics = [
            _lsp_diagnostic_to_monaco(item)
            for item in raw_diagnostics
            if isinstance(item, Mapping)
        ]
        self._dispatch(
            {
                "type": "setDiagnostics",
                "uri": uri,
                "owner": f"screph-lsp-{provider_id}",
                "diagnostics": diagnostics,
            }
        )

    def _on_state_changed(
        self,
        provider_id: str,
        source: LanguageServerTransport,
    ) -> None:
        if self._transports.get(provider_id) is source:
            self.status_changed.emit(self.diagnostics())

    def _on_error(
        self,
        provider_id: str,
        source: LanguageServerTransport,
        message: str,
    ) -> None:
        if self._transports.get(provider_id) is not source:
            return
        logger.error(
            "codegen.external_lsp.failed provider=%s error=%s",
            provider_id,
            message,
        )
        for request_id, pending_provider in tuple(
            self._pending_provider_by_request.items()
        ):
            if pending_provider != provider_id:
                continue
            self._pending_provider_by_request.pop(request_id, None)
            self._dispatch_error(request_id, message)
        self.status_changed.emit(self.diagnostics())

    def _dispatch_error(self, request_id: str, message: str) -> None:
        if not request_id:
            return
        self._dispatch(
            {
                "type": "languageServiceResponse",
                "requestId": request_id,
                "error": {"code": -32000, "message": str(message)},
            }
        )

    def _dispatch(self, command: dict[str, Any]) -> None:
        dispatch = getattr(self._editor, "dispatch_command", None)
        if callable(dispatch):
            dispatch(command)


_METHOD_FEATURES = {
    "textDocument/completion": "completion",
    "textDocument/hover": "hover",
    "textDocument/definition": "definitions",
    "textDocument/formatting": "formatting",
    "textDocument/signatureHelp": "signature_help",
}


def _method_allowed(method: str, features: tuple[str, ...]) -> bool:
    feature = _METHOD_FEATURES.get(method)
    return bool(feature and feature in features)


def _lsp_diagnostic_to_monaco(item: Mapping[str, Any]) -> dict[str, Any]:
    raw_range = item.get("range")
    range_payload = raw_range if isinstance(raw_range, Mapping) else {}
    start = range_payload.get("start")
    end = range_payload.get("end")
    start_payload = start if isinstance(start, Mapping) else {}
    end_payload = end if isinstance(end, Mapping) else {}
    return {
        "severity": _lsp_severity_name(item.get("severity")),
        "message": str(item.get("message") or ""),
        "startLineNumber": _zero_based_int(start_payload.get("line")) + 1,
        "startColumn": _zero_based_int(start_payload.get("character")) + 1,
        "endLineNumber": _zero_based_int(end_payload.get("line")) + 1,
        "endColumn": _zero_based_int(end_payload.get("character")) + 1,
        "source": str(item.get("source") or "lsp"),
        "code": item.get("code"),
    }


def _zero_based_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except Exception:
        return 0


def _lsp_severity_name(value: Any) -> str:
    try:
        severity = int(value)
    except Exception:
        severity = 1
    return {1: "error", 2: "warning", 3: "info", 4: "hint"}.get(
        severity, "error"
    )


__all__ = [
    "ExternalLspProtocolError",
    "ExternalLspProvider",
    "LanguageServerTransport",
    "LspJsonRpcProcess",
    "LspMessageFramer",
    "MonacoExternalLspController",
    "PYTHON_LSP_FEATURES",
    "PythonLspRuntimeDiagnostics",
    "build_python_lsp_provider",
    "encode_lsp_message",
    "inspect_python_lsp_runtime",
    "python_lsp_configuration",
    "python_lsp_initialize_params",
]
