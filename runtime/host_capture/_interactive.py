"""Start a fixed interactive worker as the signed-in user, without credentials or a trigger."""

from __future__ import annotations

import base64
from contextlib import ExitStack, contextmanager
import ctypes
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

from .protocol import CaptureError, require


def _literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def _task(script):
    command = base64.b64encode(("$ErrorActionPreference='Stop'\n" + script).encode("utf-16le")).decode("ascii")
    try:
        job = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise CaptureError("capture.console_deadline") from None
    except OSError:
        raise CaptureError("capture.console_task") from None
    require(job.returncode == 0, "console_task")


def _name(ticket):
    return r"\\.\pipe\ScrephCapture-" + ticket


def _peer(connection, function):
    pid = ctypes.c_uint()
    success = function(ctypes.c_void_p(connection.fileno()), ctypes.byref(pid))
    require(success and pid.value, "console_peer")
    return pid.value


def require_console(pid):
    session = ctypes.c_uint()
    kernel = ctypes.windll.kernel32
    require(kernel.ProcessIdToSessionId(pid, ctypes.byref(session)) and session.value
            and session.value == kernel.WTSGetActiveConsoleSessionId(), "console_required")


@contextmanager
def worker_connection(ticket, relay_pid):
    # Create the private pipe at the interactive user's normal privilege level.
    # Accept only the process that requested this worker, before reading any assignment.
    with Listener(_name(ticket), family="AF_PIPE") as listener, _accept(listener) as peer:
        require(_peer(peer, ctypes.windll.kernel32.GetNamedPipeClientProcessId) == relay_pid, "console_peer")
        yield peer


def _connect(ticket, *, child=None, deadline=None):
    if deadline is None:
        deadline = monotonic() + 30
    while monotonic() < deadline:
        require(child is None or child.poll() is None, "console_child_exited")
        try:
            return Client(_name(ticket), family="AF_PIPE")
        except FileNotFoundError:
            sleep(.1)
        except OSError:
            raise CaptureError("capture.console_peer") from None
    raise CaptureError("capture.console_deadline")


def _accept(listener):
    pending = Queue(maxsize=1)

    def wait():
        try:
            pending.put(listener.accept())
        except OSError:
            pending.put(None)

    Thread(target=wait, daemon=True).start()
    try:
        peer = pending.get(timeout=20)
    except Empty:
        raise CaptureError("capture.console_deadline") from None
    require(peer is not None, "console_peer")
    return peer


@contextmanager
def relay_connection(ticket):
    with _connect(ticket) as peer:
        require_console(_peer(peer, ctypes.windll.kernel32.GetNamedPipeServerProcessId))
        yield peer


def _desktop_context(security, token):
    def info(key):
        return security.GetTokenInformation(token, key)

    return (info(security.TokenUser)[0], info(security.TokenSessionId),
            info(security.TokenStatistics)["AuthenticationId"], info(security.TokenElevationType),
            info(security.TokenIntegrityLevel)[0], frozenset(info(security.TokenPrivileges)))


def _require_desktop_token(security, token, *, shell_context):
    """Reject explicit elevation, even when the account name and session match."""
    mode = security.GetTokenInformation(token, security.TokenElevationType)
    require(mode in (security.TokenElevationTypeDefault, security.TokenElevationTypeLimited), "console_elevated")
    if security.GetTokenInformation(token, security.TokenElevation):
        # A desktop with UAC disabled has just one token. Only accept its actual
        # unsplit console context, never a service account or a separately elevated task.
        require(mode == security.TokenElevationTypeDefault and _desktop_context(security, token) == shell_context(),
                "console_elevated")


def _shell_context():
    from ctypes import wintypes
    import winreg
    import win32api
    import win32con
    import win32process
    import win32security

    policy = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, policy) as key:
        require(winreg.QueryValueEx(key, "EnableLUA") == (0, winreg.REG_DWORD), "console_elevated")
    get_shell = ctypes.windll.user32.GetShellWindow
    get_shell.restype = wintypes.HWND
    hwnd = get_shell()
    require(hwnd, "console_required")
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    require_console(pid)
    process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            require(get_shell() == hwnd and win32process.GetWindowThreadProcessId(hwnd)[1] == pid,
                    "console_required")
            return _desktop_context(win32security, token)
        finally:
            token.Close()
    finally:
        process.Close()


