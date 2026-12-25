from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer

from ide_interaction.codegen.editor_host import (
    ExternalLspProtocolError,
    ExternalLspProvider,
    LspJsonRpcProcess,
    LspMessageFramer,
    MonacoExternalLspController,
    MonacoLanguageServiceRegistry,
    build_python_lsp_provider,
    encode_lsp_message,
    inspect_python_lsp_runtime,
)
from ide_interaction.codegen.editor_host.monaco_bridge import MonacoBridgeEvent


class _Signal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, value):
        for callback in tuple(self._callbacks):
            callback(value)


class _FakeTransport:
    def __init__(self, provider):
        self.provider = provider
        self.state = "stopped"
        self.message_received = _Signal()
        self.state_changed = _Signal()
        self.error_received = _Signal()
        self.workspace = None
        self.requests = []
        self.notifications = []
        self.closed = False

    def start(self, workspace_root):
        self.workspace = Path(workspace_root)
        self.state = "ready"
        self.state_changed.emit(self.state)

    def send_request(self, request_id, method, params):
        self.requests.append((request_id, method, dict(params)))

    def send_notification(self, method, params):
        self.notifications.append((method, dict(params)))

    def close(self, *, done=None):
        self.closed = True
        self.state = "stopped"
        self.state_changed.emit(self.state)
        if done is not None:
            done()


class _FakeEditor:
    def __init__(self):
        self.commands = []

    def dispatch_command(self, command):
        self.commands.append(dict(command))


def _python_provider(command=("python", "-m", "pylsp")):
    return ExternalLspProvider(
        provider_id="python",
        display_name="python-lsp-server",
        languages=("python",),
        features=(
            "completion",
            "diagnostics",
            "hover",
            "definitions",
            "formatting",
            "signature_help",
        ),
        command=command,
    )


def test_lsp_message_framer_handles_fragmented_messages():
    first = {"jsonrpc": "2.0", "id": "one", "result": {"ok": True}}
    second = {"jsonrpc": "2.0", "method": "window/logMessage", "params": {}}
    encoded = encode_lsp_message(first) + encode_lsp_message(second)
    framer = LspMessageFramer()

    assert framer.feed(encoded[:11]) == ()
    messages = framer.feed(encoded[11:])

    assert messages == (first, second)


def test_lsp_message_framer_rejects_invalid_content_length():
    framer = LspMessageFramer()

    with pytest.raises(ExternalLspProtocolError, match="Content-Length"):
        framer.feed(b"Content-Length: invalid\r\n\r\n{}")


def test_python_lsp_provider_replaces_syntax_only_placeholder():
    provider = _python_provider()
    registry = MonacoLanguageServiceRegistry(external_providers=(provider,))

    completion = registry.require(language="python", feature="completion")
    capabilities = registry.capabilities()

    assert completion.capability_id == "screph.external_lsp.python"
    assert completion.mode == "external_lsp"
    assert not any(item.mode == "syntax_only" for item in capabilities)
    assert not any(item.capability_id == "screph.external_lsp" for item in capabilities)


