"""Native Windows diagnostics must not traverse concurrently running frames."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

from utils import crash_reporting


@pytest.mark.parametrize("platform,version,requested,expected", [
    ("win32", (3, 12), True, False), ("win32", (3, 12), False, False),
    ("linux", (3, 12), True, True), ("win32", (3, 13), True, True),
    ("linux", (3, 12), False, False),
])
def test_effective_native_policy_preserves_user_preference(monkeypatch, tmp_path, platform, version, requested, expected):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    # Patch only policy inputs; changing global sys.platform breaks OS libraries.
    from types import SimpleNamespace
    actual_sys = crash_reporting.sys
    proxy = SimpleNamespace(**{key: getattr(actual_sys, key) for key in dir(actual_sys) if not key.startswith("__")})
    proxy.platform, proxy.version_info = platform, version
    monkeypatch.setattr(crash_reporting, "sys", proxy)
    enabled = []
    monkeypatch.setattr(crash_reporting.faulthandler, "enable", lambda **kwargs: enabled.append(kwargs["all_threads"]))
    monkeypatch.setattr(crash_reporting.faulthandler, "disable", lambda: None)
    settings = crash_reporting.CrashReportSettings(all_threads=requested, session_log_enabled=False)
    manager = crash_reporting.CrashReportManager(settings)
    try:
        assert manager.start()
        assert enabled == [expected]
        assert manager.settings.all_threads is requested
        assert manager._diagnostics.all_threads is requested
        payload = json.loads(manager.session_json_path.read_text("utf-8"))
        assert payload["settings"]["all_threads"] is requested
        assert payload["native_handler"]["requested_all_threads"] is requested
        assert payload["native_handler"]["all_threads"] is expected
        assert payload["native_handler"]["installed"] is True
    finally:
        manager.shutdown()


@pytest.mark.skipif(sys.platform != "win32" or sys.version_info[:2] != (3, 12), reason="Windows CPython 3.12 VEH regression")
def test_handled_com_exception_keeps_worker_snapshots_and_survives_in_child(tmp_path):
    code = textwrap.dedent('''
        import ctypes, threading
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
        from utils.crash_reporting import CrashReportManager, CrashReportSettings
        stop, ready = threading.Event(), threading.Event()
        def concurrent_frames():
            ready.set()
            while not stop.is_set():
                exec(compile('x = sum(range(30))', '<concurrent-frame>', 'exec'), {})
        worker = threading.Thread(target=concurrent_frames)
        worker.start()
        assert ready.wait(5)
        manager = CrashReportManager(CrashReportSettings(all_threads=True))
        assert manager.start()
        try:
            for _ in range(100):
                try:
                    ctypes.windll.kernel32.RaiseException(0x8001010D, 0, 0, None)
                except OSError:
                    pass
            manager.record_handled_exception('probe', RuntimeError('keep report'))
        finally:
            stop.set()
            worker.join(5)
            manager.shutdown()
        print('survived')
    ''')
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                            env=dict(os.environ, SCREPH_CONFIG_DIR=str(tmp_path)), capture_output=True,
                            timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert b"survived" in result.stdout
    report, = (tmp_path / "logs" / "crash_reports").iterdir()
    native = (report / "faulthandler.log").read_text("utf-8")
    assert "8001010d" in native
    assert "concurrent_frames" not in native
    assert "concurrent_frames" in (report / "threads.log").read_text("utf-8")
