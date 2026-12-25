"""What this computer offers for recognition: processor, memory, OpenCV build, OpenCL devices.

Read-only facts for a person or a benchmark; nothing here selects a device. The
``fingerprint`` changes with the processor, a device, a driver or the OpenCV
build, so a stored measurement can be recognised as taken on another setup.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys

from utils import system_memory
from vision import opencl_runtime


def _processor_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return " ".join(str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).split())
        except OSError:
            pass
    elif sys.platform.startswith("linux"):
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    if line.lower().startswith("model name"):
                        return " ".join(line.split(":", 1)[1].split())
        except OSError:
            pass
    return platform.processor() or platform.machine()


def _physical_cores():
    try:
        import psutil
    except ImportError:
        return None
    return psutil.cpu_count(logical=False)


def _opencv() -> dict:
    import cv2

    try:
        cuda_devices = int(cv2.cuda.getCudaEnabledDeviceCount())
    except (AttributeError, cv2.error):
        cuda_devices = 0
    return {"version": cv2.__version__, "threads": int(cv2.getNumThreads()), "cuda_devices": cuda_devices}


def fingerprint(facts: dict) -> str:
    """Identity of the setup a measurement belongs to."""
    relevant = {
        "cpu": [facts["cpu"]["name"], facts["cpu"]["logical_cores"]],
        "opencv": facts["opencv"]["version"],
        "opencl": sorted([each["key"], each["driver"], each["version"]] for each in facts["opencl_devices"]),
    }
    text = json.dumps(relevant, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:24]


def inventory() -> dict:
    """The current setup; ``opencl_error`` names a driver that could not be listed."""
    facts = {
        "system": {"platform": platform.platform(), "machine": platform.machine(),
                   "python": platform.python_version()},
        "cpu": {"name": _processor_name(), "logical_cores": os.cpu_count(),
                "physical_cores": _physical_cores()},
        "memory_bytes": system_memory.installed_bytes(),
        "opencv": _opencv(),
        "opencl_devices": [],
    }
    try:
        facts["opencl_devices"] = [each.describe() for each in opencl_runtime.devices()]
    except opencl_runtime.OpenCLError as error:
        facts["opencl_error"] = str(error)[:300]
    facts["fingerprint"] = fingerprint(facts)
    return facts
