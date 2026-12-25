"""X11 requests from inside a host program, through libxcb and the standard library.

Xlib reports a protocol error to one process-wide handler whose default ends the
process, and it ends the process itself when the X server goes away. That is
acceptable in a private helper (``screph_capture.x11_connection``), not in the
program that uses the libraries. libxcb returns both as results of the request,
is safe to use from several threads, and is present wherever libX11 is. Requests
are packed here as the protocol documents define them, so no binding package or
per-extension library is needed.

Wayland has no counterpart of this module: it gives a client neither the global
pointer position, nor other clients' windows, nor input that is not its own.
"""
from __future__ import annotations

import ctypes as C
from dataclasses import dataclass, field
import os
import struct
import sys
import threading

ATOM, CARDINAL, INTEGER, WINDOW = 4, 6, 19, 33
BAD_WINDOW = 3
_CHECKED = 1
_GENERIC_EVENT = 35
_CONNECT_ERRORS = {1: "the server refused the connection or is not running", 2: "an extension is not supported",
                   3: "out of memory", 4: "a request was too long", 5: "DISPLAY is not a display address",
                   6: "the server has no such screen"}


class X11Error(RuntimeError):
    """The X server cannot be used: missing library, refused or lost connection, missing extension."""


class X11RequestError(X11Error):
    """The server answered one request with an error; the connection stays usable."""

    def __init__(self, code: int, resource: int, major: int, minor: int):
        self.code, self.resource = code, resource
        super().__init__(f"X11 request {major}.{minor} failed with error {code} for resource 0x{resource:x}")


@dataclass(frozen=True, slots=True)
class X11Visual:
    visual_id: int
    visual_class: int
    red_mask: int
    green_mask: int
    blue_mask: int


@dataclass(frozen=True, slots=True)
class X11Screen:
    root: int
    root_visual: X11Visual
    root_depth: int
    width: int
    height: int
    default_colormap: int
    min_keycode: int
    max_keycode: int
    # depth -> (bits per pixel, scanline pad in bits)
    formats: dict = field(hash=False)
    lsb_first: bool = True


def parse_setup(data: bytes, screen_index: int) -> X11Screen:
    """Read the connection setup the server sent; only the fields used by the libraries."""
    vendor, = struct.unpack_from("<H", data, 24)
    screens, format_count, byte_order = data[28], data[29], data[30]
    min_keycode, max_keycode = data[34], data[35]
    offset = 40 + (vendor + 3) // 4 * 4
    formats = {}
    for _ in range(format_count):
        depth, bits, pad = struct.unpack_from("<BBB", data, offset)
        formats[depth] = (bits, pad)
        offset += 8
    if not 0 <= screen_index < screens:
        raise X11Error(f"The X server has no screen {screen_index}")
    for index in range(screens):
        root, colormap, _white, _black, _masks, width, height = struct.unpack_from("<IIIIIHH", data, offset)
        root_visual, = struct.unpack_from("<I", data, offset + 32)
        root_depth, depth_count = data[offset + 38], data[offset + 39]
        offset += 40
        visual = None
        for _ in range(depth_count):
            visual_count, = struct.unpack_from("<H", data, offset + 2)
            offset += 8
            for _ in range(visual_count):
                visual_id, visual_class, _bits, _entries, red, green, blue = struct.unpack_from("<IBBHIII", data, offset)
                if visual_id == root_visual:
                    visual = X11Visual(visual_id, visual_class, red, green, blue)
                offset += 24
        if index == screen_index:
            if visual is None:
                raise X11Error("The X server did not describe its root visual")
            return X11Screen(root, visual, root_depth, width, height, colormap, min_keycode, max_keycode,
                             formats, byte_order == 0)
    raise X11Error("The X server did not describe its screen")


class _Request(C.Structure):  # xcb_protocol_request_t
    _fields_ = [("count", C.c_size_t), ("ext", C.c_void_p), ("opcode", C.c_uint8), ("isvoid", C.c_uint8)]


class _Vector(C.Structure):  # struct iovec
    _fields_ = [("base", C.c_void_p), ("length", C.c_size_t)]


class _Cookie(C.Structure):
    _fields_ = [("sequence", C.c_uint)]


_LIBRARY = None


