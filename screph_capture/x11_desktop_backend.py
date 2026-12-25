"""Desktop regions and monitors of an X11 session, read from the root window.

The X server writes the pixels into shared memory (MIT-SHM). Where it cannot
share memory with this process they travel through the connection instead.
"""

from __future__ import annotations

import struct
import time

from screph_process.linux_x11 import X11Connection, X11Error, X11RequestError
from screph_process.platform_support import is_linux_x11_session, screen_capture_unavailable_reason

from .contracts import (CaptureBackendUnavailableError, CaptureCapabilities, CaptureTargetUnavailableError,
                        PhysicalRect)
from .mss_backend import MssRegionCaptureBackend
from .window_contracts import MAX_WINDOW_FRAME_BYTES
from .x11_pixels import X11PixelsError, XImageLayout, convert_ximage, is_opaque_bgrx, make_opaque, validate_layout
from screph_process.messages import translate

_ALL_PLANES, _ZPIXMAP = 0xFFFFFFFF, 2


class X11ScreenReader:
    """One connection and one shared segment, both used on the capture thread only."""

    def __init__(self, connection_factory=X11Connection, *, shared_memory=None):
        if shared_memory is None:
            from .sysv_shared_memory import SysVBlock
            shared_memory = SysVBlock.create
        self._x11 = connection_factory()
        self._create_block = shared_memory
        self._block = self._segment = None
        self.shared = self._x11.has_extension("MIT-SHM")

    def _share(self, size: int) -> bool:
        if self._block is not None and self._block.size >= size:
            return True
        self._release()
        self._block = self._create_block(size)
        segment = self._x11.generate_id()
        try:
            self._x11.request(self._x11.extension("MIT-SHM"),
                              struct.pack("<IIB3x", segment, self._block.shm_id, 0), data=1, reply=False)  # ShmAttach
        except X11RequestError:
            self._release()
            self.shared = False  # Another machine or IPC namespace.
            return False
        self._segment = segment
        return True

    def grab(self, rect: PhysicalRect) -> bytes:
        """Tightly packed opaque BGRA8 of a rectangle of the desktop."""
        screen, x11 = self._x11.screen, self._x11
        bits, pad = screen.formats[screen.root_depth]
        visual = screen.root_visual
        stride = (rect.width * bits + pad - 1) // pad * pad // 8
        layout = XImageLayout(rect.width, rect.height, bits, stride, 0 if screen.lsb_first else 1,
                              visual.red_mask, visual.green_mask, visual.blue_mask, screen.root_depth)
        size = validate_layout(layout)
        box = struct.pack("<IhhHHI", x11.root, rect.left, rect.top, rect.width, rect.height, _ALL_PLANES)
        if self.shared and self._share(size):
            reply = x11.request(x11.extension("MIT-SHM"), box + struct.pack("<B3xII", _ZPIXMAP, self._segment, 0), data=4)
            written, = struct.unpack_from("<I", reply, 12)
            if written != size:
                raise X11PixelsError("x11_pixel_buffer_invalid")
            if is_opaque_bgrx(layout):
                import numpy as np
                make_opaque(np.frombuffer(self._block.buf, dtype=np.uint8, count=size))
                return bytes(self._block.buf[:size])
            data = bytes(self._block.buf[:size])
        else:
            data = x11.request(73, box, data=_ZPIXMAP)[32:32 + size]  # GetImage
        return convert_ximage(data, layout)

    def _release(self) -> None:
        segment, self._segment = self._segment, None
        if segment is not None:
            self._x11.request(self._x11.extension("MIT-SHM"), struct.pack("<I", segment), data=2, reply=False)  # ShmDetach
        block, self._block = self._block, None
        if block is not None:
            block.close()

    def close(self) -> None:
        try:
            self._release()
        except X11Error:
            pass  # The connection is gone and took its side of the segment with it.
        finally:
            self._x11.close()


class X11DesktopCaptureBackend(MssRegionCaptureBackend):
    """Same session, target and cleanup rules as MSS; only the pixels come from ``X11ScreenReader``."""

    capabilities = CaptureCapabilities(backend_name="x11", supports_regions=True, supports_monitors=True)

    def __init__(self, *, reader_factory=X11ScreenReader, cancel_event=None):
        super().__init__(mss_factory=reader_factory, cancel_event=cancel_event)

    def _get_session(self):
        if self._session is None and not is_linux_x11_session():
            raise CaptureBackendUnavailableError(screen_capture_unavailable_reason())
        try:
            return super()._get_session()
        except X11Error as exc:
            raise CaptureBackendUnavailableError(translate(
                "CaptureMessages",
                "Не удалось открыть X11 DISPLAY: {exc}",
            ).format(exc=exc)) from exc

    def _grab(self, session, rect: PhysicalRect) -> tuple[int, bytes]:
        if rect.width * rect.height * 4 > MAX_WINDOW_FRAME_BYTES:
            raise CaptureTargetUnavailableError("x11_frame_budget_exceeded")
        # Before the read: a change that happens during it is never claimed to be in the frame.
        captured_at = time.monotonic_ns()
        return captured_at, session.grab(rect)
