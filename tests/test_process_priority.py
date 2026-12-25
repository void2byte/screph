"""Priority class of a process: the server raises its own and its worker's by process id."""
import subprocess
import sys

import pytest

from utils import process_priority


def test_priority_of_another_process_is_read_and_set_by_its_id():
    if sys.platform != "win32":
        assert process_priority.process_priority() == process_priority.UNSUPPORTED
        assert not process_priority.set_process_priority(process_priority.ABOVE_NORMAL)
        return
    assert process_priority.process_priority() in ("idle", "below_normal", "normal", "above_normal", "high")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert process_priority.set_process_priority(process_priority.ABOVE_NORMAL, child.pid)
        assert process_priority.process_priority(child.pid) == "above_normal"
        assert process_priority.set_process_priority(process_priority.NORMAL, child.pid)
        assert process_priority.process_priority(child.pid) == "normal"
    finally:
        child.kill()
        child.wait(10)


def test_unknown_names_and_absent_processes_are_refused():
    with pytest.raises(ValueError):
        process_priority.set_process_priority("realtime")
    if sys.platform == "win32":
        assert process_priority.process_priority(4_000_000) == "unknown"
        assert not process_priority.set_process_priority(process_priority.NORMAL, 4_000_000)
