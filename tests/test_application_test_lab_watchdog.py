"""Real thread dumps from a stalled Qt loop, isolated from pytest's handlers."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


_PROBE = '''
import faulthandler
from pathlib import Path
import sys
import time
from PySide6.QtCore import QCoreApplication, QTimer
import application_test_lab.diagnostics as diagnostics
from utils.crash_diagnostics import GuiHeartbeatWatchdog

root = Path(sys.argv[1])
mode = sys.argv[2]
app = QCoreApplication([])
# Shorten only the probe's interval, retaining production composition and dumps.
def short_watchdog(path, *, stale_seconds):
    assert stale_seconds == 5
    return GuiHeartbeatWatchdog(path, stale_seconds=.35)
diagnostics.GuiHeartbeatWatchdog = short_watchdog
owner = diagnostics.RuntimeDiagnostics(watchdog_path=root / 'gui-stall-threads.log')
owner.start()
watchdog = owner._watchdog
other = GuiHeartbeatWatchdog(root / 'foreign.log', stale_seconds=.1)
assert not other.start()
assert other.close()
assert not (root / 'foreign.log').exists()

external = (root / 'external-handler.log').open('w')
faulthandler.enable(file=external, all_threads=True)
# This global timer belongs to the probe, never to the managed watchdog.
faulthandler.dump_traceback_later(.55, file=external)

def stall_gui():
    secret_local = 'LOCAL_PAYLOAD_MUST_NOT_BE_CAPTURED'
    time.sleep(.85)

def verify_closed():
    assert watchdog._stream.closed
    assert not watchdog._thread.is_alive()

if mode == 'stale':
    QTimer.singleShot(150, stall_gui)
    QTimer.singleShot(1100, app.quit)
elif mode == 'healthy':
    QTimer.singleShot(1100, app.quit)
elif mode == 'closed':
    QTimer.singleShot(150, owner.close)
    QTimer.singleShot(250, verify_closed)
    QTimer.singleShot(1100, app.quit)
else:
    raise AssertionError(mode)

app.aboutToQuit.connect(owner.close)
app.exec()
verify_closed()
assert faulthandler.is_enabled()
faulthandler.cancel_dump_traceback_later()
faulthandler.disable()
external.close()
assert 'Thread' in (root / 'external-handler.log').read_text()
# Closing releases only our ownership and leaves the file descriptor reusable.
successor = GuiHeartbeatWatchdog(root / 'successor.log', stale_seconds=.35)
assert successor.start()
assert successor.close()
assert successor._stream.closed
'''


@pytest.mark.parametrize("mode", ["stale", "healthy", "closed"])
def test_managed_gui_watchdog_stall_heartbeat_shutdown_and_foreign_owner(tmp_path, mode):
    probe = tmp_path / "gui_probe.py"
    probe.write_text(_PROBE, encoding="utf-8")
    repository = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(probe), str(tmp_path), mode], cwd=repository,
        env={**os.environ, "PYTHONPATH": str(repository), "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    output = (tmp_path / "gui-stall-threads.log").read_text(encoding="utf-8")
    if mode == "stale":
        assert output.count("Managed Test Lab GUI heartbeat stale") == 1
        assert "stall_gui" in output and "_watch" in output
        assert "LOCAL_PAYLOAD_MUST_NOT_BE_CAPTURED" not in output
    else:
        assert output == ""


def test_runtime_diagnostics_without_managed_path_does_not_start_watchdog(monkeypatch, qapp):
    from application_test_lab.diagnostics import RuntimeDiagnostics

    monkeypatch.setattr("application_test_lab.diagnostics.GuiHeartbeatWatchdog",
                        lambda *_: pytest.fail("Unmanaged diagnostics started a watchdog"))
    owner = RuntimeDiagnostics()
    try:
        owner.start()
        assert owner._watchdog is None
    finally:
        owner.close()
