"""Desktop frames of an X11 session: shared memory, the plain reply, formats, limits and timestamps."""
from __future__ import annotations

import struct
import sys
import time
from types import SimpleNamespace

import pytest

from screph_capture import desktop_capture_session, shared_frame, x11_desktop_backend as module
from screph_capture.contracts import CaptureBackendUnavailableError, CaptureTargetUnavailableError, PhysicalRect
from screph_process import linux_x11, platform_support
from screph_process.linux_x11 import X11Error, X11RequestError
from tests.test_linux_x11_input import RECORDED

RECT = PhysicalRect(-2, 1, 3, 2)
SHM = 130


class Block:
    """Plain memory in place of a System V segment."""

    def __init__(self, size):
        self.shm_id, self.size, self.memory = 65, size, bytearray(size)
        self.buf = memoryview(self.memory)
        self.closed = False

    def close(self):
        self.buf.release()
        self.closed = True


class Server:
    """A desktop whose pixel (x, y) is B=x, G=y, R=7, X=0; records what it is asked."""

    def __init__(self, *, shared=True, attach_error=None, screen=None):
        self.screen = screen or linux_x11.parse_setup(RECORDED["setup"], 0)
        self.root = self.screen.root
        self.shared, self.attach_error = shared, attach_error
        self.blocks, self.calls, self.closed = [], [], False

    def has_extension(self, name):
        assert name == "MIT-SHM"
        return self.shared

    def extension(self, _name):
        return SHM

    def generate_id(self):
        return 0x600001

    def create_block(self, size):
        self.blocks.append(Block(size))
        return self.blocks[-1]

    def pixels(self, left, top, width, height):
        if width > 100:
            return bytes(width * height * 4)
        return b"".join(bytes([x & 0xFF, y & 0xFF, 7, 0]) for y in range(top, top + height) for x in range(left, left + width))

    def request(self, opcode, body=b"", *, data=0, reply=True):
        self.calls.append((opcode, data))
        if (opcode, data) == (SHM, 1):
            assert struct.unpack("<IIB3x", body) == (0x600001, 65, 0)
            if self.attach_error:
                raise self.attach_error
        elif (opcode, data) == (SHM, 4):
            root, *box, planes, kind, segment, offset = struct.unpack("<IhhHHIB3xII", body)
            assert (root, planes, kind, segment, offset) == (self.root, 0xFFFFFFFF, 2, 0x600001, 0)
            pixels = self.pixels(*box)
            self.blocks[-1].memory[:len(pixels)] = pixels
            return struct.pack("<BBHIII16x", 1, 24, 0, 0, 33, len(pixels))
        elif opcode == 73:
            root, *box, _planes = struct.unpack("<IhhHHI", body)
            pixels = self.pixels(*box)
            return struct.pack("<BBHII20x", 1, 24, 0, len(pixels) // 4, 33) + pixels
        else:
            assert (opcode, data) == (SHM, 2)

    def close(self):
        self.closed = True


EXPECTED = b"".join(bytes([x & 0xFF, y, 7, 255]) for y in (1, 2) for x in (-2, -1, 0))


@pytest.fixture
def x11_session(monkeypatch):
    monkeypatch.setattr(module, "is_linux_x11_session", lambda: True)


def backend_on(server):
    return module.X11DesktopCaptureBackend(
        reader_factory=lambda: module.X11ScreenReader(lambda: server, shared_memory=server.create_block))


def test_shared_frames_are_opaque_owned_and_reuse_one_segment(x11_session):
    server = Server()
    backend = backend_on(server)
    before = time.monotonic_ns()
    first = backend.capture_rect(RECT)
    second = backend.capture_rect(PhysicalRect(0, 0, 2, 2))
    assert first.pixels == EXPECTED and isinstance(first.pixels, bytes)
    assert (first.width, first.height, first.stride, first.sequence, second.sequence) == (3, 2, 12, 1, 2)
    assert first.source_id == "-2,1,3,2" and before <= first.captured_at_ns <= time.monotonic_ns()
    assert server.calls == [(SHM, 1), (SHM, 4), (SHM, 4)] and len(server.blocks) == 1
    backend.capture_rect(PhysicalRect(0, 0, 4, 4))  # larger than the segment
    assert server.calls[3:] == [(SHM, 2), (SHM, 1), (SHM, 4)] and server.blocks[0].closed
    backend.close()
    assert server.calls[-1] == (SHM, 2) and server.blocks[1].closed and server.closed


@pytest.mark.parametrize("server", [Server(shared=False), Server(attach_error=X11RequestError(10, 65, SHM, 1))],
                         ids=("no extension", "foreign memory"))
def test_pixels_come_through_the_connection_when_memory_cannot_be_shared(x11_session, server):
    backend = backend_on(server)
    assert backend.capture_rect(RECT).pixels == backend.capture_rect(RECT).pixels == EXPECTED
    assert [call for call in server.calls if call[0] == 73] == [(73, 2)] * 2
    assert server.calls.count((SHM, 1)) == (1 if server.attach_error else 0)  # a refused attachment is not retried
    assert all(block.closed for block in server.blocks)
    backend.close()


def test_packed_24_bit_desktop_is_converted_with_its_row_padding(x11_session):
    screen = linux_x11.parse_setup(RECORDED["setup"], 0)
    screen.formats[24] = (24, 32)
    server = Server(shared=False, screen=screen)
    server.pixels = lambda left, top, width, height: (bytes([1, 2, 3]) * width).ljust((width * 3 + 3) // 4 * 4, b"\xee") * height
    backend = backend_on(server)
    assert backend.capture_rect(RECT).pixels == bytes([1, 2, 3, 255]) * 6
    backend.close()


def test_time_is_taken_before_the_read(x11_session, monkeypatch):
    server = Server()
    order = []
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic_ns=lambda: order.append("time") or 5))
    read = server.pixels
    server.pixels = lambda *box: order.append("read") or read(*box)
    backend = backend_on(server)
    assert backend.capture_rect(RECT).captured_at_ns == 5 and order == ["time", "read"]
    backend.close()