def _library():
    global _LIBRARY
    if _LIBRARY is not None:
        return _LIBRARY
    if not sys.platform.startswith("linux"):
        raise X11Error("X11 requests require Linux")
    try:
        xcb, libc = C.CDLL("libxcb.so.1"), C.CDLL(None)
    except OSError as exc:
        raise X11Error("libxcb.so.1 is not installed (Debian/Ubuntu package libxcb1)") from exc
    pointer = C.c_void_p
    for name, arguments, result in (
            ("xcb_connect", [C.c_char_p, C.POINTER(C.c_int)], pointer),
            ("xcb_disconnect", [pointer], None),
            ("xcb_connection_has_error", [pointer], C.c_int),
            ("xcb_get_file_descriptor", [pointer], C.c_int),
            ("xcb_get_setup", [pointer], pointer),
            ("xcb_generate_id", [pointer], C.c_uint32),
            ("xcb_flush", [pointer], C.c_int),
            ("xcb_send_request", [pointer, C.c_int, C.POINTER(_Vector), C.POINTER(_Request)], C.c_uint),
            ("xcb_wait_for_reply", [pointer, C.c_uint, C.POINTER(pointer)], pointer),
            ("xcb_request_check", [pointer, _Cookie], pointer),
            ("xcb_poll_for_event", [pointer], pointer)):
        function = getattr(xcb, name)
        function.argtypes, function.restype = arguments, result
    libc.free.argtypes, libc.free.restype = [pointer], None
    _LIBRARY = xcb, libc
    return _LIBRARY


