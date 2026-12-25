"""OpenCL devices of this computer through the system loader; no extra package.

The loader (``OpenCL.dll`` / ``libOpenCL.so.1``) is installed with a graphics
driver. A computer without it has no OpenCL device: :func:`devices` returns an
empty tuple and :class:`Session` raises :class:`OpenCLUnavailable`. Nothing here
selects a device or falls back to another one; the caller names the device.
"""
from __future__ import annotations

import ctypes
from ctypes import byref, c_char_p, c_int, c_size_t, c_uint, c_uint64, c_void_p
from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import threading

import numpy as np


class OpenCLUnavailable(RuntimeError):
    """This computer has no usable OpenCL loader or the named device is absent."""


class OpenCLError(RuntimeError):
    """An OpenCL call failed; ``status`` is the numeric code of the driver."""

    def __init__(self, call: str, status: int, detail: str = ""):
        self.call, self.status = call, int(status)
        name = _STATUS_NAMES.get(self.status, "")
        text = f"{call} failed with {self.status}" + (f" ({name})" if name else "")
        super().__init__(text + (f": {detail}" if detail else ""))


_STATUS_NAMES = {
    -1: "CL_DEVICE_NOT_FOUND", -2: "CL_DEVICE_NOT_AVAILABLE", -3: "CL_COMPILER_NOT_AVAILABLE",
    -4: "CL_MEM_OBJECT_ALLOCATION_FAILURE", -5: "CL_OUT_OF_RESOURCES", -6: "CL_OUT_OF_HOST_MEMORY",
    -11: "CL_BUILD_PROGRAM_FAILURE", -12: "CL_MAP_FAILURE", -30: "CL_INVALID_VALUE",
    -33: "CL_INVALID_DEVICE", -34: "CL_INVALID_CONTEXT", -36: "CL_INVALID_COMMAND_QUEUE",
    -38: "CL_INVALID_MEM_OBJECT", -45: "CL_INVALID_PROGRAM_EXECUTABLE", -48: "CL_INVALID_KERNEL",
    -51: "CL_INVALID_ARG_SIZE", -54: "CL_INVALID_WORK_GROUP_SIZE", -61: "CL_INVALID_BUFFER_SIZE",
    -1001: "CL_PLATFORM_NOT_FOUND_KHR",
}

DEVICE_TYPE_CPU, DEVICE_TYPE_GPU, DEVICE_TYPE_ACCELERATOR = 2, 4, 8
_DEVICE_TYPE_ALL = 0xFFFFFFFF
_KINDS = ((DEVICE_TYPE_GPU, "gpu"), (DEVICE_TYPE_CPU, "cpu"), (DEVICE_TYPE_ACCELERATOR, "accelerator"))
MEM_READ_WRITE, MEM_WRITE_ONLY, MEM_READ_ONLY, MEM_ALLOC_HOST_PTR = 1, 2, 4, 16
MAP_READ, MAP_WRITE_INVALIDATE = 1, 4
_PLATFORM_NAME = 0x0902
_DEVICE_TYPE, _DEVICE_MAX_COMPUTE_UNITS, _DEVICE_MAX_MEM_ALLOC = 0x1000, 0x1002, 0x1010
_DEVICE_GLOBAL_MEM, _DEVICE_NAME, _DEVICE_VENDOR, _DRIVER_VERSION = 0x101F, 0x102B, 0x102C, 0x102D
_DEVICE_VERSION, _DEVICE_HOST_UNIFIED_MEMORY = 0x102F, 0x1035
_CONTEXT_PLATFORM, _PROGRAM_BUILD_LOG = 0x1084, 0x1183

_load_lock = threading.Lock()
_api = None


def _loader_path() -> str:
    if sys.platform == "win32":
        return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenCL.dll")
    if sys.platform == "darwin":
        return "/System/Library/Frameworks/OpenCL.framework/OpenCL"
    return "libOpenCL.so.1"


class _Api:
    """Typed entry points of the loader; one instance per process."""

    def __init__(self):
        try:
            library = (ctypes.WinDLL if sys.platform == "win32" else ctypes.CDLL)(_loader_path())
        except OSError as error:
            raise OpenCLUnavailable(f"OpenCL loader is not installed: {error}") from None
        P, U, I, L, S = c_void_p, c_uint, c_int, c_uint64, c_size_t
        signatures = {
            "GetPlatformIDs": (I, U, P, P), "GetPlatformInfo": (I, P, U, S, P, P),
            "GetDeviceIDs": (I, P, L, U, P, P), "GetDeviceInfo": (I, P, U, S, P, P),
            "CreateContext": (P, P, U, P, P, P, P), "CreateCommandQueue": (P, P, P, L, P),
            "CreateBuffer": (P, P, L, S, P, P),
            "EnqueueMapBuffer": (P, P, P, U, L, S, S, U, P, P, P),
            "EnqueueUnmapMemObject": (I, P, P, P, U, P, P),
            "EnqueueWriteBuffer": (I, P, P, U, S, S, P, U, P, P),
            "CreateProgramWithSource": (P, P, U, P, P, P), "BuildProgram": (I, P, U, P, c_char_p, P, P),
            "GetProgramBuildInfo": (I, P, P, U, S, P, P), "CreateKernel": (P, P, c_char_p, P),
            "SetKernelArg": (I, P, U, S, P), "EnqueueNDRangeKernel": (I, P, P, U, P, P, P, U, P, P),
            "Finish": (I, P), "Flush": (I, P),
            "ReleaseMemObject": (I, P), "ReleaseKernel": (I, P), "ReleaseProgram": (I, P),
            "ReleaseCommandQueue": (I, P), "ReleaseContext": (I, P),
        }
        for name, (result, *arguments) in signatures.items():
            function = getattr(library, "cl" + name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)


