"""Inert ctypes ABI adapter for the isolated, passive X11 hotkey helper.

ABI checked against X.Org libXi 1.8.2 XInput2.h, libX11 1.8.13
XKBlib.h/Xlib.h and xorgproto 2024.1 XKBstr.h/XI2.h:
https://www.x.org/releases/individual/lib/libXi-1.8.2.tar.xz
https://www.x.org/releases/individual/lib/libX11-1.8.13.tar.xz
https://www.x.org/releases/individual/proto/xorgproto-2024.1.tar.xz
Protocol: https://xorg.freedesktop.org/archive/current/doc/inputproto/XI2proto.txt

No passive/active key grabs, replay, input injection, root device access or Qt
are used.  XI 2.1 is required because older raw-event delivery changes under
another client's grab.  This observation does not prove exclusivity, logical
Qt parity for every key action, or qualified Linux packaging. Controls and
client/server maps are read on master and verified keyboard sources. Xorg
21.1.24 mi/mieq.c copies the master event before slave processing, then
processes that independent copy; xkb/xkbPrKeyEv.c uses each device's controls.
https://xorg.freedesktop.org/archive/individual/xserver/xorg-server-21.1.24.tar.xz
"""

from __future__ import annotations

import ctypes as C
import os
import select
import sys
import threading

from .x11_hotkey_connection import (
    ALT, CONTROL, SHIFT, MAX_DEVICES, MAX_EVENTS, MAX_KEYCODE,
    NativeBatch, NativeControls, NativeEvent, NativeKey, NativeKeymap, NativeState, X11HotkeyError,
)
from .x11_hotkey_keymap import MAX_MAP_UNITS, copy_keymap

_GENERIC_EVENT, _MAPPING_NOTIFY = 35, 34
_DEVICE_CHANGED, _HIERARCHY_CHANGED = 1, 11
_RAW_PRESS, _RAW_RELEASE = 13, 14
_MASTER_POINTER, _MASTER_KEYBOARD, _SLAVE_KEYBOARD = 1, 2, 4
_ALL_DEVICES = 0
_XKB_MAP, _XKB_STATE, _XKB_CONTROLS, _XKB_COMPAT = 1, 2, 3, 7
_XKB_SELECTED = sum(1 << value for value in (0, 1, 2, 3, 5, 6, 7, 10, 11))
_XKB_SOURCE_SELECTED = sum(1 << value for value in (0, 1, 3, 7))
_XKB_ALL_STATE = 0x3FFF
_XKB_ALL_CONTROLS = 0xF8001FFF
_XKB_QUERY_CONTROLS = (1 << 31) | (1 << 28) | (1 << 27)  # Enabled | InternalMods | GroupsWrap
_XKB_ALL_MAP = 0xFF
_XKB_ALL_COMPAT = 3
_MAX_CLASSES = 64
_KEY_CLASS = 0


class _XErrorEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("display", C.c_void_p), ("resourceid", C.c_ulong),
                ("serial", C.c_ulong), ("error_code", C.c_ubyte),
                ("request_code", C.c_ubyte), ("minor_code", C.c_ubyte)]


class _XGenericEventCookie(C.Structure):
    _fields_ = [("type", C.c_int), ("serial", C.c_ulong), ("send_event", C.c_int),
                ("display", C.c_void_p), ("extension", C.c_int), ("evtype", C.c_int),
                ("cookie", C.c_uint), ("data", C.c_void_p)]


class _XIValuatorState(C.Structure):
    _fields_ = [("mask_len", C.c_int), ("mask", C.POINTER(C.c_ubyte)),
                ("values", C.POINTER(C.c_double))]


_XI_HEADER = [("type", C.c_int), ("serial", C.c_ulong), ("send_event", C.c_int),
              ("display", C.c_void_p), ("extension", C.c_int), ("evtype", C.c_int),
              ("time", C.c_ulong)]


class _XIRawEvent(C.Structure):
    _fields_ = _XI_HEADER + [("deviceid", C.c_int), ("sourceid", C.c_int),
                            ("detail", C.c_int), ("flags", C.c_int),
                            ("valuators", _XIValuatorState),
                            ("raw_values", C.POINTER(C.c_double))]


class _XIDeviceChangedEvent(C.Structure):
    _fields_ = _XI_HEADER + [("deviceid", C.c_int), ("sourceid", C.c_int),
                            ("reason", C.c_int), ("num_classes", C.c_int),
                            ("classes", C.c_void_p)]


class _XIEventMask(C.Structure):
    _fields_ = [("deviceid", C.c_int), ("mask_len", C.c_int),
                ("mask", C.POINTER(C.c_ubyte))]


class _XIAnyClassInfo(C.Structure):
    _fields_ = [("type", C.c_int), ("sourceid", C.c_int)]


class _XIKeyClassInfo(C.Structure):
    _fields_ = [("type", C.c_int), ("sourceid", C.c_int), ("num_keycodes", C.c_int),
                ("keycodes", C.POINTER(C.c_int))]


class _XIDeviceInfo(C.Structure):
    _fields_ = [("deviceid", C.c_int), ("name", C.c_void_p), ("use", C.c_int),
                ("attachment", C.c_int), ("enabled", C.c_int), ("num_classes", C.c_int),
                ("classes", C.POINTER(C.POINTER(_XIAnyClassInfo)))]


class _XModifierKeymap(C.Structure):
    _fields_ = [("max_keypermod", C.c_int), ("modifiermap", C.POINTER(C.c_ubyte))]


class _XkbState(C.Structure):
    _fields_ = [("group", C.c_ubyte), ("locked_group", C.c_ubyte),
                ("base_group", C.c_ushort), ("latched_group", C.c_ushort),
                ("mods", C.c_ubyte), ("base_mods", C.c_ubyte),
                ("latched_mods", C.c_ubyte), ("locked_mods", C.c_ubyte),
                ("compat_state", C.c_ubyte), ("grab_mods", C.c_ubyte),
                ("compat_grab_mods", C.c_ubyte), ("lookup_mods", C.c_ubyte),
                ("compat_lookup_mods", C.c_ubyte), ("ptr_buttons", C.c_ushort)]


class _XkbMods(C.Structure):
    _fields_ = [("mask", C.c_ubyte), ("real_mods", C.c_ubyte), ("vmods", C.c_ushort)]


class _XkbControls(C.Structure):
    _fields_ = [("mk_dflt_btn", C.c_ubyte), ("num_groups", C.c_ubyte),
                ("groups_wrap", C.c_ubyte), ("internal", _XkbMods), ("ignore_lock", _XkbMods),
                ("enabled_ctrls", C.c_uint)] + [
        (name, C.c_short if name == "mk_curve" else C.c_ushort) for name in (
            "repeat_delay", "repeat_interval", "slow_keys_delay", "debounce_delay",
            "mk_delay", "mk_interval", "mk_time_to_max", "mk_max_speed", "mk_curve",
            "ax_options", "ax_timeout", "axt_opts_mask", "axt_opts_values",
        )
    ] + [("axt_ctrls_mask", C.c_uint), ("axt_ctrls_values", C.c_uint),
         ("per_key_repeat", C.c_ubyte * 32)]


class _XkbDesc(C.Structure):
    _fields_ = [("dpy", C.c_void_p), ("flags", C.c_ushort), ("device_spec", C.c_ushort),
                ("min_key_code", C.c_ubyte), ("max_key_code", C.c_ubyte),
                ("ctrls", C.POINTER(_XkbControls))] + [
        (name, C.c_void_p) for name in ("server", "map", "indicators", "names", "compat", "geom")
    ]


class _XkbAnyEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("serial", C.c_ulong), ("send_event", C.c_int),
                ("display", C.c_void_p), ("time", C.c_ulong), ("xkb_type", C.c_int),
                ("device", C.c_int)]


class _XkbStateNotifyEvent(C.Structure):
    _fields_ = _XkbAnyEvent._fields_ + [
        ("changed", C.c_uint), ("group", C.c_int), ("base_group", C.c_int),
        ("latched_group", C.c_int), ("locked_group", C.c_int),
        ("mods", C.c_uint), ("base_mods", C.c_uint), ("latched_mods", C.c_uint),
        ("locked_mods", C.c_uint), ("compat_state", C.c_int),
        ("grab_mods", C.c_ubyte), ("compat_grab_mods", C.c_ubyte),
        ("lookup_mods", C.c_ubyte), ("compat_lookup_mods", C.c_ubyte),
        ("ptr_buttons", C.c_int), ("keycode", C.c_ubyte),
        ("event_type", C.c_char), ("req_major", C.c_char), ("req_minor", C.c_char),
    ]


class _XkbControlsNotifyEvent(C.Structure):
    _fields_ = _XkbAnyEvent._fields_ + [
        ("changed_ctrls", C.c_uint), ("enabled_ctrls", C.c_uint),
        ("enabled_ctrl_changes", C.c_uint), ("num_groups", C.c_int),
        ("keycode", C.c_ubyte), ("event_type", C.c_char),
        ("req_major", C.c_char), ("req_minor", C.c_char),
    ]


class _XEvent(C.Union):
    # XEvent is exactly 24 native longs; all our public ABI overlays fit it.
    _fields_ = [("type", C.c_int), ("cookie", _XGenericEventCookie),
                ("xkb", _XkbAnyEvent), ("state", _XkbStateNotifyEvent),
                ("controls", _XkbControlsNotifyEvent),
                ("pad", C.c_long * 24)]


_HANDLER_LOCK = threading.Lock()
_HANDLER_OWNER = None


def _bind(library, name, arguments, result):
    function = getattr(library, name)
    function.argtypes, function.restype = arguments, result


def _state(value) -> NativeState:
    return NativeState(**{name: int(getattr(value, name)) for name in (
        "group", "base_group", "latched_group", "locked_group", "mods",
        "base_mods", "latched_mods", "locked_mods", "lookup_mods",
    )})


