"""Install the per-user Windows update schedule on the package host."""

from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys

from .feed import check

NAME = "Screph-Runtime-PackageSync"


def schedule(root):
    import win32com.client
    import win32api

    work = Path(__file__).resolve().parents[2]
    python = Path(sys.executable).with_name("pythonw.exe")
    check(python.is_file() and (root / "nodes.json").is_file(), "not_configured")
    arguments = subprocess.list2cmdline(["-E", "-s", "-B", "-m", "runtime.node_updates.host",
                                         "--root", str(root), "apply"])
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    folder = service.GetFolder("\\")
    previous = next((t for t in folder.GetTasks(1) if t.Name.casefold() == NAME.casefold()), None)
    if previous is not None:
        definition = previous.Definition
        action = definition.Actions.Item(1)
        check(definition.Principal.RunLevel == 0 and definition.Actions.Count == 1
              and Path(action.Path) == python and action.Arguments == arguments
              and Path(action.WorkingDirectory) == work, "other_schedule")
        if previous.Enabled:
            return "current"
    task = service.NewTask(0)
    task.RegistrationInfo.Description = "Synchronize signed Screph node packages on idle connected nodes."
    task.Principal.UserId = win32api.GetUserNameEx(2)
    task.Principal.LogonType = 3  # Interactive token, no stored password.
    task.Principal.RunLevel = 0
    task.Settings.StartWhenAvailable = True
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.MultipleInstances = 2
    task.Settings.ExecutionTimeLimit = "PT45M"
    timer = task.Triggers.Create(1)
    timer.StartBoundary = (datetime.now() + timedelta(minutes=1)).isoformat(timespec="seconds")
    timer.Repetition.Interval = "PT2M"
    action = task.Actions.Create(0)
    action.Path = str(python)
    action.Arguments = arguments
    action.WorkingDirectory = str(work)
    installed = folder.RegisterTaskDefinition(NAME, task, 4 if previous else 2, task.Principal.UserId, None, 3)
    check(installed.Enabled and installed.Definition.Principal.RunLevel == 0, "inactive")
    return "scheduled"