def _library() -> _Api:
    global _api
    with _load_lock:
        if _api is None:
            _api = _Api()
        return _api


def _check(call: str, status: int) -> None:
    if status:
        raise OpenCLError(call, status)


def _text(getter, handle, key) -> str:
    size = c_size_t()
    _check("clGetInfo", getter(handle, key, 0, None, byref(size)))
    buffer = ctypes.create_string_buffer(max(1, size.value))
    _check("clGetInfo", getter(handle, key, size.value, buffer, None))
    return buffer.value.decode("utf-8", "replace").strip()


def _number(getter, handle, key, ctype):
    value = ctype()
    _check("clGetInfo", getter(handle, key, ctypes.sizeof(value), byref(value), None))
    return value.value


@dataclass(frozen=True)
class OpenCLDevice:
    """One device as its driver describes it. ``key`` names it in settings and reports."""
    key: str
    name: str
    vendor: str
    platform: str
    kind: str
    version: str
    driver: str
    unified_memory: bool
    memory_bytes: int
    max_allocation_bytes: int
    compute_units: int
    platform_id: int = field(compare=False, repr=False, default=0)
    device_id: int = field(compare=False, repr=False, default=0)

    def describe(self) -> dict:
        return {"key": self.key, "name": self.name, "vendor": self.vendor, "platform": self.platform,
                "kind": self.kind, "version": self.version, "driver": self.driver,
                "unified_memory": self.unified_memory, "memory_bytes": self.memory_bytes,
                "max_allocation_bytes": self.max_allocation_bytes, "compute_units": self.compute_units}


DEVICE_PREFIX = "opencl:"


def devices() -> tuple[OpenCLDevice, ...]:
    """Every OpenCL device the installed drivers offer; empty without a loader or a driver."""
    try:
        api = _library()
    except OpenCLUnavailable:
        return ()
    count = c_uint()
    status = api.GetPlatformIDs(0, None, byref(count))
    if status == -1001 or not count.value:
        return ()
    _check("clGetPlatformIDs", status)
    platforms = (c_void_p * count.value)()
    _check("clGetPlatformIDs", api.GetPlatformIDs(count, platforms, None))
    found, seen = [], {}
    for platform in platforms:
        number = c_uint()
        status = api.GetDeviceIDs(platform, _DEVICE_TYPE_ALL, 0, None, byref(number))
        if status == -1 or not number.value:
            continue
        _check("clGetDeviceIDs", status)
        ids = (c_void_p * number.value)()
        _check("clGetDeviceIDs", api.GetDeviceIDs(platform, _DEVICE_TYPE_ALL, number, ids, None))
        platform_name = _text(api.GetPlatformInfo, platform, _PLATFORM_NAME)
        for device in ids:
            name = " ".join(_text(api.GetDeviceInfo, device, _DEVICE_NAME).split())
            kinds = _number(api.GetDeviceInfo, device, _DEVICE_TYPE, c_uint64)
            # Two equal cards share a name: the second and later get a number.
            seen[name] = seen.get(name, 0) + 1
            suffix = f" #{seen[name]}" if seen[name] > 1 else ""
            found.append(OpenCLDevice(
                key=f"{DEVICE_PREFIX}{name}{suffix}", name=name,
                vendor=_text(api.GetDeviceInfo, device, _DEVICE_VENDOR), platform=platform_name,
                kind=next((label for bit, label in _KINDS if kinds & bit), "other"),
                version=_text(api.GetDeviceInfo, device, _DEVICE_VERSION),
                driver=_text(api.GetDeviceInfo, device, _DRIVER_VERSION),
                unified_memory=bool(_number(api.GetDeviceInfo, device, _DEVICE_HOST_UNIFIED_MEMORY, c_uint)),
                memory_bytes=int(_number(api.GetDeviceInfo, device, _DEVICE_GLOBAL_MEM, c_uint64)),
                max_allocation_bytes=int(_number(api.GetDeviceInfo, device, _DEVICE_MAX_MEM_ALLOC, c_uint64)),
                compute_units=int(_number(api.GetDeviceInfo, device, _DEVICE_MAX_COMPUTE_UNITS, c_uint)),
                platform_id=int(platform or 0), device_id=int(device or 0)))
    return tuple(found)