def test_external_lsp_controller_syncs_documents_requests_and_diagnostics(tmp_path):
    editor = _FakeEditor()
    transports = []

    def factory(provider):
        transport = _FakeTransport(provider)
        transports.append(transport)
        return transport

    controller = MonacoExternalLspController(
        editor=editor,
        providers=(_python_provider(),),
        workspace_root=tmp_path,
        transport_factory=factory,
    )
    uri = (tmp_path / "demo.py").as_uri()
    document = {
        "documentId": "demo",
        "uri": uri,
        "filePath": str(tmp_path / "demo.py"),
        "language": "python",
        "text": "import os\nos.pa",
        "version": 1,
        "dirty": True,
    }

    controller.handle_bridge_event(MonacoBridgeEvent("snapshot", document))
    controller.handle_bridge_event(
        MonacoBridgeEvent(
            "languageServiceRequest",
            {
                "requestId": "request-1",
                "method": "textDocument/completion",
                "uri": uri,
                "language": "python",
                "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 1, "character": 5},
                },
                "document": document,
            },
        )
    )

    transport = transports[0]
    assert transport.workspace == tmp_path.resolve()
    assert transport.notifications[0][0] == "textDocument/didOpen"
    assert transport.requests[0][0:2] == (
        "request-1",
        "textDocument/completion",
    )

    transport.message_received.emit(
        {"jsonrpc": "2.0", "id": "request-1", "result": [{"label": "path"}]}
    )
    transport.message_received.emit(
        {
            "jsonrpc": "2.0",
            "method": "textDocument/publishDiagnostics",
            "params": {
                "uri": uri,
                "diagnostics": [
                    {
                        "range": {
                            "start": {"line": 0, "character": 0},
                            "end": {"line": 0, "character": 6},
                        },
                        "severity": 2,
                        "message": "unused import",
                        "source": "flake8",
                        "code": "F401",
                    }
                ],
            },
        }
    )

    response = next(
        item for item in editor.commands if item["type"] == "languageServiceResponse"
    )
    diagnostics = next(
        item for item in editor.commands if item["type"] == "setDiagnostics"
    )
    assert response["result"][0]["label"] == "path"
    assert diagnostics["owner"] == "screph-lsp-python"
    assert diagnostics["diagnostics"][0]["startLineNumber"] == 1
    assert diagnostics["diagnostics"][0]["severity"] == "warning"

    controller.close_document(uri)
    controller.close()

    assert transport.notifications[-1][0] == "textDocument/didClose"
    assert transport.closed is True


def test_external_lsp_controller_ignores_stale_transport_after_workspace_change(
    tmp_path,
):
    editor = _FakeEditor()
    transports = []

    def factory(provider):
        transport = _FakeTransport(provider)
        transports.append(transport)
        return transport

    controller = MonacoExternalLspController(
        editor=editor,
        providers=(_python_provider(),),
        workspace_root=tmp_path,
        transport_factory=factory,
    )
    first_uri = (tmp_path / "first.py").as_uri()
    controller.handle_bridge_event(
        MonacoBridgeEvent(
            "snapshot",
            {
                "uri": first_uri,
                "language": "python",
                "text": "first = True",
                "version": 1,
            },
        )
    )
    first_transport = transports[0]

    next_workspace = tmp_path / "next"
    next_workspace.mkdir()
    controller.set_workspace_root(next_workspace)
    next_uri = (next_workspace / "second.py").as_uri()
    controller.handle_bridge_event(
        MonacoBridgeEvent(
            "languageServiceRequest",
            {
                "requestId": "new-request",
                "method": "textDocument/completion",
                "uri": next_uri,
                "language": "python",
                "params": {"textDocument": {"uri": next_uri}},
                "document": {
                    "uri": next_uri,
                    "language": "python",
                    "text": "second = True",
                    "version": 1,
                },
            },
        )
    )
    second_transport = transports[1]

    first_transport.message_received.emit(
        {"jsonrpc": "2.0", "id": "new-request", "result": [{"label": "stale"}]}
    )
    first_transport.error_received.emit("stale failure")
    second_transport.message_received.emit(
        {"jsonrpc": "2.0", "id": "new-request", "result": [{"label": "fresh"}]}
    )

    responses = [
        command
        for command in editor.commands
        if command.get("type") == "languageServiceResponse"
        and command.get("requestId") == "new-request"
    ]
    assert responses == [
        {
            "type": "languageServiceResponse",
            "requestId": "new-request",
            "providerId": "python",
            "result": [{"label": "fresh"}],
        }
    ]


