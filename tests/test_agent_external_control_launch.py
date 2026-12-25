"""Exact directory and executable contracts for application launch."""
import json
import sys

import pytest

from ai_agent.external import control


@pytest.mark.parametrize("packaged", [False, True])
def test_launch_uses_exact_new_control_dir_and_hidden_process(tmp_path, monkeypatch, packaged):
    import utils.runtime_detection
    monkeypatch.setattr(utils.runtime_detection, "is_packaged_runtime", lambda **_: packaged)
    commands = []
    directory = tmp_path / "exact"
    def spawn(command, **kwargs):
        commands.append((command, kwargs))
        (directory / "application.json").write_text(json.dumps({"instance_id": "this-instance"}), encoding="utf-8")
        return type("Process", (), {"poll": lambda self: None})()
    monkeypatch.setattr(control.subprocess, "Popen", spawn)
    class Client:
        def __init__(self, descriptor, **_):
            assert descriptor == directory / "connection.json"
        def tool(self, name):
            assert name == "screph_app_status"
            return {"content": [{"text": json.dumps({"instance_id": "this-instance", "status": "ready"})}]}
    monkeypatch.setattr(control, "ScrephClient", Client)
    result = control.launch(tmp_path / "profile", directory)
    assert result["instance_id"] == "this-instance"
    command, kwargs = commands[0]
    assert command[0] == sys.executable
    assert ("main.py" in command[1]) is not packaged
    assert command[command.index("--agent-control-dir") + 1] == str(directory)
    assert "--agent-name" not in command
    assert kwargs["creationflags"] == getattr(control.subprocess, "CREATE_NO_WINDOW", 0)
    with pytest.raises(ValueError, match="new exact path"):
        control.launch(tmp_path / "profile", directory)
    assert len(commands) == 1


def test_launch_passes_the_agent_chat_name_for_window_titles(tmp_path, monkeypatch):
    commands = []

    def spawn(command, **_kwargs):
        commands.append(command)
        return type("Process", (), {"poll": lambda self: 1})()

    monkeypatch.setattr(control.subprocess, "Popen", spawn)
    with pytest.raises(RuntimeError, match="exited before readiness"):
        control.launch(tmp_path / "profile", tmp_path / "control",
                       agent_name="  Помощник 3\n(стенд)  ")
    (command,) = commands
    assert command[command.index("--agent-name") + 1] == "Помощник 3 (стенд)"


def test_launch_timeout_is_bounded_before_creating_directories(tmp_path):
    for timeout in (0, 601, float("nan")):
        with pytest.raises(ValueError, match="between"):
            control.launch(tmp_path / "profile", tmp_path / "control", timeout=timeout)
    assert not (tmp_path / "control").exists()