def test_region_outside_the_desktop_and_oversized_region_are_unavailable(x11_session):
    server = Server()
    backend = backend_on(server)
    server.pixels = lambda *_box: (_ for _ in ()).throw(X11RequestError(8, 570, SHM, 4))
    with pytest.raises(CaptureTargetUnavailableError, match="X11 не смог захватить область"):
        backend.capture_rect(RECT)
    with pytest.raises(CaptureTargetUnavailableError, match="budget"):
        backend.capture_rect(PhysicalRect(0, 0, 30000, 30000))
    backend.close()


def test_unavailable_session_or_server_is_reported_before_any_read(monkeypatch):
    def refuse():
        raise X11Error("refused")

    backend = module.X11DesktopCaptureBackend(reader_factory=refuse)
    monkeypatch.setattr(module, "is_linux_x11_session", lambda: False)
    with pytest.raises(CaptureBackendUnavailableError):
        backend.capture_rect(RECT)
    monkeypatch.setattr(module, "is_linux_x11_session", lambda: True)
    with pytest.raises(CaptureBackendUnavailableError, match="refused"):
        backend.capture_rect(RECT)
    backend.close()


def test_x11_is_the_linux_default_and_exists_only_there(monkeypatch):
    monkeypatch.setattr(desktop_capture_session, "supports_screen_capture", lambda: True)
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    assert platform_support.default_desktop_capture_backend() == "x11"
    assert desktop_capture_session.desktop_backend_factory("x11") is module.X11DesktopCaptureBackend
    monkeypatch.setattr(platform_support, "current_platform", lambda: "windows")
    assert platform_support.default_desktop_capture_backend() == "windows-capture-desktop"
    with pytest.raises(CaptureBackendUnavailableError, match="Linux"):
        desktop_capture_session.desktop_backend_factory("x11")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="System V shared memory of Linux")
def test_system_v_block_disappears_with_its_last_user():
    writer, reader = shared_frame.SharedFrameWriter(), shared_frame.SharedFrameReader()
    described = writer.descriptor(writer.store(b"pixels"))
    assert described["name"].startswith("screph-sysv-") and reader.read(described) == b"pixels"
    writer.close()
    assert reader.read(described) == b"pixels"  # still mapped by the reader
    reader.close()
    with pytest.raises(shared_frame.SharedFrameError):
        shared_frame.SharedFrameReader().read(described)
