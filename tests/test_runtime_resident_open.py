"""The resident owner launches only its fixed child, within the opening budget."""

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from runtime.host_capture import _interactive as worker, console
from runtime.host_capture.protocol import VERSION, CaptureError, message, parse
from runtime.host_execution import bridge
from runtime.host_execution.protocol import invoke


@pytest.mark.parametrize("failure", ["wrong_pid", "expired", "elevated", "early_exit", None])
def test_direct_worker_needs_the_expected_unelevated_process_before_handoff(tmp_path, monkeypatch, failure):
    executable = tmp_path / "pythonw.exe"
    executable.touch()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    events = []
    time = [2.]
    monkeypatch.setattr(worker, "monotonic", lambda: time[0])
    monkeypatch.setattr(worker.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(worker.ctypes, "windll", SimpleNamespace(
        kernel32=SimpleNamespace(GetNamedPipeServerProcessId=object())), raising=False)
    monkeypatch.setattr(worker, "_peer", lambda *args: 21 if failure == "wrong_pid" else 22)
    monkeypatch.setattr(worker, "require_console", lambda pid: events.append(("console", pid)))
    monkeypatch.setattr(worker, "_task", lambda *args: pytest.fail("scheduled task used"))

    def check():
        if failure == "elevated":
            raise CaptureError("capture.console_elevated")

    def launch(args, **opts):
        assert args[:7] == [str(executable), "-E", "-s", "-B", "-m",
                            "runtime.host_execution.window_console", "worker"]
        assert args[7] == "--ticket" and len(args[8]) == 32 and args[9:] == ["--relay-pid", str(os.getpid())]
        assert opts["cwd"] == Path(worker.__file__).resolve().parents[2] and not opts.get("shell")
        assert opts["creationflags"] == 0x08000000
        events.append("launch")
        return SimpleNamespace(pid=22, poll=lambda: 1 if failure == "early_exit" else None,
                               wait=lambda timeout: events.append("wait"), terminate=lambda: events.append("kill"))

    @contextmanager
    def connect(ticket, *, child, deadline):
        assert deadline == 12. and child.pid == 22
        if failure == "expired":
            time[0] = 12.
        try:
            yield "pipe"
        finally:
            events.append("closed")

    monkeypatch.setattr(worker, "_require_normal_console", check)
    monkeypatch.setattr(worker.subprocess, "Popen", launch)
    monkeypatch.setattr(worker, "_connect", connect)
    if failure:
        with pytest.raises(CaptureError):
            with worker.resident_window(deadline=12.):
                pytest.fail("unexpected assignment")
        assert ("launch" in events) == (failure != "elevated")
        assert ("kill" in events) == (failure in ("expired", "wrong_pid"))
    else:
        with worker.resident_window(deadline=12.) as pipe:
            assert pipe == "pipe"
        assert events == ["launch", ("console", 22), "closed", "wait"]


def test_resident_open_only_spends_the_remaining_budget_and_never_switches_to_a_task(monkeypatch):
    now = [1.]
    polls = []
    sent = []
    monkeypatch.setattr(console, "monotonic", lambda: now[0])
    monkeypatch.setattr(console, "interactive_capture", lambda **kw: pytest.fail("unexpected task"))

    @contextmanager
    def resident(*, deadline):
        assert deadline == 110.
        now[0] = 31.
        yield SimpleNamespace(send_bytes=sent.append, poll=lambda wait: polls.append(wait) or False)

    monkeypatch.setattr(console, "resident_window", resident)
    with ExitStack() as stack:
        handle = bridge.relay(stack, "frames", "window", lambda fields: fields,
                              contact=bridge.WorkerContact(), resident=True)
        channel = SimpleNamespace(exchange=lambda body, *args: handle(body))
        assert invoke(channel, "prepare", run="fixed") == "ready"
        assert not polls and not sent
        request = message(dict(version=VERSION, request_id="q", binding="", op="open", timeout_ms=110000))
        result, payload = parse(handle(request))
        assert not payload and result["reason"] == "capture.console_deadline" and result["request_id"] == "q"
        assert polls == [79.] and sent == [message(dict(run="fixed", open_until_ms=110000)), request]
        with pytest.raises(CaptureError, match="invalid_endpoint"):
            console.relay(stack, {}, endpoint="practice", resident=True)


@pytest.mark.parametrize("change", ["account", "session", "logon", "integrity", "rights", "full", None])
def test_unsplit_high_token_must_match_the_active_shell(change):
    context = dict(account="operator", session=1, logon=100, mode=1, integrity="high", rights=((2, 1),))
    shell = {**context, "logon": {"AuthenticationId": 100}}
    owner = dict(shell)
    if change == "full":
        owner["mode"] = 2
    elif change == "logon":
        owner["logon"] = {"AuthenticationId": 101}
    elif change == "rights":
        owner["rights"] = ((2, 1), (3, 1))
    elif change:
        owner[change] = "different"
    security = SimpleNamespace(
        TokenElevationTypeDefault=1, TokenElevationTypeLimited=3, TokenUser="account", TokenSessionId="session",
        TokenElevationType="mode", TokenElevation="elev", TokenStatistics="logon", TokenIntegrityLevel="integrity",
        TokenPrivileges="rights", GetTokenInformation=lambda row, key: row[key])
    for row in (owner, shell):
        row.update(account=(row["account"],), integrity=(row["integrity"],), elev=True)

    def desktop():
        assert change != "full"
        return worker._desktop_context(security, shell)

    if change:
        with pytest.raises(CaptureError, match="console_elevated"):
            worker._require_desktop_token(security, owner, shell_context=desktop)
    else:
        worker._require_desktop_token(security, owner, shell_context=desktop)
        owner.update(mode=3, elev=False)
        worker._require_desktop_token(security, owner, shell_context=lambda: pytest.fail("unnecessary shell check"))


@pytest.mark.parametrize(("delay", "expected"), [(14, None), (21, "deadline"), (26, "deadline"), (0, "bad_id")])
def test_watchdog_start_uses_remaining_opening_budget_only(monkeypatch, delay, expected):
    from runtime.host_execution import release_observer
    from runtime.host_execution.protocol import Refused

    now = [80.]
    monkeypatch.setattr(release_observer, "monotonic", lambda: now[0])

    def wait(seconds):
        assert seconds == 21
        now[0] += delay
        return delay <= seconds

    pipe = SimpleNamespace(poll=wait, recv_bytes=lambda limit: b"bad" if not delay else b"f" * limit)
    if expected:
        code = "release_guard_deadline" if expected == "deadline" else "release_guard_unavailable"
        with pytest.raises(Refused, match=code):
            release_observer._ready_collection(pipe, 101.)
    else:
        assert release_observer._ready_collection(pipe, 101.) == "f" * 64
