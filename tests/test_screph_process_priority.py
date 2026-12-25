"""Runtime entry points outrank ordinary applications, whatever Task Scheduler gave them."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
NORMAL, HIGH, ABOVE_NORMAL, BELOW_NORMAL = 0x20, 0x80, 0x8000, 0x4000
READ = ('import ctypes; k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = ctypes.c_void_p; '
        'k.GetPriorityClass.argtypes = [ctypes.c_void_p]; print(k.GetPriorityClass(k.GetCurrentProcess()))')

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows priority classes")


def _class_after(code, started):
    # The venv launcher starts the interpreter as another process, which drops the class.
    python = getattr(sys, "_base_executable", sys.executable)
    out = subprocess.run([python, "-c", code + "\n" + READ], cwd=ROOT, creationflags=started,
                         capture_output=True, text=True, timeout=60,
                         env=dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p)))
    assert out.returncode == 0, out.stderr
    return int(out.stdout.split()[-1])


@pytest.mark.parametrize(("started", "expected"),
                         [(BELOW_NORMAL, ABOVE_NORMAL), (NORMAL, ABOVE_NORMAL), (HIGH, HIGH)])
def test_raises_only_a_lower_class(started, expected):
    code = "from screph_process.platform_support import raise_process_priority as r; r()"
    assert _class_after(code, started) == expected


@pytest.mark.parametrize("entry", [
    "from runtime.host_execution.window_service import serve\ntry: serve('missing', 'control')\nexcept BaseException: pass",
    "import sys; from runtime.host_execution import bridge\nsys.argv = ['x', 'worker', '--ticket', '?', '--relay-pid', '1']\n"
    "try: bridge.main('window', None, None)\nexcept BaseException: pass",
])
def test_node_entry_points_raise_themselves(entry):
    assert _class_after(entry, BELOW_NORMAL) == ABOVE_NORMAL
