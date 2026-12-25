"""The person's stop of all agents in a file of the test."""
import threading

import pytest

from runtime.agent_hosts import general_stop
from ui_common import agents_stop


def written():
    """The file work of the stop is over."""
    for thread in threading.enumerate():
        if thread.name == "agents-stop":
            thread.join(60)
            assert not thread.is_alive()


@pytest.fixture(autouse=True)
def stop(tmp_path, monkeypatch):
    stop = general_stop.GeneralStop(tmp_path / "agents_stopped.txt")
    monkeypatch.setattr(general_stop, "_shared", stop)
    monkeypatch.setattr(agents_stop, "_port", None)
    yield stop
    if agents_stop._port is not None:
        agents_stop._port._timer.stop()
    written()