@pytest.mark.parametrize("workspace_kind", ("missing", "file"))
def test_external_lsp_controller_rejects_invalid_workspace_without_breaking_documents(
    tmp_path, workspace_kind, caplog, qt_application,
):
    workspace = tmp_path / workspace_kind
    if workspace_kind == "file":
        workspace.write_text("keep selected workspace unchanged", encoding="utf-8")
    editor = _FakeEditor()
    controller = MonacoExternalLspController(
        editor=editor,
        providers=(_python_provider(),),
        workspace_root=workspace,
    )
    uri = (tmp_path / "demo.py").as_uri()
    document = {"uri": uri, "language": "python", "text": "print(2 + 3)", "version": 1}

    controller.handle_bridge_event(MonacoBridgeEvent("snapshot", document))
    controller.handle_bridge_event(MonacoBridgeEvent("documentChanged", {**document, "version": 2}))
    controller.handle_bridge_event(MonacoBridgeEvent("languageServiceRequest", {
        "requestId": "failed-workspace", "method": "textDocument/hover",
        "uri": uri, "language": "python", "params": {"textDocument": {"uri": uri}},
        "document": document,
    }))

    assert controller.diagnostics()[0]["state"] == "failed"
    assert controller.diagnostics()[0]["workspace"] == str(workspace.resolve())
    assert "LSP workspace is not a directory" in caplog.text
    response = editor.commands[-1]
    assert response["requestId"] == "failed-workspace"
    assert "python/failed" in response["error"]["message"]
    if workspace_kind == "missing":
        assert not workspace.exists()
    else:
        assert workspace.read_text(encoding="utf-8") == "keep selected workspace unchanged"
    controller.close_document(uri)
    controller.close()


def test_external_lsp_controller_does_not_mark_rejected_notification_synced(tmp_path):
    class FailingTransport(_FakeTransport):
        def send_notification(self, method, params):
            if not self.notifications:
                self.notifications.append(("rejected", {}))
                self.state = "failed"
                raise RuntimeError("Language server stopped before notification")
            super().send_notification(method, params)

    transport = FailingTransport(_python_provider())
    controller = MonacoExternalLspController(
        editor=_FakeEditor(), providers=(transport.provider,), workspace_root=tmp_path,
        transport_factory=lambda _provider: transport,
    )
    document = {"uri": (tmp_path / "demo.py").as_uri(), "language": "python",
                "text": "print(2 + 3)", "version": 1}

    controller.handle_bridge_event(MonacoBridgeEvent("snapshot", document))
    assert controller.diagnostics()[0]["state"] == "failed"
    transport.state = "ready"
    controller.handle_bridge_event(MonacoBridgeEvent("snapshot", document))

    assert transport.notifications[-1][0] == "textDocument/didOpen"
    assert transport.notifications[-1][1]["textDocument"]["text"] == "print(2 + 3)"
    controller.close()


def test_python_lsp_runtime_probe_resolves_screph_entrypoint():
    diagnostics = inspect_python_lsp_runtime()
    provider = build_python_lsp_provider()

    assert diagnostics.ready is True
    assert diagnostics.command[-1] == "--codegen-python-lsp"
    assert provider is not None
    assert provider.capability.mode == "external_lsp"
    assert provider.capability.languages == ("python",)


def test_python_lsp_runtime_probe_fails_closed_when_plugin_is_missing(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.external_lsp.importlib.util.find_spec",
        lambda name: None if name == "yapf" else object(),
    )

    diagnostics = inspect_python_lsp_runtime()

    assert diagnostics.ready is False
    assert "yapf" in diagnostics.reason
    assert build_python_lsp_provider() is None


