"""Regression coverage for startup-safe platform diagnostics."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

import utils.platform_info as platform_info


def test_windows_description_never_calls_platform_platform(monkeypatch):
    monkeypatch.setattr(platform_info.sys, "platform", "win32")
    monkeypatch.setattr(
        platform_info.sys,
        "getwindowsversion",
        lambda: SimpleNamespace(major=10, minor=0, build=26200, service_pack="SP0"),
        raising=False,
    )

    def fail_if_called():
        raise AssertionError("platform.platform must not run on Windows")

    monkeypatch.setattr(platform_info.platform, "platform", fail_if_called)

    assert platform_info.platform_description() == "Windows-10.0.26200-SP0"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows WMI regression")
def test_faulthandler_platform_description_allows_local_server_startup():
    script = """
import uuid
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer
from utils.platform_info import platform_description

app = QCoreApplication.instance() or QCoreApplication([])
assert platform_description().startswith('Windows-')
name = 'screph-platform-info-' + uuid.uuid4().hex
server = QLocalServer()
server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
assert server.listen(name), server.errorString()
server.close()
QLocalServer.removeServer(name)
"""
    environment = dict(os.environ, PYTHONFAULTHANDLER="1")
    result = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", script],
        text=True,
        capture_output=True,
        env=environment,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr
