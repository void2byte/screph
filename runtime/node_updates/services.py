"""Control the existing per-user listeners during an upgrade. No service creation or elevation."""

import ctypes
import json
import os
from pathlib import Path
import socket
import struct
import sys
import time


def connections(ports):
    """The owner binds only IPv4. Include connecting peers, ignore closed sockets and TIME_WAIT."""
    query = ctypes.windll.iphlpapi.GetExtendedTcpTable
    size = ctypes.c_uint32(0)
    while True:
        data = ctypes.create_string_buffer(size.value) if size.value else None
        error = query(data, ctypes.byref(size), False, socket.AF_INET, 5, 0)
        if error == 122:
            continue
        if error:
            raise OSError(error, "TCP table")
        break
    listening, active = set(), False
    for i in range(struct.unpack_from("I", data)[0]):
        state, _, port, _, _, pid = struct.unpack_from("6I", data, 4 + i * 24)
        if socket.ntohs(port & 65535) in ports:
            if state == 2:
                listening.add(pid)
            elif state not in (1, 11, 12):
                active = True
    return listening, active


def run(base, access, kind, operation, caller):
    import win32com.client

    kit = base / "node"
    processes = win32com.client.GetObject(r"winmgmts:root\cimv2")

    def workers():
        query = ("SELECT ProcessId, ExecutablePath, SessionId FROM Win32_Process "
                 "WHERE Name='python.exe' OR Name='pythonw.exe'")
        return {int(p.ProcessId): (Path(p.ExecutablePath), int(p.SessionId)) for p in processes.ExecQuery(query)
                if p.ExecutablePath and int(p.ProcessId) not in (caller, os.getpid())
                and Path(p.ExecutablePath).parent == kit}

    if kind == "process":
        return not workers()
    if kind != "window":
        raise ValueError("update.unknown_kit")
    binding = json.loads(access.with_name("public.json").read_bytes())["binding"]
    scheduler = win32com.client.Dispatch("Schedule.Service")
    scheduler.Connect()
    folder = scheduler.GetFolder("\\")
    tasks, ports = [], set()
    for lane in ("commands", "frames", "control"):
        ports.add(binding[lane])
        task = folder.GetTask("Screph-WindowRuntime-" + lane)
        definition = task.Definition
        command = definition.Actions.Item(1)
        expected = f'-E -s -B -m runtime.host_execution.window_service serve {lane} "{access}"'
        if (definition.Principal.RunLevel != 0 or definition.Actions.Count != 1
                or Path(command.Path) != kit / "pythonw.exe" or command.Arguments != expected
                or Path(command.WorkingDirectory) != kit):
            raise RuntimeError("update.changed_task")
        tasks.append(task)

    if operation == "start":
        # The scheduler can report the old instance as running after its last socket
        # has gone. Query the task again and only start missing listeners.
        deadline = time.monotonic() + 90
        next_run = 0
        while time.monotonic() < deadline:
            tasks = [folder.GetTask(task.Name) for task in tasks]
            if len(connections(ports)[0]) == 3 and all(t.State == 4 for t in tasks):
                return True
            now = time.monotonic()
            if now >= next_run:
                for task in tasks:
                    if task.State == 3:
                        task.Run("")
                next_run = now + 5
            time.sleep(.5)
        states = [(int(t.State), int(t.LastTaskResult)) for t in tasks]
        raise TimeoutError("update.start_timeout", states, len(connections(ports)[0]))

    if operation not in {"inspect", "stop", "recover"}:
        raise ValueError("update.operation")
    live = workers()
    listeners, active = connections(ports)
    if active or len(live) > 3 or any(exe != kit / "pythonw.exe" or session == 0 for exe, session in live.values()):
        return False
    if operation != "recover" and (set(live) != listeners or len(live) != 3 or any(t.State != 4 for t in tasks)):
        return False
    if operation == "inspect":
        return True
    if connections(ports)[1]:
        return False
    for task in tasks:
        if task.State == 4:
            task.Stop(0)
    for _ in range(120):
        if (not connections(ports)[0] and not workers()
                and all(folder.GetTask(t.Name).State == 3 for t in tasks)):
            return True
        time.sleep(.25)
    raise TimeoutError("update.stop_timeout")


if __name__ == "__main__":
    root, pair, role, action, parent = sys.argv[1:]
    print("ok" if run(Path(root), Path(pair), role, action, int(parent)) else "busy")
