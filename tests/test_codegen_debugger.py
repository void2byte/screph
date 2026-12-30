from __future__ import annotations

import queue
import sys
import time

import pytest

from ide_interaction.codegen.debugger.launch import build_debug_launch
from ide_interaction.codegen.debugger.protocol import DapDecoder, encode_message
from ide_interaction.codegen.debugger.session import PythonDebugSession


def test_dap_handles_utf8_byte_fragments_and_consecutive_frames():
    message = dict(seq=1, type='event', event='output', body=dict(output='Шаг 🐍'))
    raw = encode_message(message) * 2
    decoder = DapDecoder(); received = []
    for byte in raw:
        received.extend(decoder.feed(bytes([byte])))
    decoder.finish()
    assert received == [message, message]


@pytest.mark.parametrize('data', [b'Content-Length: -1\r\n\r\n',
    b'Content-Length: 99999999\r\n\r\n', b'Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}',
    b'Content-Length: 2\r\n\r\n{}', b'x' * 8193])
def test_dap_rejects_invalid_or_unbounded_messages(data):
    with pytest.raises(ValueError):
        DapDecoder().feed(data)


def test_dap_rejects_partial_stream_end():
    decoder = DapDecoder()
    decoder.feed(b'Content-Length: 22\r\n\r\n{')
    with pytest.raises(ValueError, match='inside'):
        decoder.finish()


class Events:
    def __init__(self):
        self.queue = queue.Queue()
        self.all = []

    def receive(self, event):
        self.all.append(event)
        self.queue.put(event)

    def until(self, kind, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                event = self.queue.get(timeout=max(.01, end - time.monotonic()))
            except queue.Empty:
                break
            if event['kind'] == kind:
                return event
            assert event['kind'] not in ('error', 'terminal'), event
        seen = [(event['kind'], event.get('status')) for event in self.all]
        raise AssertionError(f'No {kind} event within {timeout}s. Events: {seen}')

    def initial_stack(self):
        # Adapter startup, initialize and launch have separate deadlines. A
        # paused adapter can send the first stack without a running status.
        self.until('launch')
        self.until('capabilities')
        assert self.until('status')['status'] == 'configuring'
        return self.until('stack')


def session_for(path, events, **kwargs):
    return PythonDebugSession(lambda: build_debug_launch(path, python_command=(sys.executable,),
        adapter_command=(sys.executable,)), on_event=events.receive, **kwargs)


def test_native_debugpy_breakpoints_steps_locals_and_clean_process_exit(tmp_path):
    pytest.importorskip('debugpy')
    path = tmp_path / 'automation.py'
    path.write_text('# Action: compute value\ndef transform(n):\n    value = n + 1\n    return value\nresult = transform(3)\nprint("λ", result)\n', encoding='utf-8')
    events = Events(); session = session_for(path, events, breakpoints={str(path): [5]})
    session.start()
    try:
        first = events.initial_stack()
        assert first['reason'] == 'entry'
        session.command('continue')
        second = events.until('stack')
        assert second['frames'][0]['line'] == 5 and second['reason'] == 'breakpoint'
        session.command('stepIn')
        third = events.until('stack')
        assert third['frames'][0]['name'] == 'transform' and third['frames'][0]['line'] == 3
        scopes = events.until('scopes')
        local = next(item for item in scopes['scopes'] if item['name'] == 'Locals')
        session.command('variables', reference=local['variablesReference'])
        variables = events.until('variables')['variables']
        assert next(item for item in variables if item['name'] == 'n')['value'] == '3'
        session.command('next'); assert events.until('stack')['frames'][0]['line'] == 4
        session.command('stepOut'); assert events.until('stack')['frames'][0]['line'] == 5
        session.command('continue')
        final = events.until('terminal')
        assert final['error'] is None
        assert final['receipt']['process_tree_cleanup_error'] == ''
        assert session.wait(5)
        output = ''.join(e.get('output', '') for e in events.all if e['kind'] == 'output')
        assert 'λ 4' in output
    finally:
        session.stop(); assert session.wait(15)


def test_native_stop_on_entry_does_not_execute_program_or_allow_late_commands(tmp_path):
    pytest.importorskip('debugpy')
    marker = tmp_path / 'effect.txt'
    path = tmp_path / 'not_started.py'
    path.write_text(f'from pathlib import Path\nPath({str(marker)!r}).write_text("executed")\n', encoding='utf-8')
    events = Events(); session = session_for(path, events)
    session.start()
    try:
        assert events.initial_stack()['reason'] == 'entry'
        session.stop()
        assert session.command('continue') is False
        final = events.until('terminal')
        assert final['receipt']['process_tree_cleanup_error'] == ''
        assert not marker.exists()
    finally:
        session.stop(); assert session.wait(15)


def test_native_uncaught_exception_preserves_stack_and_output(tmp_path):
    pytest.importorskip('debugpy')
    from ide_interaction.codegen.debugger.launch import DebugOptions
    path = tmp_path / 'raises.py'
    path.write_text('def act():\n    raise ValueError("missing region")\nact()\n', encoding='utf-8')
    events = Events()
    session = PythonDebugSession(lambda: build_debug_launch(path, python_command=(sys.executable,),
        adapter_command=(sys.executable,), options=DebugOptions(stop_on_entry=False)), on_event=events.receive)
    session.start()
    try:
        stopped = events.initial_stack()
        assert stopped['reason'] == 'exception'
        assert stopped['frames'][0]['name'] == 'act' and stopped['frames'][0]['line'] == 2
        session.command('continue')
        final = events.until('terminal')
        assert final['error'] is None and final['receipt']['process_tree_cleanup_error'] == ''
        assert 'missing region' in ''.join(e.get('output', '') for e in events.all)
        assert any(e['kind'] == 'exited' and e['details']['exitCode'] != 0 for e in events.all)
    finally:
        session.stop(); assert session.wait(15)
