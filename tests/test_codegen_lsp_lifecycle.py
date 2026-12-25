"""Real Qt process shutdown, independent UI ownership, and Quit admission."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import psutil
import pytest


_ROOT = Path(__file__).resolve().parents[1]
_SERVER = textwrap.dedent(r'''
    import json
    import os
    from pathlib import Path
    import signal
    import sys
    import time
    import psutil

    mode, trace_path = sys.argv[1:]
    def record(kind, **fields):
        with Path(trace_path).open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'kind': kind, 'pid': os.getpid(), **fields}) + '\n')
    record('spawn', created=psutil.Process().create_time())
    if mode in {'timeout', 'failed'}:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

    def reply(request_id, **fields):
        body = json.dumps({'jsonrpc': '2.0', 'id': request_id, **fields}).encode()
        sys.stdout.buffer.write(b'Content-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body)
        sys.stdout.buffer.flush()

    while True:
        headers = {}
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                sys.exit(0)
            if line == b'\r\n':
                break
            name, value = line.decode('ascii').split(':', 1)
            headers[name.lower()] = value.strip()
        payload = json.loads(sys.stdin.buffer.read(int(headers['content-length'])))
        method = payload.get('method', '')
        record('method', method=method)
        if method == 'initialize':
            if mode == 'crash':
                os._exit(7)
            if mode == 'failed':
                reply(payload['id'], error={'code': -32603, 'message': 'test failure'})
            else:
                if mode == 'init':
                    time.sleep(0.15)
                reply(payload['id'], result={'capabilities': {}})
                reply(payload['id'], result={'capabilities': {}})
        elif method == 'shutdown':
            if mode == 'timeout':
                continue
            time.sleep(0.12)
            reply(payload['id'], result=None)
            reply(payload['id'], result=None)
        elif method == 'exit':
            record('exit')
            sys.exit(0)
''')

_GUI_CASE = textwrap.dedent(r'''
    import json
    from pathlib import Path
    import sys
    import psutil
    from PySide6.QtCore import QObject, QProcess, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QWidget
    from shiboken6 import delete, isValid
    from ide_interaction.codegen.editor_host.external_lsp import (
        ExternalLspProvider, LspJsonRpcProcess, MonacoExternalLspController,
    )
    from ide_interaction.codegen.editor_host.monaco_bridge import MonacoBridgeEvent
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.gui import codegen_window as windows
    from ide_interaction.codegen.feedback import integration as feedback
    from ui_common.application_shutdown import application_shutdown_barrier
    from ui_common.qt_application import WidgetScopedApplication

    mode, server, trace_path, workspace = sys.argv[1:]
    root = Path(workspace)
    app = WidgetScopedApplication([]) if mode == 'scoped' else QApplication([])
    assert app.quitOnLastWindowClosed()
    barrier = application_shutdown_barrier()
    transports, native, states, commands, events = [], [], [], [], []
    heartbeat = QTimer(app)
    heartbeat.setInterval(10)
    heartbeat.timeout.connect(lambda: events.append('tick'))
    heartbeat.start()

    class Editor:
        def dispatch_command(self, command):
            commands.append(command)

    class Page(QObject):
        def setWebChannel(self, channel):
            self.channel = channel

    class View(QWidget):
        def __init__(self, parent):
            super().__init__(parent)
            self._page = Page(self)
        def page(self):
            return self._page

    class OwnedEditor(MonacoEditorWidget):
        def __init__(self, parent):
            self.view = View(parent)
            self.qt_bridge = None
            self._load_started = True
        def dispatch_command(self, command):
            assert isValid(self.view), 'A destroyed view received an LSP command'
            commands.append(command)

    class CodeWidget(QWidget):
        def __init__(self, parent, **kwargs):
            super().__init__(parent)
            if mode == 'view':
                monaco_host.MonacoEditorHost.is_available = classmethod(lambda cls: True)
                monaco_host.build_python_lsp_provider = lambda: provider
                monaco_host.MonacoExternalLspController = lambda **ports: MonacoExternalLspController(
                    **ports, transport_factory=factory,
                )
                self.editor = OwnedEditor(self)
                self.host = monaco_host.MonacoEditorHost(
                    editor=self.editor, document_store=DocumentStore(), workspace_root=root,
                )
                self.controller = self.host._external_lsp
                assert self.host.qt_bridge.parent() is self.editor.widget()
                assert self.controller.parent() is self.host.qt_bridge
            else:
                self.controller = MonacoExternalLspController(
                    editor=Editor(), providers=(provider,), workspace_root=root,
                    transport_factory=factory, parent=self,
                )
        def _check_llm_status(self):
            pass
        def _restore_ui_state(self):
            pass
        def has_open_documents(self):
            return False
        def request_close(self, done):
            events.append('approve')
            if mode == 'quit' and events.count('approve') == 1:
                done(False)
                QTimer.singleShot(40, retry_quit)
            else:
                QTimer.singleShot(0, lambda: done(True))
        def stop_background_tasks(self, *, done=None):
            events.append('stop')
            # A destroyed controller keeps only its plain acknowledgement
            # ledger; the app still owns and drains its native transports.
            self.controller.close(done=done)
            self.controller.close()

    def retry_quit():
        assert window.isVisible() and 'stop' not in events
        assert not barrier.quitting and barrier.snapshot()['resource_count'] == 1
        events.append('veto-preserved')
        app.quit()

    def close_window():
        events.append('closing')
        window.close()
        window.close()  # Approval and transport release are idempotent.

    def verify_failure(transport):
        controller = window.codegen_widget.controller
        assert isValid(transport) and transport.state == 'failed'
        assert controller._transports['test'] is transport
        assert barrier.snapshot()['resource_count'] == 1
        if mode == 'failed':
            assert transport._process.state() != QProcess.ProcessState.NotRunning
        else:
            assert transport._process.state() == QProcess.ProcessState.NotRunning
        events.append('failed-owner-preserved')
        app.quit()

    def on_state(transport, state):
        states.append(state)
        if mode == 'switch' and state == 'starting' and len(transports) == 2:
            assert barrier.snapshot()['resource_count'] == 2
            events.append('overlapping-transports')
        if mode == 'early' and state == 'starting':
            window.codegen_widget.controller.close()
            QTimer.singleShot(0, close_window)
        elif mode == 'init' and state == 'initializing':
            QTimer.singleShot(0, close_window)
        elif state == 'failed' and mode in {'failed', 'crash', 'bad'}:
            QTimer.singleShot(40, lambda: verify_failure(transport))
        elif state == 'ready':
            if mode in {'destroy', 'view'}:
                controller = window.codegen_widget.controller
                if mode == 'view':
                    delete(window.codegen_widget.editor.widget())
                    assert not isValid(window.codegen_widget.host.qt_bridge)
                else:
                    delete(controller)
                assert not isValid(controller)
                assert isValid(transport) and transport.parent() is barrier
                assert transport._process.state() != QProcess.ProcessState.NotRunning
                events.append('controller-destroyed')
                QTimer.singleShot(0, close_window)
            elif mode == 'switch' and len(transports) == 1:
                controller = window.codegen_widget.controller
                next_root = root / 'next'
                next_root.mkdir()
                controller.set_workspace_root(next_root)
                assert isValid(transport) and transport.parent() is barrier
                open_document(next_root)
            elif mode == 'switch':
                assert window.codegen_widget.controller._transports['test'] is transport
                events.append('workspace-switched')
                QTimer.singleShot(0, close_window)
            elif mode in {'quit', 'scoped'}:
                QTimer.singleShot(0, app.quit)
            else:
                QTimer.singleShot(0, close_window)

    def factory(provider):
        transport = LspJsonRpcProcess(provider)
        assert transport.parent() is barrier and transport._process.parent() is transport
        if mode == 'timeout':
            transport._shutdown_timer.setInterval(500)
        transport._kill_timer.setInterval(500 if mode == 'failed' else 80)
        meta = {'pid': 0, 'finished': False}
        native.append(meta)
        transports.append(transport)
        def started():
            pid = int(transport._process.processId())
            meta['pid'] = pid
            with Path(trace_path).open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'kind': 'native', 'pid': pid,
                    'created': psutil.Process(pid).create_time()}) + '\n')
        def finished(*_args):
            assert transport._process.state() == QProcess.ProcessState.NotRunning
            meta['finished'] = True
        transport._process.started.connect(started)
        transport._process.finished.connect(finished)
        transport.state_changed.connect(lambda state: on_state(transport, state))
        return transport

    executable = str(root / 'missing-lsp.exe') if mode == 'bad' else sys.executable
    provider = ExternalLspProvider('test', 'test LSP', ('python',), ('completion',),
        (executable, server, mode, trace_path))
    windows.CodegenWidget = CodeWidget
    windows.CodegenWindow._init_theme_menu = lambda self: None
    windows.CodegenWindow._init_runtime_console_dock = lambda self: None
    windows.CodegenWindow._save_runtime_console_state = lambda self: None
    windows.CodegenWindow._maybe_schedule_flow_smoke = lambda self: None
    feedback.install_codegen_feedback = lambda window: None
    from ide_interaction.codegen import plugin_host
    plugin_host.install_code_plugins = lambda window: None
    window = windows.CodegenWindow(settings_manager=object())
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    window.destroyed.connect(lambda *_args: events.append('window-destroyed'))
    app.lastWindowClosed.connect(lambda: events.append('last-window-closed'))
    app.aboutToQuit.connect(lambda: events.append(
        'quit-proven' if barrier.snapshot()['resource_count'] == 0 else 'quit-unproven'))
    window.show()
    def open_document(workspace_root):
        window.codegen_widget.controller.handle_bridge_event(MonacoBridgeEvent('snapshot', {
            'uri': (workspace_root / 'demo.py').as_uri(), 'language': 'python',
            'text': 'print(42)', 'version': 1,
        }))
    QTimer.singleShot(0, lambda: open_document(root))
    watchdog = QTimer(app)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: app.exit(91))  # Emergency exit is a test failure.
    watchdog.start(6000)
    result = app.exec()
    watchdog.stop()
    assert result == 0, (mode, events, states, native)
    assert barrier.snapshot()['resource_count'] == 0
    assert 'window-destroyed' in events and 'last-window-closed' in events
    assert 'quit-proven' in events and 'quit-unproven' not in events
    assert events.count('stop') == 1
    assert all(not isValid(transport) for transport in transports)
    assert all(meta['finished'] for meta in native if meta['pid'])
    assert all(not psutil.pid_exists(meta['pid']) for meta in native if meta['pid'])
    if mode not in {'bad', 'early', 'crash'}:
        assert events.count('tick') >= 5, events
    if mode == 'init':
        assert 'ready' not in states
    print('lsp-proof:' + json.dumps({'events': events, 'states': states, 'native': native}))
''')


@pytest.mark.parametrize('case', (
    'close', 'quit', 'init', 'timeout', 'failed', 'crash', 'bad', 'early',
    'destroy', 'view', 'switch', 'scoped',
))
def test_codegen_lsp_process_lifetime_through_window_and_application_quit(tmp_path, case):
    server = tmp_path / 'lsp.py'
    server.write_text(_SERVER, encoding='utf-8')
    trace_path = tmp_path / 'trace.jsonl'
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    result = None
    try:
        result = subprocess.run(
            [sys.executable, '-c', _GUI_CASE, case, str(server), str(trace_path), str(workspace)],
            cwd=_ROOT, capture_output=True, text=True, timeout=15,
            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                 'SCREPH_CONFIG_DIR': str(tmp_path / 'config'),
                 'PYTHONDONTWRITEBYTECODE': '1'},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert 'lsp-proof:' in result.stdout, result.stdout + result.stderr
        assert 'QProcess: Destroyed while process' not in result.stderr, result.stderr
        records = [json.loads(line) for line in trace_path.read_text(encoding='utf-8').splitlines()] if trace_path.exists() else []
        children = [record for record in records if record['kind'] == 'spawn']
        assert len(children) == (0 if case in {'bad', 'early'} else 2 if case == 'switch' else 1)
        for child in children:
            assert not psutil.pid_exists(child['pid']), child
            methods = [record['method'] for record in records
                       if record['kind'] == 'method' and record['pid'] == child['pid']]
            assert methods.count('initialize') == 1
            if case in {'failed', 'crash'}:
                assert 'shutdown' not in methods and 'exit' not in methods
            elif case == 'timeout':
                assert methods.count('shutdown') == 1 and 'exit' not in methods
            else:
                assert methods.count('initialized') == methods.count('shutdown') == methods.count('exit') == 1
                assert methods.index('shutdown') < methods.index('exit')
            if case == 'init':
                assert 'workspace/didChangeConfiguration' not in methods
                assert 'textDocument/didOpen' not in methods
    finally:
        # Even a failed regression must not leave its explicitly created worker.
        if trace_path.exists():
            for line in trace_path.read_text(encoding='utf-8').splitlines():
                record = json.loads(line)
                if record['kind'] not in {'spawn', 'native'}:
                    continue
                try:
                    process = psutil.Process(record['pid'])
                    if process.create_time() == record['created']:
                        for child in process.children(recursive=True):
                            child.kill()
                        process.kill()
                except psutil.NoSuchProcess:
                    pass
