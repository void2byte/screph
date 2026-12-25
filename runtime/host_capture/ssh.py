"""Host-owned Windows capture route over an existing trusted OpenSSH profile."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import re
from screph_client.contracts import lan_address

from .channels import ZenohChannel
from .protocol import number, require
from .session import HostCaptureSession


def _identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}", value),
            "invalid_target")
    return value


def _location(value):
    # The remote Windows OpenSSH default shell is cmd.exe. Only literal drive paths are accepted.
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z]:[\\/][A-Za-z0-9._ /\\-]+", value),
            "invalid_location")
    path = PureWindowsPath(value)
    require(path.name and all(not p.endswith((".", " ")) and not p.startswith(" ") for p in path.parts[1:]),
            "invalid_location")
    return f'"{path}"'


@dataclass(frozen=True, slots=True)
class WindowsSshTarget:
    """Trusted local configuration. No part of this route is supplied by a frame or an agent request."""

    profile: str
    config: Path
    root: str
    python: str
    driver: str
    zenoh: dict

    def endpoint(self, lane="frames"):
        fields = self.zenoh
        require(isinstance(fields, dict) and set(fields) == {"host", "ports"}, "invalid_endpoint")
        host, ports = lan_address(fields["host"]), fields["ports"]
        require(isinstance(ports, dict) and set(ports) in ({"frames"}, {"frames", "commands", "control"})
                and lane in ports and all(number(p, 1024, 65535) for p in ports.values())
                and len(set(ports.values())) == len(ports), "invalid_endpoint")
        return host, ports[lane]

    def command(self, slot, pid, *, hwnd=None, encoding="raw"):
        self.endpoint()
        _identifier(slot)
        require(number(pid, 1, 2**32 - 1) and (hwnd is None or number(hwnd, 1, 2**64 - 1)), "window_selector")
        require(encoding in ("raw", "zstd"), "invalid_target")
        endpoint = (f"runtime.host_capture.console relay --node {self.profile} --slot {slot}"
                    f" --pid {pid} --driver {self.driver} --encoding {encoding}")
        if hwnd is not None:
            endpoint += f" --hwnd {hwnd}"
        return self._command(endpoint)

    def _command(self, endpoint):
        _identifier(self.profile)
        require(self.driver in ("hardware", "warp"), "invalid_target")
        root, python = _location(self.root), _location(self.python)
        require(PureWindowsPath(self.python).name.lower() == "python.exe", "invalid_location")
        command = f"cd /d {root} && {python} -B -u -m {endpoint}"
        return ["ssh", "-T", "-F", str(self.config.resolve(strict=True)), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=8",
                "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2", self.profile, command]

    def open(self, slot, pid, *, hwnd=None, encoding="zstd", timeout=90):
        command = self.command(slot, pid, hwnd=hwnd, encoding=encoding)
        return HostCaptureSession(ZenohChannel(command, endpoint=self.endpoint()), node=self.profile, slot=slot,
                                  kind="window", encoding=encoding, timeout=timeout)
