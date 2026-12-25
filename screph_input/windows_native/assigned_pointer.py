"""Passive mouse-source detection and a pinned, release-only FakerInput handle."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
from time import perf_counter_ns
from uuid import uuid4

from ..input_devices.emergency_windows import _Device, _DEVNOTIFY, _INPUTSINK, _registrations
from .faker_input_transport import (
    FakerInputError, FakerInputTransport, WindowsHidApi, _GUID, _SP_DEVICE_INTERFACE_DATA,
    collection_digest, pin_worker_collection,
)


class _Node(c.Structure):
    _fields_ = [("size", w.DWORD), ("guid", _GUID), ("instance", w.DWORD), ("reserved", c.c_void_p)]


class _Source(c.Structure):
    _fields_ = [("device", w.HANDLE), ("kind", w.DWORD)]


class _Header(c.Structure):
    _fields_ = [("kind", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM)]


class _Mouse(c.Structure):
    _fields_ = [("flags", w.USHORT), ("buttons", w.ULONG), ("raw", w.ULONG), ("x", w.LONG),
                ("y", w.LONG), ("extra", w.ULONG)]


def _parent(api, path):
    """Match sibling HID collections via the live device tree, never substrings in a path."""
    setup = api.setupapi
    create = setup.SetupDiCreateDeviceInfoList
    create.argtypes, create.restype = (c.c_void_p, w.HWND), w.HANDLE
    attach = setup.SetupDiOpenDeviceInterfaceW
    attach.argtypes = (w.HANDLE, w.LPCWSTR, w.DWORD, c.POINTER(_SP_DEVICE_INTERFACE_DATA))
    handle = create(None, None)
    if not handle or handle == c.c_void_p(-1).value:
        raise FakerInputError("Cannot query input collection")
    try:
        interface = _SP_DEVICE_INTERFACE_DATA(c.sizeof(_SP_DEVICE_INTERFACE_DATA))
        if not attach(handle, path, 0, c.byref(interface)):
            raise FakerInputError("Unknown input interface")
        node, size = _Node(c.sizeof(_Node)), w.DWORD()
        # With no path buffer SetupAPI fills DeviceInfoData and returns ERROR_INSUFFICIENT_BUFFER.
        c.set_last_error(0)
        if (setup.SetupDiGetDeviceInterfaceDetailW(handle, c.byref(interface), None, 0,
                                                    c.byref(size), c.byref(node))
                or c.get_last_error() != 122 or not node.instance):
            raise FakerInputError("Cannot identify input interface")
        parent = w.DWORD()
        query = c.WinDLL("cfgmgr32").CM_Get_Parent
        query.argtypes = (c.POINTER(w.DWORD), w.DWORD, w.ULONG)
        if query(c.byref(parent), node.instance, 0) != 0 or not parent.value:
            raise FakerInputError("Input device parent unavailable")
        return parent.value
    finally:
        if not setup.SetupDiDestroyDeviceInfoList(handle):
            raise FakerInputError("Input device inventory cleanup failed")


def _own_sources(api, user, path):
    listing = user.GetRawInputDeviceList
    listing.argtypes, listing.restype = (c.POINTER(_Source), c.POINTER(w.UINT), w.UINT), w.UINT
    name = user.GetRawInputDeviceInfoW
    name.argtypes, name.restype = (w.HANDLE, w.UINT, c.c_void_p, c.POINTER(w.UINT)), w.UINT
    count = w.UINT()
    if listing(None, c.byref(count), c.sizeof(_Source)) != 0 or not 1 <= count.value <= 256:
        raise FakerInputError("Raw Input device inventory unavailable")
    rows = (_Source * count.value)()
    if listing(rows, c.byref(count), c.sizeof(_Source)) != len(rows):
        raise FakerInputError("Raw Input device inventory changed")
    parent = _parent(api, path)
    result = set()
    for row in rows:
        if row.kind != 0 or not row.device:
            continue
        buf = c.create_unicode_buffer(1024)
        capacity = w.UINT(len(buf))
        received = name(row.device, 0x20000007, buf, c.byref(capacity))  # RIDI_DEVICENAME
        if not 0 < received < len(buf):
            raise FakerInputError("Raw Input pointer unavailable")
        if _parent(api, buf.value) == parent:
            result.add(row.device)
    if not result:
        raise FakerInputError("Cannot match FakerInput pointer to the control collection")
    return frozenset(result)


class AssignedPointer:
    """One private observer process. No application window, input injection or keyboard subscription."""

    def __init__(self):
        self._api = WindowsHidApi()
        self._user = c.WinDLL("user32", use_last_error=True)
        self._name = "ScrephPointer-" + uuid4().hex
        self._hwnd = self._class = self._instance = None
        self._registered = False
        self._transport = FakerInputTransport(self._api)
        self._own = frozenset()
        self.activity_ns = None
        # GetTickCount when the last report of our own FakerInput pointer arrived. A neutral report
        # from our own release or close moves GetLastInputInfo like any other input.
        self.own_tick = None
        self._tick = c.WinDLL("kernel32").GetTickCount
        self._tick.restype = w.DWORD
        self.failed = False

    def open(self):
        import win32api
        import win32con
        import win32gui

        paths = self._api.enumerate_control_paths()
        if len(paths) != 1:
            raise FakerInputError("Exactly one FakerInput control collection is required")
        identity = collection_digest(paths[0])
        pin_worker_collection(identity)
        self._transport.open()
        register = self._user.RegisterRawInputDevices
        register.argtypes, register.restype = (c.POINTER(_Device), w.UINT, w.UINT), w.BOOL
        read = self._user.GetRawInputData
        read.argtypes = (w.HANDLE, w.UINT, c.c_void_p, c.POINTER(w.UINT), w.UINT)
        read.restype = w.UINT
        self._instance = win32api.GetModuleHandle(None)
        cls = win32gui.WNDCLASS()
        cls.hInstance, cls.lpszClassName, cls.lpfnWndProc = self._instance, self._name, self._receive
        self._class = win32gui.RegisterClass(cls)
        self._hwnd = win32gui.CreateWindowEx(0, self._name, "", win32con.WS_POPUP, 0, 0, 0, 0,
                                            0, 0, self._instance, None)
        if _registrations(self._user, 2):
            raise FakerInputError("Mouse Raw Input is already registered")
        device = _Device(1, 2, _INPUTSINK | _DEVNOTIFY, self._hwnd)
        if not register(c.byref(device), 1, c.sizeof(device)):
            raise FakerInputError("Cannot register mouse observer")
        self._registered = True
        # Drain initial arrival messages only before publishing the identity.
        win32gui.PumpWaitingMessages()
        self._own = _own_sources(self._api, self._user, self._transport.device_path)
        self.verify()
        return identity

    def _mine(self):
        rows = _registrations(self._user, 2)
        return len(rows) == 1 and rows[0][0] == self._hwnd and rows[0][1] & ~_DEVNOTIFY == _INPUTSINK

    def verify(self):
        if self.failed or not self._mine():
            raise FakerInputError("Assigned pointer observation lost")

    def _receive(self, hwnd, message, wparam, lparam):
        import win32gui

        try:
            if message == 0xFE and self._own:  # WM_INPUT_DEVICE_CHANGE
                self.failed = True
            if message == 0xFF and self._own and self.activity_ns is None:
                stamp = perf_counter_ns()
                buf = c.create_string_buffer(c.sizeof(_Header) + c.sizeof(_Mouse))
                size = w.UINT(len(buf))
                received = self._user.GetRawInputData(lparam, 0x10000003, buf, c.byref(size), c.sizeof(_Header))
                header = _Header.from_buffer(buf)
                if received != len(buf) or header.size != received or header.kind != 0:
                    self.failed = True
                elif header.device in self._own:
                    self.own_tick = int(self._tick())
                else:
                    mouse = _Mouse.from_buffer(buf, c.sizeof(_Header))
                    if mouse.buttons or mouse.x or mouse.y or mouse.flags & 1:
                        self.activity_ns = stamp
        except BaseException:
            self.failed = True
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def release(self):
        """Neutral reports only, to the same retained device. The owner must first prove exit."""
        self._transport.release_all()

    def close(self):
        import win32gui

        try:
            if self._registered and self._mine():
                remove = _Device(1, 2, 1, None)
                if not self._user.RegisterRawInputDevices(c.byref(remove), 1, c.sizeof(remove)):
                    raise FakerInputError("Cannot detach mouse observation")
        finally:
            try:
                if self._hwnd:
                    win32gui.DestroyWindow(self._hwnd)
                if self._class:
                    win32gui.UnregisterClass(self._name, self._instance)
            finally:
                # A normal close of an observer must never issue an input report.
                self._transport.close(send_release=False)
