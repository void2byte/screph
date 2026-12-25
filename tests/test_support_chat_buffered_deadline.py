"""An overdue GUI timer must consume an already-complete helper pipe response."""

import json
import sys
from threading import Event
from time import monotonic

import pytest
from PySide6.QtCore import QProcess

from auth.chat.controller import SupportChatController
from auth.chat.ipc_protocol import protocol_description


_CHILD = r'''
import json, sys, time
from pathlib import Path
root, mode, description = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
request = json.loads(sys.stdin.readline())
while not root.with_suffix('.go').exists():
    time.sleep(.005)
response = {'protocol': request['protocol'], 'id': request['id'], 'status': 'ok', 'result': description}
if mode == 'foreign': response['id'] = 'unrelated-request'
line = json.dumps(response) + '\n'
if mode == 'partial': line = line[:-8]
if mode == 'malformed': line = '{"not":"a response"}\n'
sys.stdout.write(line)
sys.stdout.flush()
root.write_text('response-written')
sys.stdin.read()
'''


@pytest.mark.parametrize("mode", ["complete", "partial", "foreign", "malformed"])
def test_deadline_drains_os_pipe_without_waiting_for_gui_ready_read(qapp, tmp_path, mode):
    controller = SupportChatController(auth_manager=None, settings_manager=None)
    errors = []
    controller.error_occurred.connect(lambda operation, error: errors.append(error["code"]))
    process = QProcess(controller)
    controller._process = process
    process.readyReadStandardOutput.connect(controller._read_stdout)
    marker = tmp_path / "response.ready"
    process.start(sys.executable, ["-u", "-c", _CHILD, str(marker), mode, json.dumps(protocol_description())])
    try:
        assert process.waitForStarted(3000)
        controller._start_protocol_handshake()
        request_id, = controller._pending
        assert process.waitForBytesWritten(1000)
        marker.with_suffix(".go").write_text("go", encoding="ascii")
        # Deliberately do NOT process Qt events: reproduce a GUI stall with
        # bytes in the OS pipe and the timer handled before queued readyRead.
        deadline = monotonic() + 3
        while not marker.exists() and monotonic() < deadline:
            Event().wait(.005)
        assert marker.exists()
        assert request_id in controller._pending
        controller._handle_deadline(request_id)
        assert request_id not in controller._pending
        if mode == "complete":
            assert controller._helper_ready
            assert process.state() == QProcess.ProcessState.Running
            assert not errors
        else:
            assert not controller._helper_ready
            assert errors == ["ipc_invalid_response" if mode == "malformed" else "operation_deadline_exceeded"]
            assert process.waitForFinished(1000)
    finally:
        controller.cleanup()