def device(key: str) -> OpenCLDevice:
    """The device named by ``key`` (``opencl:<name>``); absent is an error, never another device."""
    available = devices()
    for candidate in available:
        if candidate.key == key:
            return candidate
    names = ", ".join(each.key for each in available) or "none"
    raise OpenCLUnavailable(f"OpenCL device {key!r} is not available on this computer (available: {names})")


class Session:
    """One context and one in-order queue on one device. Not thread-safe: the owner serializes calls."""

    def __init__(self, target: OpenCLDevice):
        self.device = target
        self._api = api = _library()
        self._context = self._queue = None
        status = c_int()
        properties = (c_size_t * 3)(_CONTEXT_PLATFORM, target.platform_id, 0)
        self._context = api.CreateContext(properties, 1, byref(c_void_p(target.device_id)), None, None,
                                          byref(status))
        _check("clCreateContext", status.value)
        try:
            self._queue = api.CreateCommandQueue(self._context, target.device_id, 0, byref(status))
            _check("clCreateCommandQueue", status.value)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        api = self._api
        if self._queue:
            api.Finish(self._queue)
            api.ReleaseCommandQueue(self._queue)
            self._queue = None
        if self._context:
            api.ReleaseContext(self._context)
            self._context = None

    def kernel(self, source: str, name: str, options: str = ""):
        """Compile ``source`` and return ``(program, kernel)``; a build failure carries the driver log."""
        api, status = self._api, c_int()
        text = c_char_p(source.encode("ascii"))
        program = api.CreateProgramWithSource(self._context, 1, byref(text), None, byref(status))
        _check("clCreateProgramWithSource", status.value)
        built = api.BuildProgram(program, 1, byref(c_void_p(self.device.device_id)),
                                 options.encode("ascii"), None, None)
        if built:
            log = ctypes.create_string_buffer(16384)
            api.GetProgramBuildInfo(program, self.device.device_id, _PROGRAM_BUILD_LOG, len(log), log, None)
            api.ReleaseProgram(program)
            raise OpenCLError("clBuildProgram", built, log.value.decode("utf-8", "replace")[:2000])
        kernel = api.CreateKernel(program, name.encode("ascii"), byref(status))
        if status.value:
            api.ReleaseProgram(program)
            _check("clCreateKernel", status.value)
        return program, kernel

    def release_kernel(self, program, kernel) -> None:
        self._api.ReleaseKernel(kernel)
        self._api.ReleaseProgram(program)

    def buffer(self, size: int, flags: int):
        """A device buffer of ``size`` bytes in host-reachable memory (no copy on shared-memory devices)."""
        status = c_int()
        handle = self._api.CreateBuffer(self._context, flags | MEM_ALLOC_HOST_PTR, int(size), None, byref(status))
        _check("clCreateBuffer", status.value)
        return handle

    def release_buffer(self, handle) -> None:
        if handle:
            self._api.ReleaseMemObject(handle)

    def fill(self, handle, pixels: np.ndarray) -> None:
        """Replace the start of the buffer with ``pixels`` (any strides) in one pass."""
        size = int(pixels.nbytes)
        address = self._map(handle, MAP_WRITE_INVALIDATE, size)
        try:
            target = np.ctypeslib.as_array((ctypes.c_ubyte * size).from_address(address))
            np.copyto(target.view(pixels.dtype).reshape(pixels.shape), pixels)
        finally:
            self._unmap(handle, address)

    def read(self, handle, shape, dtype) -> np.ndarray:
        """A private copy of the start of the buffer after every queued command has finished."""
        size = int(np.prod(shape)) * np.dtype(dtype).itemsize
        address = self._map(handle, MAP_READ, size)
        try:
            source = np.ctypeslib.as_array((ctypes.c_ubyte * size).from_address(address))
            return source.view(dtype).reshape(shape).copy()
        finally:
            self._unmap(handle, address)

    def _map(self, handle, flags: int, size: int) -> int:
        status = c_int()
        address = self._api.EnqueueMapBuffer(self._queue, handle, 1, flags, 0, size, 0, None, None,
                                             byref(status))
        _check("clEnqueueMapBuffer", status.value)
        return address

    def _unmap(self, handle, address) -> None:
        _check("clEnqueueUnmapMemObject",
               self._api.EnqueueUnmapMemObject(self._queue, handle, address, 0, None, None))

    def set_arguments(self, kernel, *values) -> None:
        for index, value in enumerate(values):
            _check("clSetKernelArg",
                   self._api.SetKernelArg(kernel, index, ctypes.sizeof(value), byref(value)))

    def enqueue(self, kernel, offset, size, local) -> None:
        dimensions = len(size)
        vector = c_size_t * dimensions
        _check("clEnqueueNDRangeKernel", self._api.EnqueueNDRangeKernel(
            self._queue, kernel, dimensions, vector(*offset), vector(*size), vector(*local), 0, None, None))

    def flush(self) -> None:
        _check("clFlush", self._api.Flush(self._queue))

    def finish(self) -> None:
        _check("clFinish", self._api.Finish(self._queue))
