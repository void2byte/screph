"""Real Windows ConPTY sessions, without an application or model launch."""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from ide_interaction.codegen.terminal.session import ShellProfile, TerminalSession

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows ConPTY integration")


def _session(tmp_path, *, profile=None):
    pytest.importorskip("winpty")
    started = threading.Event()
    events = []
    output = []
    holder = {}

    def receive(event):
        events.append(event)
        if event.kind == "output":
            output.append(event.text)
            session = holder["session"]
            # The headless peer answers ConPTY's cursor-position query just as
            # xterm does; acknowledgements are UTF-8 bytes, including Unicode.
            if "\x1b[6n" in event.text:
                session.write("\x1b[1;1R")
            session.acknowledge(len(event.text.encode("utf-8")))
        if event.state == "running":
            started.set()

    profile = profile or ShellProfile("cmd", "cmd", shutil.which("cmd.exe"), ("/Q",))
    session = TerminalSession(tmp_path, profile, on_event=receive)
    holder["session"] = session
    session.start()
    return session, started, events, output


def _until(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError("terminal condition did not become true")


def test_interactive_input_resize_final_output_and_exit_code(tmp_path):
    session, started, events, output = _session(tmp_path)
    try:
        assert started.wait(10), events
        assert session.resize(100, 30)
        assert session.write("echo SCREPH-PTY-Привет\r")
        _until(lambda: "SCREPH-PTY-Привет" in "".join(output))
        assert session.write("echo LAST-OUTPUT & exit 7\r")
        receipt = session.wait(10)
        assert "LAST-OUTPUT" in "".join(output)
        assert receipt.protocol_result["exit_code"] == 7
        assert receipt.process_tree_cleanup == "job_terminated_and_closed"
        assert events[-1].state == "exited", (receipt.exit_code, receipt.stderr_tail, receipt.protocol_error)
        assert events[-1].exit_code == 7
        assert not session.write("echo too-late\r")
    finally:
        session.close()
        session.wait(10)


def test_close_during_start_and_repeated_close_do_not_orphan_process(tmp_path):
    session, _started, events, _output = _session(tmp_path)
    session.close()
    session.close()
    session.wait(10)
    assert session.state == "exited"
    assert not session.write("echo rejected\r")
    assert all(event.state != "running" for event in events)


def test_close_terminal_kills_background_descendant(tmp_path):
    import psutil
    import sys

    child_script = tmp_path / "owned_child.py"
    child_pid = tmp_path / "owned_child.pid"
    child_script.write_text(
        "import os, pathlib, time\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(120)\n", encoding="utf-8",
    )
    session, started, events, _output = _session(tmp_path)
    child = None
    try:
        assert started.wait(10), events
        session.write(f'start "" /b "{sys.executable}" "{child_script}"\r')
        _until(child_pid.exists)
        child = psutil.Process(int(child_pid.read_text()))
        assert child.is_running()
        before = time.monotonic()
        session.close()
        assert time.monotonic() - before < .5
        receipt = session.wait(10)
        assert receipt.process_tree_cleanup == "job_terminated_and_closed"
        child.wait(timeout=5)
    finally:
        session.close()
        session.wait(10)
        if child is not None and child.is_running():
            child.kill()
