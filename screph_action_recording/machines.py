"""How to reach the machine that is recorded. Any command with a byte stream will do."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

_HOST = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}@)?[A-Za-z0-9][A-Za-z0-9._:-]{0,252}\Z")
# The remote command ends with this code when the recording modules are not on the machine yet.
NOT_DEPLOYED = 97


class MachineError(RuntimeError):
    """The machine cannot be reached or prepared."""

    code = "machine_unavailable"


class LocalMachine:
    """This machine. The recorder still runs in a process of its own."""

    kind = "local"
    name = "local"

    def command(self) -> list[str]:
        return program("node")

    def environment(self) -> dict | None:
        root = str(Path(__file__).resolve().parents[1])
        paths = [root, *filter(None, [os.environ.get("PYTHONPATH")])]
        return {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}

    def prepare(self) -> None:
        """Nothing to put on this machine."""

    def describe(self) -> dict:
        return {"kind": self.kind, "name": self.name}


class CommandMachine(LocalMachine):
    """A machine behind any command whose standard streams reach the recording node there.

    The command must start ``python -m screph_action_recording.node`` on the recorded machine, for
    example through another remote shell or a virtual machine tool.
    """

    kind = "command"

    def __init__(self, command, *, name: str = ""):
        self._command = [str(part) for part in command]
        if not self._command:
            raise ValueError("A connection command is required")
        self.name = name or Path(self._command[0]).stem

    def command(self) -> list[str]:
        return list(self._command)

    def environment(self) -> dict | None:
        return None


class SshMachine:
    """A Windows machine reached through the OpenSSH client and an address or alias from its config.

    The login must work without a question: a key and a known host. The recording modules are copied
    into ``%LOCALAPPDATA%\\Screph\\ActionRecording`` of that user on the first use of a version.
    ``python`` is an interpreter there with numpy; by default an installed Screph window node or the
    Python launcher is used.
    """

    kind = "ssh"

    def __init__(self, host: str, *, python: str | None = None, config: str | Path | None = None):
        if not _HOST.match(host):
            raise ValueError(f"Invalid SSH address: {host!r}")
        if python is not None and re.search(r'["%&|<>^\r\n]', python):
            raise ValueError("Invalid path of the remote Python")
        self.name = host
        self.python = python
        self.config = Path(config) if config else None

    def ssh(self, remote_command: str) -> list[str]:
        config = ["-F", str(self.config)] if self.config else []
        return ["ssh", "-T", *config, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3",
                "-o", "ClearAllForwardings=yes", self.name, remote_command]

    def command(self) -> list[str]:
        from .deploy import bundle

        folder = remote_folder(bundle().version)
        return self.ssh(f'if exist "{folder}\\ready" (cd /d "{folder}" && .\\python.exe -B -u -m '
                        f'screph_action_recording.node) else (exit {NOT_DEPLOYED})')

    def environment(self) -> dict | None:
        return None

    def prepare(self, timeout: float = 180.0) -> dict:
        """Put the recording modules on the machine. Installed programs there are not touched."""
        from .deploy import bundle, install_script

        node = r"%LOCALAPPDATA%\Screph\WindowRuntime\native\node\python.exe"
        run = (f'"{self.python}" -' if self.python
               else f'if exist "{node}" ("{node}" -) else (py -3 -)')
        try:
            # The leading command keeps cmd from stripping the quotes of the first path.
            done = run_hidden(self.ssh("cd . && " + run if self.python else run),
                              input=install_script(bundle()), timeout=timeout)
        except subprocess.TimeoutExpired:
            raise MachineError(f"{self.name} did not finish the preparation in time") from None
        except OSError as exc:
            raise MachineError(f"The ssh command is not available: {exc}") from None
        if done.returncode:
            raise MachineError(f"Preparing {self.name} failed: " + _tail(done.stderr or done.stdout))
        return {"prepared": True}

    def describe(self) -> dict:
        return {"kind": self.kind, "name": self.name}


def program(name: str, *, windowless: bool = False) -> list[str]:
    """The command of a process of this package. A packaged Screph has no interpreter: it starts itself."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, f"--internal-action-recording-{name}"]
    python = Path(sys.executable)
    if windowless and os.name == "nt" and python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")
    return [str(python), "-B", "-u", "-m", f"screph_action_recording.{name}"]


def split_command(text: str) -> list[str]:
    """The arguments of a command line, by the rules of the system it runs on."""
    if os.name != "nt":
        return shlex.split(text)
    if not text.strip():
        return []
    shell, kernel = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    shell.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    shell.CommandLineToArgvW.argtypes = ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    count = ctypes.c_int()
    parts = shell.CommandLineToArgvW(text.strip(), ctypes.byref(count))
    try:
        return [parts[index] for index in range(count.value)]
    finally:
        kernel.LocalFree(parts)


def remote_folder(version: str) -> str:
    return rf"%LOCALAPPDATA%\Screph\ActionRecording\{version}"


def run_hidden(command, **options) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, creationflags=no_window(), **options)


def no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _tail(output: bytes, size: int = 600) -> str:
    return output.decode("utf-8", "replace").strip()[-size:] or "no message"


def machine_from(description) -> LocalMachine | SshMachine | CommandMachine:
    """A machine from its saved description, as the command line and Screph store it."""
    if description is None or not isinstance(description, dict):
        return description or LocalMachine()
    kind = description.get("kind", "local")
    if kind == "local":
        return LocalMachine()
    if kind == "ssh":
        return SshMachine(description["name"], python=description.get("python"), config=description.get("config"))
    if kind == "command":
        return CommandMachine(description["command"], name=description.get("name", ""))
    raise ValueError(f"Unknown kind of machine: {kind}")


def known_ssh_hosts(config: str | Path | None = None) -> list[str]:
    """Aliases of the user's SSH configuration. Only the names are read out."""
    path = Path(config) if config else Path.home() / ".ssh" / "config"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    names = []
    for line in lines:
        words = line.split("#")[0].replace("=", " ").split()
        if len(words) > 1 and words[0].lower() == "host":
            names.extend(word for word in words[1:] if not re.search(r"[*?!]", word) and word not in names)
    return names
