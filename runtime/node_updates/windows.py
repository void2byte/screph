"""Verify isolated imports and switch only the scheduled services of the nominated installation."""

import os
from pathlib import Path
import subprocess

from .feed import check

# Do not leave an imported DLL locked when the parent replaces the dependency directory.
_PROBE = r"""
import importlib.metadata as md, json, os, re, sys
from pathlib import Path
stage, original, kind, access, node = sys.argv[1:]
def for_stage(p):
    p = Path(p)
    if p == Path(original):
        return stage
    if p.is_relative_to(original) and (Path(stage) / "packages").exists():
        return str(Path(stage) / p.relative_to(original))
    return str(p)
sys.path[:] = list(map(for_stage, sys.path))
sys.path.insert(0, stage)
manifest = json.loads((Path(stage) / (kind + "-node.json")).read_bytes())
for req in manifest["requires"]:
    name, op, version = re.fullmatch(r"([\w.-]+)(==|>=)([^\s;]+)", req.split(";")[0].strip()).groups()
    installed = md.version(name)
    if op == "==":
        assert installed == version, name
    else:
        def nums(s):
            return tuple(map(int, re.match(r"\d+(?:\.\d+)*", s)[0].split(".")))
        assert nums(installed) >= nums(version), name
from runtime.host_execution import owner
assert Path(owner.__file__).resolve().is_relative_to(Path(stage))
import zenoh, win32api, cryptography
if kind == "window":
    from runtime.host_execution import window_service, window_device, window_catalog, window_resource_node
    from runtime.host_execution import bridge, window_console
    from screph_input.windows_native import faker_input
    import defusedxml, numpy, PIL, hid
    from screph_input.input_devices import serial_transport
    if access:
        import pywintypes, win32crypt
        try:
            win32crypt.CryptUnprotectData(Path(access).read_bytes(), None, None, None, 1)
        except pywintypes.error:
            # After a restart an SSH key logon has no DPAPI keys. The services decrypt the pair in the user's
            # session, and the switch is rolled back unless all three of them start.
            public = json.loads(Path(access).with_name("public.json").read_bytes())
            assert public["owner"] is True and public["binding"]["node"] == node
        else:
            a = window_service.check_owner(Path(access))
            assert a.binding.node == node
else:
    from runtime.host_execution import process_node
"""


class WindowsServices:
    def __init__(self, base, kind, node, script):
        self.base, self.kind, self.id = base, kind, node
        self.script = script
        self.access = ""
        if kind == "window":
            path, = [base / d / "access.bin" for d in ("fixed-pair", "owner") if (base / d / "access.bin").is_file()]
            self.access = str(path)

    def validate(self, stage):
        original = self.base / "node"
        cmd = [str(original / "python.exe"), "-E", "-s", "-B", "-c", _PROBE,
               str(stage), str(original), self.kind, self.access, self.id]
        probe = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
        if probe.returncode:
            # Keep diagnostics on the owner. Never put the user's window details on the update channel.
            (self.base / "runtime-check.log").write_bytes(probe.stderr[-2048:])
            raise ValueError("update.import_failed")

    def call(self, operation):
        executable = self.base / "node" / "python.exe"
        result = subprocess.run([str(executable), "-E", "-s", "-B", str(self.script),
                                 str(self.base), self.access or "-", self.kind, operation, str(os.getpid())],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=150)
        if result.returncode:
            (self.base / "runtime-service.log").write_bytes(result.stderr[-2048:])
            raise ValueError("update.services_" + operation)
        check(result.stdout.strip() in (b"ok", b"busy"), "services_reply")
        return result.stdout.strip() == b"ok"

    def stop(self, *, recovering):
        stopped = self.call("recover" if recovering else "stop")
        check(not recovering or stopped, "active")
        return stopped

    def start(self):
        check(self.call("start"), "start")