def _require_normal_console():
    import win32api
    import win32con
    import win32security

    require_console(os.getpid())
    try:
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            _require_desktop_token(win32security, token, shell_context=_shell_context)
        finally:
            token.Close()
    except (OSError, win32api.error):
        raise CaptureError("capture.console_identity") from None


@contextmanager
def resident_window(*, deadline, environment=None):
    """The paired owner can launch one fixed child in its existing desktop context."""
    _require_normal_console()
    root = Path(__file__).resolve().parents[2]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    require(pythonw.is_file() and pythonw.resolve() == pythonw, "missing_console_python")
    ticket = uuid4().hex
    args = [str(pythonw), "-E", "-s", "-B", "-m", "runtime.host_execution.window_console",
            "worker", "--ticket", ticket, "--relay-pid", str(os.getpid())]
    require(monotonic() < deadline, "console_deadline")
    options = {} if environment is None else {"env": {**os.environ, **environment}}
    child = subprocess.Popen(args, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                             **options)
    handed_off = False
    try:
        with _connect(ticket, child=child, deadline=deadline) as pipe:
            pid = _peer(pipe, ctypes.windll.kernel32.GetNamedPipeServerProcessId)
            require(pid == child.pid and child.poll() is None, "console_peer")
            require_console(pid)
            require(monotonic() < deadline, "console_deadline")
            handed_off = True
            yield pipe
    finally:
        # A child which never received the private pipe cannot have acquired a
        # device. After handoff use normal pipe closure and independent revocation.
        failed = sys.exc_info()[0] is not None
        if not handed_off and child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            if not failed:
                raise CaptureError("capture.console_cleanup") from None


@contextmanager
def interactive_capture(*, endpoint="capture"):
    """The job receives no target or image data on its command line. Remove it before handing off."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    require(pythonw.is_file(), "missing_console_python")
    root = Path(__file__).resolve().parents[2]
    ticket = uuid4().hex
    entries = {
        "capture": ("Screph-Capture-", "runtime.host_capture.console"),
        "practice": ("Screph-Practice-", "runtime.host_execution.console"),
        "window": ("Screph-Window-", "runtime.host_execution.window_console"),
    }
    require(endpoint in entries, "invalid_endpoint")
    prefix, module = entries[endpoint]
    task_name = prefix + ticket
    args = f"-B -m {module} worker --ticket {ticket} --relay-pid {os.getpid()}"
    # The ScheduledTasks cmdlets load the CIM provider twice per opening. On a busy
    # guest that alone can exceed the launch deadline. Keep the bounded helper but
    # use Task Scheduler's local automation API for both creation and cleanup.
    task = f"""
$service = New-Object -ComObject 'Schedule.Service'
$service.Connect()
$folder = $service.GetFolder('\\')
$name = {_literal(task_name)}
$program = {_literal(pythonw)}
$arguments = {_literal(args)}
$directory = {_literal(root)}
"""
    with ExitStack() as stack:
        try:
            _task(task + """
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$definition = $service.NewTask(0)
$definition.Principal.UserId = $user
$definition.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
$definition.Principal.RunLevel = 0   # TASK_RUNLEVEL_LUA
$definition.Settings.ExecutionTimeLimit = 'PT10M'
$definition.Settings.DisallowStartIfOnBatteries = $false
$definition.Settings.StopIfGoingOnBatteries = $false
$action = $definition.Actions.Create(0)
$action.Path = $program
$action.Arguments = $arguments
$action.WorkingDirectory = $directory
# TASK_CREATE only. Never replace an existing task.
$registered = $folder.RegisterTaskDefinition($name, $definition, 2, $user, $null, 3)
$null = $registered.Run($null)
""")
            peer = stack.enter_context(relay_connection(ticket))
        finally:
            _task(task + """
$actions = $folder.GetTask($name).Definition.Actions
if ($actions.Count -ne 1) { throw 'Unexpected task' }
$a = $actions.Item(1)
if ($a.Path -ne $program -or $a.Arguments -cne $arguments -or $a.WorkingDirectory -ne $directory) {
    throw 'Task changed'
}
$folder.DeleteTask($name, 0)
""")
        yield peer
