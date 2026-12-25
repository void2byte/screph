"""Observe an explicitly selected Python with its isolated standard library.

No ambient packaging environment, interpreter discovery or GPU selection is
used here. Observation is available only after the original command and its
tree/stdio cleanup have completed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import uuid

from runtime.pack_target import InterpreterObservation, PackTargetError
from .install_process import InstallProcess, InstallProcessError


PROBE_FORMAT = "screph.selected-interpreter-probe.v2"
MAX_PROBE_STDOUT_BYTES = 32768
_PROBE_SCRIPT = r'''
import json, os, platform, struct, sys, sysconfig
def flag(name):
    value = sysconfig.get_config_var(name)
    if value in (None, 0, False, "0"):
        return False
    if value in (1, True, "1"):
        return True
    raise ValueError("unsupported ABI flag")
def version(value):
    result = ".".join(str(part) for part in value[:3])
    if value.releaselevel != "final":
        result += {"alpha":"a", "beta":"b", "candidate":"rc"}[value.releaselevel] + str(value.serial)
    return result
soabi = sysconfig.get_config_var("SOABI")
if soabi is None and sys.platform == "win32":
    # CPython 3.12 on Windows reports its extension ABI via EXT_SUFFIX,
    # not SOABI. Normalize that same interpreter's value; an absent or
    # untagged suffix stays empty and cannot satisfy target admission.
    extension_suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if (isinstance(extension_suffix, str) and extension_suffix.startswith(".")
            and extension_suffix.endswith(".pyd")):
        soabi = extension_suffix[1:-4]
libc_name = None
libc_version = None
if sys.platform == "linux":
    try:
        value = os.confstr("CS_GNU_LIBC_VERSION")
        kind, number = value.split(" ")
        parts = number.split(".")
        if kind == "glibc" and len(parts) == 2 and all(part.isdecimal() for part in parts):
            libc_name, libc_version = "glibc", [int(part) for part in parts]
    except (AttributeError, ValueError, OSError, TypeError):
        pass
observation = {
    "format":"screph.interpreter-observation.v2",
    "marker_environment": {
        "implementation_name":sys.implementation.name,
        "implementation_version":version(sys.implementation.version),
        "os_name":os.name,
        "platform_machine":platform.machine(),
        "platform_python_implementation":platform.python_implementation(),
        "platform_release":platform.release(),
        "platform_system":platform.system(),
        "platform_version":platform.version(),
        "python_full_version":version(sys.version_info),
        "python_version":"%s.%s" % sys.version_info[:2],
        "sys_platform":sys.platform,
    },
    "pointer_bits":struct.calcsize("P") * 8,
    "debug":flag("Py_DEBUG"), "gil_disabled":flag("Py_GIL_DISABLED"),
    "abiflags":getattr(sys, "abiflags", ""),
    "soabi":soabi or "",
    "cache_tag":sys.implementation.cache_tag or "",
    "libc_name":libc_name, "libc_version":libc_version,
}
payload = {"format":"screph.selected-interpreter-probe.v2", "nonce":sys.argv[1],
           "executable":os.path.realpath(sys.executable), "observation":observation}
content = (json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")
if len(content) > 32768:
    raise ValueError("observation too large")
sys.stdout.buffer.write(content)
sys.stdout.buffer.flush()
'''


class InterpreterProbeError(InstallProcessError):
    pass


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise InterpreterProbeError("interpreter_probe_invalid")
        value[key] = item
    return value


class SelectedInterpreterProbe:
    """Inert retained resource. run/finish_cleanup are worker-only operations."""
    def __init__(self, selected_command, *, cwd, timeout=10.0, process_factory=None):
        if (type(selected_command) not in {tuple, list} or len(selected_command) != 1
                or type(selected_command[0]) is not str or not Path(selected_command[0]).is_absolute()):
            raise InterpreterProbeError("interpreter_command_invalid")
        self.selected_command = tuple(selected_command)
        self._nonce = uuid.uuid4().hex
        factory = process_factory or InstallProcess
        self._process = factory((*self.selected_command, "-I", "-S", "-c", _PROBE_SCRIPT, self._nonce),
                                cwd=cwd, timeout=timeout, max_stdout_bytes=MAX_PROBE_STDOUT_BYTES,
                                max_stderr_bytes=8192, max_output_bytes=65536)
        self._result = None
        self.observation = None

    @property
    def cleanup_complete(self):
        return self._process.cleanup_complete

    @property
    def cleanup_error_code(self):
        return self._process.cleanup_error_code

    def request_stop(self):
        self._process.request_stop()

    def finish_cleanup(self):
        return self._process.finish_cleanup()

    def run(self):
        self._result = self._process.run()
        if self.cleanup_complete is not True:
            error = InterpreterProbeError("install_cleanup_pending")
            error.primary_error_code = self._result.error_code
            raise error
        if self._result.error_code:
            raise InterpreterProbeError(self._result.error_code)
        if self._result.cancelled and (not self._result.stdout or
                (not self._result.stdout.endswith(b"\n") and self._process.forced_cancel_observed_alive)):
            raise InterpreterProbeError("install_cancelled")
        if self._result.returncode != 0 and not self._result.cancelled:
            raise InterpreterProbeError("interpreter_probe_failed")
        try:
            payload = json.loads(self._result.stdout.decode("utf-8"), object_pairs_hook=_unique_object)
            if (type(payload) is not dict or set(payload) != {"format", "nonce", "executable", "observation"}
                    or payload["format"] != PROBE_FORMAT or payload["nonce"] != self._nonce
                    or type(payload["executable"]) is not str
                    or os.path.normcase(os.path.realpath(payload["executable"])) !=
                    os.path.normcase(os.path.realpath(self.selected_command[0]))):
                raise InterpreterProbeError("interpreter_probe_invalid")
            self.observation = InterpreterObservation.from_document(payload["observation"])
        except (UnicodeError, ValueError, RecursionError, PackTargetError) as error:
            if isinstance(error, InterpreterProbeError):
                raise
            raise InterpreterProbeError("interpreter_probe_invalid") from error
        if self._result.cancelled:
            self.observation = None
            raise InterpreterProbeError("install_cancelled")
        return self.observation


__all__ = ["SelectedInterpreterProbe", "InterpreterProbeError"]