class NativeX11Hotkeys:
    """One display and process-local Xlib handlers, owned by one helper thread."""

    def __init__(self, *, worker_process: bool = False, library_loader=None) -> None:
        self._worker_process = worker_process
        self._loader = library_loader or C.CDLL
        self._owner = None
        self._display = None
        self._xlib = self._xi = None
        self._old_error = self._old_io = None
        self._handlers_installed = False
        self._errors = []
        self._master = self._pointer = None
        self._sources = frozenset()
        self._xi_opcode = self._xkb_event = None

    def _guard(self, *, opened: bool = True) -> None:
        if self._owner is not None and self._owner != threading.get_ident():
            raise X11HotkeyError("x11_worker_thread_required")
        if opened and not self._display:
            raise X11HotkeyError("x11_connection_closed")

    def open(self, display_name: str) -> None:
        self._guard(opened=False)
        if not self._worker_process:
            raise X11HotkeyError("x11_worker_required")
        if (sys.platform != "linux" or C.sizeof(C.c_void_p) != 8
                or C.sizeof(C.c_ulong) != 8 or C.sizeof(C.c_int) != 4
                or sys.byteorder != "little"):
            raise X11HotkeyError("x11_session_unsupported")
        if (self._display or not isinstance(display_name, str) or not display_name
                or "\x00" in display_name or len(display_name) > 64):
            raise X11HotkeyError("x11_display_unavailable")
        global _HANDLER_OWNER
        with _HANDLER_LOCK:
            if _HANDLER_OWNER is not None:
                raise X11HotkeyError("x11_worker_required")
            _HANDLER_OWNER = self
        self._owner = threading.get_ident()
        try:
            self._xlib = self._loader("libX11.so.6")
            self._xi = self._loader("libXi.so.6")
            self._bind_libraries()
            self._install_handlers()
            self._display = self._xlib.XOpenDisplay(display_name.encode("ascii"))
            if not self._display:
                raise X11HotkeyError("x11_display_unavailable")
            opcode, event, error = C.c_int(), C.c_int(), C.c_int()
            if self._request(self._xlib.XQueryExtension, self._display, b"XWAYLAND",
                             C.byref(opcode), C.byref(event), C.byref(error)):
                raise X11HotkeyError("x11_session_unsupported")
            if not self._request(self._xlib.XQueryExtension, self._display, b"XInputExtension",
                                 C.byref(opcode), C.byref(event), C.byref(error)):
                raise X11HotkeyError("x11_xinput_unavailable")
            self._xi_opcode = opcode.value
            major, minor = C.c_int(2), C.c_int(1)
            if (self._request(self._xi.XIQueryVersion, self._display,
                              C.byref(major), C.byref(minor)) != 0
                    or (major.value, minor.value) < (2, 1)):
                raise X11HotkeyError("x11_xinput_unavailable")
            major, minor = C.c_int(1), C.c_int(0)
            if not self._request(self._xlib.XkbQueryExtension, self._display,
                                 C.byref(opcode), C.byref(event), C.byref(error),
                                 C.byref(major), C.byref(minor)):
                raise X11HotkeyError("x11_xkb_unavailable")
            self._xkb_event = event.value
            self._root = int(self._xlib.XDefaultRootWindow(self._display))
            self._fd = int(self._xlib.XConnectionNumber(self._display))
            if self._fd < 0 or not self._root:
                raise X11HotkeyError("x11_display_unavailable")
        except (OSError, AttributeError):
            self.close()
            raise X11HotkeyError("x11_native_library_missing") from None
        except BaseException:
            self.close()
            raise

    def _bind_libraries(self) -> None:
        d, i, u, p = C.c_void_p, C.c_int, C.c_ulong, C.POINTER
        xlib = {
            "XOpenDisplay": ([C.c_char_p], d), "XCloseDisplay": ([d], i),
            "XDefaultRootWindow": ([d], u), "XConnectionNumber": ([d], i),
            "XQueryExtension": ([d, C.c_char_p, p(i), p(i), p(i)], i),
            "XSetErrorHandler": ([d], d), "XSetIOErrorHandler": ([d], d),
            "XSync": ([d, i], i), "XFlush": ([d], i),
            "XEventsQueued": ([d, i], i), "XNextEvent": ([d, p(_XEvent)], i),
            "XGetEventData": ([d, p(_XGenericEventCookie)], i),
            "XFreeEventData": ([d, p(_XGenericEventCookie)], None),
            "XQueryKeymap": ([d, p(C.c_char)], i),
            "XDisplayKeycodes": ([d, p(i), p(i)], i),
            "XGetModifierMapping": ([d], p(_XModifierKeymap)),
            "XFreeModifiermap": ([p(_XModifierKeymap)], i),
            "XkbQueryExtension": ([d, p(i), p(i), p(i), p(i), p(i)], i),
            "XkbSelectEvents": ([d, C.c_uint, C.c_uint, C.c_uint], i),
            "XkbSelectEventDetails": ([d, C.c_uint, C.c_uint, u, u], i),
            "XkbGetState": ([d, C.c_uint, p(_XkbState)], i),
            "XkbGetMap": ([d, C.c_uint, C.c_uint], d),
            "XkbAllocKeyboard": ([], p(_XkbDesc)),
            "XkbGetControls": ([d, u, p(_XkbDesc)], i),
            "XkbTranslateKeyCode": ([d, C.c_ubyte, C.c_uint, p(C.c_uint), p(u)], i),
            "XkbFreeKeyboard": ([d, C.c_uint, i], None),
        }
        xi = {
            "XIQueryVersion": ([d, p(i), p(i)], i),
            "XIQueryDevice": ([d, i, p(i)], p(_XIDeviceInfo)),
            "XIFreeDeviceInfo": ([p(_XIDeviceInfo)], None),
            "XIGetClientPointer": ([d, u, p(i)], i),
            "XISelectEvents": ([d, u, p(_XIEventMask), i], i),
        }
        for name, (arguments, result) in xlib.items():
            _bind(self._xlib, name, arguments, result)
        for name, (arguments, result) in xi.items():
            _bind(self._xi, name, arguments, result)

    def _install_handlers(self) -> None:
        error_type = C.CFUNCTYPE(C.c_int, C.c_void_p, C.POINTER(_XErrorEvent))
        io_type = C.CFUNCTYPE(C.c_int, C.c_void_p)

        def protocol_error(_display, event):
            # Never issue an X request or event read inside an Xlib callback.
            if len(self._errors) < 16:
                self._errors.append(int(event.contents.error_code))
            return 0

        def io_error(_display):
            # Xlib forbids returning here.  Only this isolated helper exits.
            os._exit(74)

        self._error_callback, self._io_callback = error_type(protocol_error), io_type(io_error)
        self._old_error = self._xlib.XSetErrorHandler(C.cast(self._error_callback, C.c_void_p))
        self._old_io = self._xlib.XSetIOErrorHandler(C.cast(self._io_callback, C.c_void_p))
        self._handlers_installed = True

    def _check_errors(self) -> None:
        if self._errors:
            self._errors.clear()
            raise X11HotkeyError("x11_protocol_error")

    def _sync(self) -> None:
        self._guard()
        self._xlib.XSync(self._display, 0)
        self._check_errors()

    def _request(self, function, *arguments):
        value = function(*arguments)
        self._sync()
        return value

    def _topology(self) -> tuple[int, int, frozenset[int]]:
        count = C.c_int()
        devices = self._xi.XIQueryDevice(self._display, _ALL_DEVICES, C.byref(count))
        try:
            self._sync()
            if not devices or not 2 <= count.value <= MAX_DEVICES:
                raise X11HotkeyError("x11_topology_unsupported")
            records, seen = [], set()
            for index in range(count.value):
                value = devices[index]
                deviceid = int(value.deviceid)
                if (not 0 < deviceid <= 65535 or deviceid in seen
                        or not 0 <= value.num_classes <= _MAX_CLASSES):
                    raise X11HotkeyError("x11_topology_unsupported")
                seen.add(deviceid)
                if value.use in {_MASTER_KEYBOARD, _SLAVE_KEYBOARD} and value.enabled:
                    self._check_key_classes(value)
                records.append((deviceid, int(value.use), int(value.attachment), bool(value.enabled)))
            keyboards = [value for value in records if value[1] == _MASTER_KEYBOARD]
            pointers = [value for value in records if value[1] == _MASTER_POINTER]
            if len(keyboards) != 1 or len(pointers) != 1:
                raise X11HotkeyError("x11_topology_unsupported")
            keyboard, pointer = keyboards[0], pointers[0]
            # Restrict explicit XKB devices to the legacy protocol range.
            if (not keyboard[3] or not pointer[3] or keyboard[0] >= 128
                    or keyboard[2] != pointer[0] or pointer[2] != keyboard[0]):
                raise X11HotkeyError("x11_topology_unsupported")
            sources = frozenset(value[0] for value in records
                                if value[1] == _SLAVE_KEYBOARD and value[2] == keyboard[0] and value[3])
            if not sources:
                raise X11HotkeyError("x11_topology_unsupported")
            # An ambiguous read may establish an initially unset ClientPointer.
            # Only one pair exists here; assignment to an arbitrary other seat
            # is impossible.  The subsequent query still has to prove pairing.
            self._query_held()
            selected_pointer = C.c_int()
            if (not self._request(self._xi.XIGetClientPointer, self._display, 0,
                                  C.byref(selected_pointer)) or selected_pointer.value != pointer[0]):
                raise X11HotkeyError("x11_topology_unsupported")
            return keyboard[0], pointer[0], sources
        finally:
            if devices:
                self._xi.XIFreeDeviceInfo(devices)

    @staticmethod
    def _check_key_classes(device) -> None:
        if not device.num_classes or not device.classes:
            raise X11HotkeyError("x11_topology_unsupported")
        found = False
        for index in range(device.num_classes):
            info = device.classes[index]
            if not info:
                raise X11HotkeyError("x11_topology_unsupported")
            if info.contents.type != _KEY_CLASS:
                continue
            found = True
            key_class = C.cast(info, C.POINTER(_XIKeyClassInfo)).contents
            if not 0 < key_class.num_keycodes <= 248 or not key_class.keycodes:
                raise X11HotkeyError("x11_mapping_unsupported")
            if any(not 8 <= key_class.keycodes[number] <= MAX_KEYCODE
                   for number in range(key_class.num_keycodes)):
                raise X11HotkeyError("x11_mapping_unsupported")
        if not found:
            raise X11HotkeyError("x11_topology_unsupported")

    def prepare(self) -> NativeKeymap:
        self._guard()
        master, pointer, sources = self._topology()
        if any(source >= 128 for source in sources):
            raise X11HotkeyError("x11_controls_unsupported")
        if (self._master is not None
                and (self._master, self._pointer, self._sources) != (master, pointer, sources)):
            # Removing/reusing a numeric master requires a new helper display,
            # not subscriptions on an old identity that happens to look alike.
            raise X11HotkeyError("x11_topology_unsupported")
        self._master, self._pointer, self._sources = master, pointer, sources
        masks, buffers = [], []
        for deviceid, events in ((master, (_RAW_PRESS, _RAW_RELEASE, _DEVICE_CHANGED)),
                                 (_ALL_DEVICES, (_HIERARCHY_CHANGED, _DEVICE_CHANGED))):
            buffer = (C.c_ubyte * 2)()
            for event in events:
                buffer[event >> 3] |= 1 << (event & 7)
            buffers.append(buffer)
            masks.append(_XIEventMask(deviceid, len(buffer), buffer))
        native_masks = (_XIEventMask * len(masks))(*masks)
        if self._request(self._xi.XISelectEvents, self._display, self._root,
                         native_masks, len(masks)) != 0:
            raise X11HotkeyError("x11_xinput_unavailable")
        if (not self._request(self._xlib.XkbSelectEvents, self._display, master,
                             _XKB_SELECTED, _XKB_SELECTED)
                or not self._request(self._xlib.XkbSelectEventDetails, self._display,
                                     master, _XKB_STATE, _XKB_ALL_STATE, _XKB_ALL_STATE)):
            raise X11HotkeyError("x11_xkb_unavailable")
        for source in sorted(sources):
            # Source maps/actions/compat processing and controls all need
            # invalidation, independently of the master's frozen description.
            if (not self._request(self._xlib.XkbSelectEvents, self._display, source,
                                  _XKB_SOURCE_SELECTED, _XKB_SOURCE_SELECTED)):
                raise X11HotkeyError("x11_xkb_unavailable")
        for device in (master, *sorted(sources)):
            for event, details in ((_XKB_CONTROLS, _XKB_ALL_CONTROLS),
                                   (_XKB_MAP, _XKB_ALL_MAP), (_XKB_COMPAT, _XKB_ALL_COMPAT)):
                if not self._request(self._xlib.XkbSelectEventDetails, self._display,
                                     device, event, details, details):
                    raise X11HotkeyError("x11_xkb_unavailable")
        controls = tuple(self._read_controls(device) for device in (master, *sorted(sources)))
        return self._read_keymap(master, pointer, sources, controls)

    def _read_controls(self, device: int) -> NativeControls:
        self._guard()
        # The explicitly supported XKB device range must cover every source,
        # not just the master. Never substitute master controls for a slave.
        if not 0 < device < 128:
            raise X11HotkeyError("x11_controls_unsupported")
        keyboard = self._xlib.XkbAllocKeyboard()
        try:
            if not keyboard:
                raise X11HotkeyError("x11_xkb_unavailable")
            keyboard.contents.dpy, keyboard.contents.device_spec = self._display, device
            status = self._xlib.XkbGetControls(self._display, _XKB_QUERY_CONTROLS, keyboard)
            self._sync()
            if status != 0 or not keyboard.contents.ctrls:
                raise X11HotkeyError("x11_xkb_unavailable")
            value = keyboard.contents.ctrls.contents
            if not 1 <= value.num_groups <= 4:
                raise X11HotkeyError("x11_controls_unsupported")
            return NativeControls(device, int(value.enabled_ctrls), int(value.internal.mask),
                                  int(value.internal.real_mods), int(value.internal.vmods),
                                  int(value.num_groups), int(value.groups_wrap))
        finally:
            if keyboard:
                # XkbGetControls owns/allocates ctrls inside this description;
                # freeAll frees both it and the owning keyboard, also on error.
                self._xlib.XkbFreeKeyboard(keyboard, 0, 1)

    def _modifier_map(self) -> dict[int, int]:
        mapping = self._xlib.XGetModifierMapping(self._display)
        try:
            self._sync()
            if (not mapping or not 0 <= mapping.contents.max_keypermod <= 248
                    or mapping.contents.max_keypermod and not mapping.contents.modifiermap):
                raise X11HotkeyError("x11_mapping_unsupported")
            result = {}
            for modifier in range(8):
                for index in range(mapping.contents.max_keypermod):
                    code = int(mapping.contents.modifiermap[modifier * mapping.contents.max_keypermod + index])
                    if code:
                        if not 8 <= code <= MAX_KEYCODE:
                            raise X11HotkeyError("x11_mapping_unsupported")
                        result[code] = result.get(code, 0) | (1 << modifier)
            return result
        finally:
            if mapping:
                self._xlib.XFreeModifiermap(mapping)

    def _read_keymap(self, master, pointer, sources, controls=()) -> NativeKeymap:
        self._guard()
        minimum, maximum = C.c_int(), C.c_int()
        self._request(self._xlib.XDisplayKeycodes, self._display, C.byref(minimum), C.byref(maximum))
        if not 8 <= minimum.value <= maximum.value <= MAX_KEYCODE:
            raise X11HotkeyError("x11_mapping_unsupported")
        modifiers = self._modifier_map()
        # ALL client/server components include computed actions and behaviors.
        # Explicit selected-device reads avoid Xlib's cached core-map assumptions.
        keyboard = self._xlib.XkbGetMap(self._display, _XKB_ALL_MAP, master)
        try:
            self._sync()
            if not keyboard:
                raise X11HotkeyError("x11_xkb_unavailable")
            master_map = copy_keymap(C.cast(keyboard, C.POINTER(_XkbDesc)).contents, master)
            if (master_map.minimum != minimum.value or master_map.maximum != maximum.value
                    or any(key.modifier_mask != modifiers.get(key.keycode, 0) for key in master_map.keys)):
                raise X11HotkeyError("x11_mapping_unsupported")

            def lookup(keycode, group, state):
                remaining, symbol = C.c_uint(), C.c_ulong()
                found = self._xlib.XkbTranslateKeyCode(keyboard, keycode,
                                                      state | (group << 13),
                                                      C.byref(remaining), C.byref(symbol))
                return int(symbol.value) if found else 0

            plain = {code: tuple(lookup(code, group, 0) for group in range(4))
                     for code in range(minimum.value, maximum.value + 1)}

            def role_mask(required):
                values = {modifiers.get(code, 0) for code, groups in plain.items()
                          if any(symbol in required for symbol in groups)}
                if not values:
                    return 0
                if len(values) != 1:
                    raise X11HotkeyError("x11_mapping_unsupported")
                return next(iter(values))

            alt_mask = role_mask({0xFFE9, 0xFFEA})
            caps_mask = role_mask({0xFFE5})
            num_mask = role_mask({0xFF7F})
            if not alt_mask:
                raise X11HotkeyError("x11_mapping_unsupported")
            locks = (0, caps_mask, num_mask, caps_mask | num_mask)
            keys = tuple(NativeKey(code, modifiers.get(code, 0), tuple(
                tuple(tuple(lookup(code, group, lock
                                  | (1 if logical & SHIFT else 0)
                                  | (4 if logical & CONTROL else 0)
                                  | (alt_mask if logical & ALT else 0))
                            for logical in range(8)) for lock in locks)
                for group in range(4))) for code in plain)
            self._sync()
        finally:
            if keyboard:
                self._xlib.XkbFreeKeyboard(keyboard, 0, 1)
        maps, used = [master_map], master_map.units
        for source in sorted(sources):
            keyboard = self._xlib.XkbGetMap(self._display, _XKB_ALL_MAP, source)
            try:
                self._sync()
                if not keyboard:
                    raise X11HotkeyError("x11_xkb_unavailable")
                source_map = copy_keymap(C.cast(keyboard, C.POINTER(_XkbDesc)).contents, source,
                                        budget=MAX_MAP_UNITS - used)
                used += source_map.units
                maps.append(source_map)
            finally:
                if keyboard:
                    self._xlib.XkbFreeKeyboard(keyboard, 0, 1)
        return NativeKeymap(master, pointer, sources, keys, alt_mask, caps_mask, num_mask,
                            controls, tuple(maps))

    def _query_held(self) -> frozenset[int]:
        keys = (C.c_char * 32)()
        if not self._xlib.XQueryKeymap(self._display, keys):
            raise X11HotkeyError("x11_state_unproven")
        raw = bytes(keys)
        return frozenset(code for code in range(256) if raw[code >> 3] & (1 << (code & 7)))

    def _query_state(self) -> NativeState:
        value = _XkbState()
        if self._xlib.XkbGetState(self._display, self._master, C.byref(value)) != 0:
            raise X11HotkeyError("x11_state_unproven")
        self._check_errors()
        return _state(value)

    def _wait(self, timeout: float) -> None:
        self._guard()
        self._xlib.XFlush(self._display)
        self._check_errors()
        if not self._xlib.XEventsQueued(self._display, 1) and timeout:
            try:
                select.select([self._fd], [], [], timeout)
            except (OSError, ValueError):
                raise X11HotkeyError("x11_native_failed") from None

    def events(self, timeout: float) -> NativeBatch:
        self._wait(timeout)
        self._sync()
        return NativeBatch(events=tuple(self._drain()))

    def idle_batch(self, timeout: float) -> NativeBatch:
        self._wait(timeout)
        self._sync()
        before = self._drain()
        held = self._query_held()
        state = self._query_state()
        self._sync()
        after = self._drain(budget=MAX_EVENTS - len(before))
        # A key or state event across the separate keymap/state reads defeats
        # the idle proof.  Never assign its current snapshot to buffered raw
        # keys or synthesize a per-source baseline from an aggregate bitset.
        settled = (not any(event.kind in {"press", "release", "state", "mapping", "controls", "device", "hierarchy"}
                           for event in after)
                   and not any(event.kind in {"mapping", "controls", "device", "hierarchy"} for event in before))
        return NativeBatch(tuple(before + after), held, state, settled)

    def _drain(self, *, budget: int = MAX_EVENTS) -> list[NativeEvent]:
        result, consumed = [], 0
        while self._xlib.XEventsQueued(self._display, 1):
            if consumed >= budget:
                raise X11HotkeyError("x11_event_budget_exceeded")
            event = _XEvent()
            self._xlib.XNextEvent(self._display, C.byref(event))
            consumed += 1
            value = self._decode(event)
            if value is not None:
                result.append(value)
        self._check_errors()
        return result

    def _decode(self, event: _XEvent) -> NativeEvent | None:
        if event.type == _MAPPING_NOTIFY:
            return NativeEvent("mapping")
        if event.type == self._xkb_event:
            if event.xkb.send_event:
                raise X11HotkeyError("x11_state_unproven")
            if event.xkb.xkb_type == _XKB_CONTROLS:
                # Preserve an unexpected device identity for the matcher to
                # reject, rather than quietly publishing actions beside it.
                return NativeEvent("controls", int(event.xkb.device))
            if event.xkb.xkb_type in {0, _XKB_MAP, _XKB_COMPAT}:
                return NativeEvent("mapping", int(event.xkb.device))
            if event.xkb.device != self._master:
                return None
            if event.xkb.xkb_type == _XKB_STATE:
                return NativeEvent("state", self._master, keycode=int(event.state.keycode),
                                   state=_state(event.state), time=int(event.state.time),
                                   event_type=event.state.event_type[0])
            return NativeEvent("mapping", self._master)
        if event.type != _GENERIC_EVENT or event.cookie.extension != self._xi_opcode:
            return None
        cookie = event.cookie
        if cookie.evtype not in {_RAW_PRESS, _RAW_RELEASE, _HIERARCHY_CHANGED, _DEVICE_CHANGED}:
            return None
        if not self._xlib.XGetEventData(self._display, C.byref(cookie)):
            raise X11HotkeyError("x11_state_unproven")
        try:
            if not cookie.data or cookie.send_event:
                raise X11HotkeyError("x11_state_unproven")
            if cookie.evtype == _HIERARCHY_CHANGED:
                # Requery only during explicit rearm.  Never trust old IDs
                # following hierarchy removal/reattachment/numeric reuse.
                return NativeEvent("hierarchy")
            if cookie.evtype == _DEVICE_CHANGED:
                value = C.cast(cookie.data, C.POINTER(_XIDeviceChangedEvent)).contents
                if value.deviceid != self._master and value.deviceid not in self._sources:
                    return None
                return NativeEvent("device", int(value.deviceid), int(value.sourceid))
            value = C.cast(cookie.data, C.POINTER(_XIRawEvent)).contents
            if value.deviceid != self._master:
                return None
            if (value.send_event or value.extension != self._xi_opcode or value.evtype != cookie.evtype
                    or not 0 <= value.valuators.mask_len <= 32):
                raise X11HotkeyError("x11_state_unproven")
            return NativeEvent("press" if cookie.evtype == _RAW_PRESS else "release",
                               int(value.deviceid), int(value.sourceid), int(value.detail), int(value.flags),
                               time=int(value.time), event_type=2 if cookie.evtype == _RAW_PRESS else 3)
        finally:
            self._xlib.XFreeEventData(self._display, C.byref(cookie))

    def close(self) -> None:
        self._guard(opened=False)
        global _HANDLER_OWNER
        try:
            if self._display and self._xlib is not None:
                self._xlib.XCloseDisplay(self._display)
        finally:
            self._display = None
            if self._handlers_installed:
                self._xlib.XSetErrorHandler(self._old_error)
                self._xlib.XSetIOErrorHandler(self._old_io)
            self._handlers_installed = False
            self._master = self._pointer = None
            self._sources = frozenset()
            self._xlib = self._xi = None
            self._owner = None
            with _HANDLER_LOCK:
                if _HANDLER_OWNER is self:
                    _HANDLER_OWNER = None