class X11Connection:
    """One connection with blocking requests, usable from any thread.

    Requests of several threads take turns, so ``close`` can never release the
    connection under a request that is still waiting for its reply.
    """

    def __init__(self, display: str | None = None):
        self._xcb, self._libc = _library()
        index = C.c_int()
        handle = self._xcb.xcb_connect(display.encode() if display else None, C.byref(index))
        failure = self._xcb.xcb_connection_has_error(handle)
        if failure:
            self._xcb.xcb_disconnect(handle)
            raise X11Error(f"Cannot open the X11 display {display or os.environ.get('DISPLAY', '')!r}: "
                           f"{_CONNECT_ERRORS.get(failure, failure)}; check DISPLAY and XAUTHORITY")
        self._handle = handle
        self._atoms: dict[str, int] = {}
        self._atom_names: dict[int, str] = {}
        self._extensions: dict[str, tuple[int, int, int] | None] = {}
        self._lock = threading.RLock()
        setup = self._xcb.xcb_get_setup(handle)
        length = struct.unpack("<H", C.string_at(setup + 6, 2))[0]
        self.screen = parse_setup(C.string_at(setup, 8 + 4 * length), index.value)
        self.root = self.screen.root

    def fileno(self) -> int:
        with self._lock:
            return self._xcb.xcb_get_file_descriptor(self._open())

    def _open(self):
        if self._handle is None:
            raise X11Error("The X11 connection is closed")
        return self._handle

    def _take(self, pointer, size: int) -> bytes:
        try:
            return C.string_at(pointer, size)
        finally:
            self._libc.free(pointer)

    def _raise_error(self, pointer, major, minor):
        error = self._take(pointer, 32)
        raise X11RequestError(error[1], struct.unpack_from("<I", error, 4)[0], major, minor)

    def request(self, opcode: int, body: bytes = b"", *, data: int = 0, reply: bool = True) -> bytes | None:
        """Send one request; return its whole reply, or None after the server accepted a void one.

        ``data`` is the second header byte: the minor opcode of an extension.
        """
        packet = struct.pack("<BBH", opcode, data, 0) + body
        packet += bytes(-len(packet) % 4)
        buffer = C.create_string_buffer(packet, len(packet))
        # libxcb writes into the two entries before the first one and expects a
        # second entry for padding, as its generated request functions pass it.
        vector = (_Vector * 4)()
        vector[2] = _Vector(C.addressof(buffer), len(packet))
        description = _Request(2, None, opcode, 0 if reply else 1)
        with self._lock:
            handle = self._open()
            sequence = self._xcb.xcb_send_request(handle, _CHECKED, C.byref(vector[2]), C.byref(description))
            if not sequence:
                raise X11Error("The X11 connection was lost")
            if not reply:
                error = self._xcb.xcb_request_check(handle, _Cookie(sequence))
                if error:
                    self._raise_error(error, opcode, data)
                if self._xcb.xcb_connection_has_error(handle):
                    raise X11Error("The X11 connection was lost")
                return None
            error = C.c_void_p()
            result = self._xcb.xcb_wait_for_reply(handle, sequence, C.byref(error))
        if error.value:
            self._raise_error(error.value, opcode, data)
        if not result:
            raise X11Error("The X11 connection was lost")
        length, = struct.unpack("<I", C.string_at(result + 4, 4))
        return self._take(result, 32 + 4 * length)

    def _query_extension(self, name: str) -> tuple[int, int, int] | None:
        if name not in self._extensions:
            raw = name.encode("ascii")
            reply = self.request(98, struct.pack("<HH", len(raw), 0) + raw)  # QueryExtension
            self._extensions[name] = (reply[9], reply[10], reply[11]) if reply[8] else None
        return self._extensions[name]

    def has_extension(self, name: str) -> bool:
        return self._query_extension(name) is not None

    def extension(self, name: str) -> int:
        """Major opcode of an extension the server must have."""
        value = self._query_extension(name)
        if value is None:
            raise X11Error(f"The X server has no {name} extension")
        return value[0]

    def atom(self, name: str) -> int:
        value = self._atoms.get(name)
        if value is None:
            raw = name.encode("ascii")
            reply = self.request(16, struct.pack("<HH", len(raw), 0) + raw)  # InternAtom
            value, = struct.unpack_from("<I", reply, 8)
            self._atoms[name] = value
        return value

    def atom_name(self, atom: int) -> str:
        value = self._atom_names.get(atom)
        if value is None:
            reply = self.request(17, struct.pack("<I", atom))  # GetAtomName
            length, = struct.unpack_from("<H", reply, 8)
            value = self._atom_names[atom] = reply[32:32 + length].decode("utf-8", "replace")
        return value

    def get_property(self, window: int, name: str, kind: int = 0, *, maximum: int = 65536):
        """Property value: a tuple of integers (format 32), bytes (format 8), or None when absent."""
        reply = self.request(20, struct.pack("<IIIII", window, self.atom(name), kind, 0, (maximum + 3) // 4))
        width = reply[1]
        actual, _remaining, count = struct.unpack_from("<III", reply, 8)
        if not actual or (kind and actual != kind):
            return None
        if width == 32:
            return struct.unpack_from(f"<{count}I", reply, 32)
        if width == 16:
            return struct.unpack_from(f"<{count}H", reply, 32)
        return reply[32:32 + count]

    def generate_id(self) -> int:
        with self._lock:
            return self._xcb.xcb_generate_id(self._open())

    def poll_event(self) -> bytes | None:
        """The next event in wire layout, without waiting; None when there is none."""
        with self._lock:
            handle = self._open()
            pointer = self._xcb.xcb_poll_for_event(handle)
            if not pointer:
                if self._xcb.xcb_connection_has_error(handle):
                    raise X11Error("The X11 connection was lost")
                return None
        head = C.string_at(pointer, 32)
        if head[0] & 0x7F != _GENERIC_EVENT:
            self._libc.free(pointer)
            return head
        # libxcb inserts its 32-bit sequence number between the header and the rest.
        length, = struct.unpack_from("<I", head, 4)
        return head + self._take(pointer, 36 + 4 * length)[36:]

    def close(self) -> None:
        with self._lock:
            handle, self._handle = self._handle, None
            if handle is not None:
                self._xcb.xcb_disconnect(handle)


def monitors(x11: X11Connection) -> list[tuple[str, tuple[int, int, int, int], bool]]:
    """(name, (left, top, width, height), primary) of every active monitor, from RandR 1.5."""
    randr = x11.extension("RANDR")
    version = struct.unpack_from("<II", x11.request(randr, struct.pack("<II", 1, 5), data=0), 8)
    if version < (1, 5):
        raise X11Error("The X server lacks RandR 1.5 monitor support")
    reply = x11.request(randr, struct.pack("<II", x11.root, 1), data=42)  # RRGetMonitors
    count, = struct.unpack_from("<I", reply, 12)
    offset, result = 32, []
    for _ in range(count):
        name, primary, _automatic, outputs, *rect = struct.unpack_from("<IBBHhhHH", reply, offset)
        offset += 24 + 4 * outputs
        if not name or not rect[2] or not rect[3]:
            raise X11Error("The X server reported an invalid monitor layout")
        result.append((x11.atom_name(name), tuple(rect), bool(primary)))
    if not result or len({name for name, _rect, _primary in result}) != len(result):
        raise X11Error("The X server did not report an unambiguous monitor layout")
    return result