def test_real_python_lsp_process_initializes_and_completes(tmp_path, monkeypatch, qt_application):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    loop = QEventLoop()
    provider = build_python_lsp_provider()
    assert provider is not None
    transport = LspJsonRpcProcess(provider)
    result = {"ready": False, "completion": False, "errors": []}
    uri = (tmp_path / "demo.py").as_uri()

    def on_state(state):
        if state == "ready":
            result["ready"] = True
            transport.send_notification(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": "python",
                        "version": 1,
                        "text": "import os\nos.pa",
                    }
                },
            )
            transport.send_request(
                "completion-smoke",
                "textDocument/completion",
                {
                    "textDocument": {"uri": uri},
                    "position": {"line": 1, "character": 5},
                },
            )
        elif state in {"stopped", "failed"} and result["completion"]:
            loop.quit()

    def on_message(payload):
        if payload.get("id") != "completion-smoke":
            return
        raw_result = payload.get("result")
        items = (
            raw_result.get("items", [])
            if isinstance(raw_result, dict)
            else (raw_result or [])
        )
        result["completion"] = any(
            isinstance(item, dict) and item.get("label") == "path"
            for item in items
        )
        transport.close()

    def on_error(message):
        result["errors"].append(str(message))
        loop.quit()

    transport.state_changed.connect(on_state)
    transport.message_received.connect(on_message)
    transport.error_received.connect(on_error)
    QTimer.singleShot(20_000, loop.quit)
    transport.start(tmp_path)
    loop.exec()
    if not result["completion"]:
        transport.close()

    assert result == {"ready": True, "completion": True, "errors": []}


def test_controller_waits_for_all_retiring_transport_acknowledgements(tmp_path, caplog):
    class DeferredTransport(_FakeTransport):
        def __init__(self, provider):
            super().__init__(provider)
            self.callbacks = []

        def close(self, *, done=None):
            self.closed = True
            self.state = "stopping"
            if done is not None:
                self.callbacks.append(done)

        def finish(self):
            self.state = "stopped"
            callbacks, self.callbacks = self.callbacks, []
            for callback in callbacks:
                callback()

    editor, transports, acknowledged = _FakeEditor(), [], []

    def factory(provider):
        transport = DeferredTransport(provider)
        transports.append(transport)
        return transport

    controller = MonacoExternalLspController(
        editor=editor, providers=(_python_provider(),), workspace_root=tmp_path,
        transport_factory=factory,
    )

    def open_document(root):
        controller.handle_bridge_event(MonacoBridgeEvent("snapshot", {
            "uri": (root / "demo.py").as_uri(), "language": "python",
            "text": "value = 1", "version": 1,
        }))

    open_document(tmp_path)
    next_root = tmp_path / "next"
    next_root.mkdir()
    controller.set_workspace_root(next_root)
    open_document(next_root)
    assert len(transports) == 2
    controller.handle_bridge_event(MonacoBridgeEvent("languageServiceRequest", {
        "requestId": "closing-request", "method": "textDocument/completion",
        "uri": (next_root / "demo.py").as_uri(), "language": "python",
        "params": {},
    }))
    editor.dispatch_command = lambda _command: (_ for _ in ()).throw(RuntimeError("offline editor dispatch failure"))
    controller.close(done=lambda: (_ for _ in ()).throw(RuntimeError("offline controller callback failure")))
    controller.close(done=lambda: acknowledged.append("first"))
    controller.close(done=lambda: acknowledged.append("second"))
    open_document(next_root)
    assert len(transports) == 2  # Late browser events cannot reopen a closing service.
    assert controller._retiring_transport_ids == {id(item) for item in transports}
    transports[1].finish()
    assert acknowledged == []
    transports[0].finish()
    assert acknowledged == ["first", "second"]
    assert "Language-service close callback failed" in caplog.text
    assert "Failed to publish language-service close response" in caplog.text
    assert controller._retiring_transport_ids == set()
    controller.close(done=lambda: acknowledged.append("idle"))
    assert acknowledged == ["first", "second", "idle"]


def test_failed_process_start_acknowledges_repeated_close_once(tmp_path, qtbot):
    transport = LspJsonRpcProcess(_python_provider((str(tmp_path / "missing-lsp"),)))
    acknowledged, errors = [], []
    transport.error_received.connect(errors.append)
    transport.start(tmp_path)
    qtbot.waitUntil(lambda: transport.state == "failed")
    assert len(errors) == 1
    transport.close(done=lambda: acknowledged.append("first"))
    transport.close(done=lambda: acknowledged.append("second"))
    assert acknowledged == ["first", "second"]
    assert transport.state == "failed"
    assert not transport._shutdown_timer.isActive()
    assert not transport._kill_timer.isActive()
