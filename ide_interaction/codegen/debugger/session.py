"""One DAP session. A worker serializes requests; the shared host owns processes."""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path
import queue
import threading
import time

from runtime.process_host import ControlledProcessHost, ProcessStream
from .launch import DebugLaunch
from .protocol import DapDecoder, encode_message


class PythonDebugSession:
    def __init__(self, launch_factory, *, on_event, process_host=None, breakpoints=None):
        self._launch_factory = launch_factory
        self._on_event = on_event
        self._host = process_host or ControlledProcessHost()
        self._breakpoints = deepcopy(breakpoints or {})
        self._queue = queue.Queue(maxsize=512)
        self._stop = threading.Event()
        self._overflow = threading.Event()
        self._thread = None
        self._process = None
        self._launch = None
        self._status = 'idle'
        self._seq = 0
        self._pending = {}
        self._epoch = 0
        self._thread_id = None
        self._config_pending = set()
        self._disconnect_sent = False
        self._stop_deadline = None
        self._receipt = None
        self._decoder = DapDecoder()

    @property
    def is_active(self):
        return self._thread is not None and self._thread.is_alive()

    @property
    def status(self):
        return self._status

    def start(self):
        if self._thread is not None:
            raise RuntimeError('A debug session can only be started once')
        self._thread = threading.Thread(target=self._run, name='code-debug-session', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def command(self, name, **arguments):
        if name not in {'continue', 'next', 'stepIn', 'stepOut', 'pause', 'frame', 'variables', 'breakpoints', 'evaluate'}:
            raise ValueError('Unsupported debugger command')
        if self._stop.is_set() or not self.is_active:
            return False
        try:
            self._queue.put_nowait(('command', (name, deepcopy(arguments))))
        except queue.Full:
            return False
        return True

    def wait(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
        return not self.is_active

    def _emit(self, kind, **payload):
        self._on_event(dict(kind=kind, session_id=self._launch.session_id if self._launch else None,
                            epoch=self._epoch, **deepcopy(payload)))

    def _state(self, status):
        self._status = status
        self._emit('status', status=status)

    def _receive(self, kind, value):
        try:
            self._queue.put_nowait((kind, value))
        except queue.Full:
            self._overflow.set()

    def _run(self):
        failure = None
        try:
            self._state('starting')
            self._launch = self._launch_factory()
            if not isinstance(self._launch, DebugLaunch):
                raise TypeError('Debug launch factory must return DebugLaunch')
            if self._stop.is_set():
                return
            self._process = self._host.start(self._launch.process,
                on_output=lambda stream, text: self._receive('output', (stream, text)),
                on_terminal=lambda receipt: self._receive('terminal', receipt))
            self._emit('launch', path=self._launch.target.subject.file_path,
                       text_sha256=self._launch.text_sha256, source_text=self._launch.source_text)
            self._request('initialize', dict(clientID='screph-code', clientName='Screph Code',
                adapterID='python', pathFormat='path', linesStartAt1=True, columnsStartAt1=True,
                supportsVariableType=True, supportsVariablePaging=True, supportsRunInTerminalRequest=False))
            while self._receipt is None:
                if self._overflow.is_set():
                    raise BufferError('Debug event queue overflow; execution is being stopped')
                if self._stop.is_set():
                    self._disconnect()
                if self._stop_deadline is not None and time.monotonic() >= self._stop_deadline:
                    self._process.request_stop('debug session drain deadline')
                    self._stop_deadline = None
                if not self._stop.is_set() and any(row[2] < time.monotonic() for row in self._pending.values()):
                    raise TimeoutError('Debug adapter response timed out')
                try:
                    kind, value = self._queue.get(timeout=.05)
                except queue.Empty:
                    continue
                if kind == 'terminal':
                    self._receipt = value
                elif kind == 'output':
                    stream, text = value
                    if stream is ProcessStream.STDOUT:
                        for message in self._decoder.feed(text.encode('utf-8')):
                            self._message(message)
                    else:
                        self._emit('output', category='stderr', output=text)
                elif kind == 'command' and not self._stop.is_set():
                    self._command(*value)
            self._decoder.finish()
            if self._receipt.protocol_error:
                raise RuntimeError(f'Debug adapter transport failed: {self._receipt.protocol_error}')
            if self._receipt.exit_code not in (None, 0) and not self._disconnect_sent:
                raise RuntimeError(f'Debug adapter exited with code {self._receipt.exit_code}')
        except Exception as error:
            failure = f'{type(error).__name__}: {error}'
            self._emit('error', message=failure)
        finally:
            self._stop.set()
            if self._process is not None and self._receipt is None:
                self._state('stopping')
                self._process.request_stop('debug session closed')
                # This is the worker, never the GUI thread. Keep ownership until
                # the host confirms process-tree and stream cleanup.
                self._receipt = self._process.wait()
            self._pending.clear()
            self._state('ended')
            self._emit('terminal', error=failure,
                receipt=self._receipt.to_document() if self._receipt is not None else None)

    def _request(self, command, arguments=None, context=None):
        self._seq += 1
        sequence = self._seq
        frame = encode_message(dict(seq=sequence, type='request', command=command, arguments=arguments or {}))
        if not self._process.send_input(frame):
            raise RuntimeError('Debug adapter input is closed')
        self._pending[sequence] = (command, context, time.monotonic() + 30)
        return sequence

    def _disconnect(self):
        if self._disconnect_sent:
            return
        self._disconnect_sent = True
        self._epoch += 1
        self._state('stopping')
        self._pending.clear()
        self._request('disconnect', dict(terminateDebuggee=True, restart=False))
        self._stop_deadline = time.monotonic() + 3

    def _message(self, message):
        kind = message['type']
        if kind == 'request':
            self._seq += 1
            self._process.send_input(encode_message(dict(seq=self._seq, type='response',
                request_seq=message['seq'], command=message.get('command'), success=False,
                message='Screph Code does not execute reverse adapter commands')))
        elif kind == 'event':
            self._event(message.get('event'), message.get('body') or {})
        else:
            request = self._pending.pop(message.get('request_seq'), None)
            if request is None:
                return  # A stop revokes pending requests from the previous pause.
            command, context, _ = request
            if message.get('command') != command:
                raise ValueError('DAP response does not match its request')
            if message.get('success') is not True:
                detail = str(message.get('message', 'Debug request failed'))
                if command in ('initialize', 'launch', 'configurationDone') or message.get('request_seq') in self._config_pending:
                    raise RuntimeError(f'{command}: {detail}')
                self._emit('request_error', command=command, message=detail)
                return
            self._response(command, message.get('body') or {}, context)
            if message.get('request_seq') in self._config_pending:
                self._config_pending.remove(message['request_seq'])
                if not self._config_pending:
                    self._request('configurationDone')

    def _event(self, name, body):
        if name == 'output':
            self._emit('output', category=body.get('category', 'console'), output=body.get('output', ''))
        elif name == 'initialized' and not self._stop.is_set():
            self._state('configuring')
            for path, lines in self._breakpoints.items():
                self._config_pending.add(self._set_breakpoints(path, lines))
            filters = ['uncaught'] if self._launch.options.break_on_uncaught else []
            self._config_pending.add(self._request('setExceptionBreakpoints', dict(filters=filters)))
        elif name == 'stopped' and not self._stop.is_set():
            self._epoch += 1
            self._thread_id = body.get('threadId')
            self._state('paused')
            self._emit('stopped', details=body)
            self._request('threads', context=dict(epoch=self._epoch, reason=body.get('reason', 'pause')))
        elif name == 'continued' and not self._stop.is_set():
            self._state('running')
        elif name == 'terminated':
            self._stop.set()
        elif name in ('exited', 'breakpoint'):
            self._emit(name, details=body)

    def _response(self, command, body, context):
        if command == 'initialize':
            path = Path(self._launch.target.subject.file_path)
            if 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest() != self._launch.target.subject.digest:
                raise ValueError('Program changed while the debug adapter was starting')
            self._emit('capabilities', capabilities=body)
            self._request('launch', self._launch.dap_arguments())
        elif command == 'configurationDone':
            if self._status != 'paused':
                self._state('running')
        elif command == 'setBreakpoints':
            self._emit('breakpoints', path=context['path'], breakpoints=body.get('breakpoints', []))
        elif isinstance(context, dict) and context.get('epoch') != self._epoch:
            return
        elif command == 'threads':
            threads = body.get('threads', [])
            self._emit('threads', threads=threads)
            if not threads:
                return
            ids = [row['id'] for row in threads]
            if self._thread_id not in ids:
                self._thread_id = ids[0]
            if context.get('purpose') == 'pause':
                self._request('pause', dict(threadId=self._thread_id))
            elif self._status == 'paused':
                self._request('stackTrace', dict(threadId=self._thread_id, startFrame=0, levels=50), context)
        elif command == 'stackTrace':
            frames = body.get('stackFrames', [])
            self._emit('stack', frames=frames, reason=context.get('reason', ''), thread_id=self._thread_id)
            if frames:
                self._request('scopes', dict(frameId=frames[0]['id']), dict(epoch=self._epoch, frame_id=frames[0]['id']))
        elif command == 'scopes':
            self._emit('scopes', scopes=body.get('scopes', []), frame_id=context['frame_id'])
        elif command == 'variables':
            self._emit('variables', variables=body.get('variables', []), reference=context['reference'])
        elif command == 'evaluate':
            self._emit('evaluation', result=body, expression=context['expression'])

    def _set_breakpoints(self, path, lines):
        path = Path(path).resolve(strict=True)
        if path.suffix.casefold() != '.py' or not isinstance(lines, (list, tuple)) or len(lines) > 1000:
            raise ValueError('Breakpoints require a Python file and at most 1000 lines')
        if any(type(line) is not int or not 0 < line <= 10_000_000 for line in lines):
            raise ValueError('Breakpoints require positive source line numbers')
        return self._request('setBreakpoints', dict(source=dict(path=str(path)),
            breakpoints=[dict(line=line) for line in sorted(set(lines))]), dict(path=str(path)))

    def _command(self, name, arguments):
        try:
            if name == 'breakpoints':
                self._set_breakpoints(arguments['path'], arguments['lines'])
            elif name == 'pause' and self._status == 'running':
                self._request('threads', context=dict(epoch=self._epoch, purpose='pause'))
            elif self._status != 'paused':
                self._emit('request_error', command=name, message='Debugger is not paused')
            elif name in ('continue', 'next', 'stepIn', 'stepOut'):
                if self._thread_id is None:
                    raise ValueError('Paused thread is not available yet')
                self._epoch += 1
                self._request(name, dict(threadId=self._thread_id, singleThread=False))
                self._state('running')
            elif name == 'frame':
                frame = arguments['frame_id']
                self._request('scopes', dict(frameId=frame), dict(epoch=self._epoch, frame_id=frame))
            elif name == 'variables':
                ref = arguments['reference']
                self._request('variables', dict(variablesReference=ref, start=0, count=200), dict(epoch=self._epoch, reference=ref))
            elif name == 'evaluate':
                text = arguments['expression']
                if not isinstance(text, str) or not 0 < len(text) <= 8192:
                    raise ValueError('Expression must contain 1..8192 characters')
                self._request('evaluate', dict(expression=text, frameId=arguments['frame_id'], context='repl'),
                    dict(epoch=self._epoch, expression=text))
        except (ValueError, KeyError, OSError) as error:
            self._emit('request_error', command=name, message=str(error))
