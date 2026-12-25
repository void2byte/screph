"""Start a fixed worker on the desktop of the signed-in user and talk to it privately.

A process started by a service, for example by an SSH server, lives in a session without windows,
screen or input devices. The worker is started there by a one-shot scheduled task of the same user:
without credentials, without elevation and without a trigger. The task is removed at once. The two
processes find each other by a random pipe name and check each other's process identity before
anything is exchanged.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import ctypes
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

_TICKET = re.compile(r"[0-9a-f]{32}\Z")
_TIME_LIMIT = re.compile(r"P(?:\d+D)?(?:T(?:\d+H)?(?:\d+M)?(?:\d+S)?)?\Z")
# The arguments of the task are written into its command line.
_ARGUMENT = re.compile(r"[A-Za-z0-9._:\\/=-]+\Z")


class InteractiveWorkerError(RuntimeError):
    """A stable ``code``. Diagnostics of another process never travel in it."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def require(condition, code: str) -> None:
    if not condition:
        raise InteractiveWorkerError(code)


def _pipe_name(ticket: str) -> str:
    require(isinstance(ticket, str) and _TICKET.match(ticket), "invalid_ticket")
    return r"\\.\pipe\ScrephWorker-" + ticket


def _peer(connection, function) -> int:
    pid = ctypes.c_uint()
    known = function(ctypes.c_void_p(connection.fileno()), ctypes.byref(pid))
    require(known and pid.value, "console_peer")
    return pid.value


def is_console(pid: int) -> bool:
    """Whether the process runs in the session shown on the physical screen."""
    session = ctypes.c_uint()
    kernel = ctypes.windll.kernel32
    return bool(kernel.ProcessIdToSessionId(pid, ctypes.byref(session)) and session.value
                and session.value == kernel.WTSGetActiveConsoleSessionId())


def require_console(pid: int) -> None:
    require(is_console(pid), "console_required")


# The worker side


@contextmanager
def worker_connection(ticket: str, relay_pid: int, *, timeout: float = 20.0):
    """The private pipe of the worker. Only the process that asked for the worker is let in."""
    with Listener(_pipe_name(ticket), family="AF_PIPE") as listener, _accept(listener, timeout) as peer:
        require(_peer(peer, ctypes.windll.kernel32.GetNamedPipeClientProcessId) == relay_pid, "console_peer")
        yield peer


def _accept(listener, timeout: float):
    pending = Queue(maxsize=1)

    def wait():
        try:
            pending.put(listener.accept())
        except OSError:
            pending.put(None)

    Thread(target=wait, daemon=True).start()
    try:
        peer = pending.get(timeout=timeout)
    except Empty:
        raise InteractiveWorkerError("console_deadline") from None
    require(peer is not None, "console_peer")
    return peer


# The side that needs the worker


def _connect(ticket: str, deadline: float, helper: subprocess.Popen):
    while monotonic() < deadline:
        require(helper.poll() in (None, 0), "console_task")
        try:
            return Client(_pipe_name(ticket), family="AF_PIPE")
        except FileNotFoundError:
            sleep(0.05)
        except OSError:
            raise InteractiveWorkerError("console_peer") from None
    raise InteractiveWorkerError("console_deadline")


@contextmanager
def interactive_worker(arguments, *, name: str, directory: Path, time_limit: str = "PT10M",
                       executable: Path | None = None, timeout: float = 40.0):
    """Run ``pythonw arguments --ticket T --relay-pid P`` on the desktop and yield its connection.

    ``arguments`` must not contain data of a request: they are visible in the task and the process
    list. Everything else goes through the connection. ``time_limit`` is an ISO 8601 duration after
    which the system ends a forgotten worker.
    """
    executable = executable or Path(sys.executable).with_name("pythonw.exe")
    require(executable.is_file(), "missing_console_python")
    require(_TIME_LIMIT.match(time_limit), "invalid_time_limit")
    require(all(_ARGUMENT.match(str(part)) for part in (name, *arguments)), "invalid_argument")
    ticket = uuid4().hex
    line = " ".join((*map(str, arguments), "--ticket", ticket, "--relay-pid", str(os.getpid())))
    deadline = monotonic() + timeout
    with _task(name, ticket, executable, line, directory, time_limit) as helper:
        with _connect(ticket, deadline, helper) as peer:
            require_console(_peer(peer, ctypes.windll.kernel32.GetNamedPipeServerProcessId))
            yield peer


@contextmanager
def _task(name, ticket, executable, arguments, directory, time_limit):
    """The task exists only until its process runs. One helper creates, starts and removes it."""
    helper = _powershell(_TASK_SCRIPT.format(
        name=_literal(name + ticket), program=_literal(executable), arguments=_literal(arguments),
        directory=_literal(directory), limit=_literal(time_limit), pipe=_literal(_pipe_name(ticket))))
    try:
        yield helper
    finally:
        try:
            helper.wait(timeout=30)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait()
        if helper.returncode and sys.exc_info()[0] is None:
            raise InteractiveWorkerError("console_task")


def _literal(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _powershell(script: str) -> subprocess.Popen:
    command = base64.b64encode(("$ErrorActionPreference='Stop'\n" + script).encode("utf-16le")).decode("ascii")
    try:
        return subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        raise InteractiveWorkerError("console_task") from None


# The ScheduledTasks cmdlets load the CIM provider twice; the automation API of the scheduler does not.
_TASK_SCRIPT = r"""
$service = New-Object -ComObject 'Schedule.Service'
$service.Connect()
$folder = $service.GetFolder('\')
$name = {name}
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$definition = $service.NewTask(0)
$definition.Principal.UserId = $user
$definition.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
$definition.Principal.RunLevel = 0   # TASK_RUNLEVEL_LUA
$definition.Settings.ExecutionTimeLimit = {limit}
$definition.Settings.DisallowStartIfOnBatteries = $false
$definition.Settings.StopIfGoingOnBatteries = $false
$action = $definition.Actions.Create(0)
$action.Path = {program}
$action.Arguments = {arguments}
$action.WorkingDirectory = {directory}
$task = $folder.RegisterTaskDefinition($name, $definition, 2, $user, $null, 3)  # TASK_CREATE only
try {{
    $running = $task.Run($null)
    $deadline = (Get-Date).AddSeconds(30)
    # The worker opens its pipe first. Only list the names: a check of the file would connect to it.
    while ((Get-Date) -lt $deadline) {{
        try {{ if ([IO.Directory]::GetFiles('\\.\pipe\') -contains {pipe}) {{ break }} }}
        catch {{ $running.Refresh(); if ($running.State -eq 4) {{ Start-Sleep -Seconds 5; break }} }}
        Start-Sleep -Milliseconds 100
    }}
}} finally {{
    $folder.DeleteTask($name, 0)
}}
"""
