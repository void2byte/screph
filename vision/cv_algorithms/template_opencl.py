"""``TM_CCOEFF_NORMED`` response map of a colour template on an OpenCL device.

The kernel sums in exact integers and divides once in ``float``, so a score
differs from ``cv2.matchTemplate`` only by the rounding of OpenCV's own
``float`` transform (about 0.001 on measured frames). OpenCV's ``UMat`` path is
not used: on Intel and NVIDIA drivers it returned positions above the threshold
that the processor result and a ``float64`` recount both reject.

One correlator owns one device session; calls are serialized inside it.
"""
from __future__ import annotations

from ctypes import c_float, c_int, c_int64, c_void_p
import math
import threading

import numpy as np

from vision.opencl_runtime import MEM_READ_ONLY, MEM_WRITE_ONLY, OpenCLDevice, Session

# Four neighbouring result rows share every source read: rows are summed as prefixes and the
# first three prefixes are subtracted again. Sums are 32-bit: the host bounds the template so
# that the squares of (th + 3) rows cannot overflow. The template size is an argument, not a
# compile-time constant: a program takes 1.5-2.3 s to build on the measured drivers, and a
# program per size was at most 5 % faster on integrated graphics.
KERNEL_SOURCE = r"""
inline uint dot3(uint3 v, uint3 t, uint s) {
    return mad24(v.z, t.z, mad24(v.y, t.y, mad24(v.x, t.x, s)));
}

inline float score(uint4 m, uint dot, long n, long tb, long tg, long tr, float t_norm) {
    const long b = m.x, g = m.y, r = m.z;
    const long window = n * (long)m.w - b * b - g * g - r * r;
    if (window <= 0) return 0.0f;  /* a flat window holds no evidence: OpenCV answers 0 as well */
    const long num = n * (long)dot - b * tb - g * tg - r * tr;
    return clamp((float)num / (t_norm * sqrt((float)window)), -1.0f, 1.0f);
}

__kernel void correlate(__global const uchar *src, __global const uchar4 *tpl,
                        int W, int H, int tw, int th,
                        long tb, long tg, long tr, float t_norm,
                        __global float *dst) {
    const int x = get_global_id(0), y = 4 * get_global_id(1);
    if (x + tw > W || y + th > H) return;
    const long n = (long)tw * th;
    const int out_w = W - tw + 1;
    uint4 m = (uint4)(0), a1 = (uint4)(0), a2 = (uint4)(0), a3 = (uint4)(0);
    uint d0 = 0, d1 = 0, d2 = 0, d3 = 0;
    for (int j = 0; j < th + 3 && y + j < H; j++) {
        const int base = 3 * ((y + j) * W + x);
        uint e0 = 0, e1 = 0, e2 = 0, e3 = 0;
        const int k0 = clamp(j, 0, th - 1) * tw;
        const int k1 = clamp(j - 1, 0, th - 1) * tw;
        const int k2 = clamp(j - 2, 0, th - 1) * tw;
        const int k3 = clamp(j - 3, 0, th - 1) * tw;
        #pragma unroll 4
        for (int i = 0; i < tw; i++) {
            const uint3 a = convert_uint3(vload3(i, src + base));
            m.xyz += a;
            m.w = dot3(a, a, m.w);
            e0 = dot3(a, convert_uint3(tpl[k0 + i].xyz), e0);
            e1 = dot3(a, convert_uint3(tpl[k1 + i].xyz), e1);
            e2 = dot3(a, convert_uint3(tpl[k2 + i].xyz), e2);
            e3 = dot3(a, convert_uint3(tpl[k3 + i].xyz), e3);
        }
        if (j < th) d0 += e0;
        if (j >= 1 && j < th + 1) d1 += e1;
        if (j >= 2 && j < th + 2) d2 += e2;
        if (j >= 3) d3 += e3;
        if (j == 0) a1 = m;
        if (j == 1) a2 = m;
        if (j == 2) a3 = m;
        const int u = (y + j - th + 1) * out_w + x;
        if (j == th - 1) dst[u] = score(m, d0, n, tb, tg, tr, t_norm);
        if (j == th) dst[u] = score(m - a1, d1, n, tb, tg, tr, t_norm);
        if (j == th + 1) dst[u] = score(m - a2, d2, n, tb, tg, tr, t_norm);
        if (j == th + 2) dst[u] = score(m - a3, d3, n, tb, tg, tr, t_norm);
    }
}
"""

# 255^2 * 3 * tw * (th + 3) must stay below 2^32.
MAX_TEMPLATE_CELLS = 22016
_MAX_IMAGE_PIXELS = (2 ** 31 - 1) // 3  # byte offsets of the source are 32-bit in the kernel
_WORK_GROUP = 32
_BAND_BLOCKS = 32  # result rows per queued command = 4 * _BAND_BLOCKS: short commands leave the device to others
_BUFFER_STEP = 1 << 16


def template_fits(template_shape) -> bool:
    """Whether the kernel's 32-bit sums hold a template of this ``(height, width, 3)`` shape."""
    height, width = int(template_shape[0]), int(template_shape[1])
    return len(template_shape) == 3 and template_shape[2] == 3 and width * (height + 3) <= MAX_TEMPLATE_CELLS


class OpenCLTemplateCorrelator:
    """Response maps of BGR ``uint8`` templates on one OpenCL device."""

    def __init__(self, device: OpenCLDevice):
        self.device = device
        self._lock = threading.Lock()
        self._session = Session(device)
        self._buffers = {}  # role -> (handle, capacity)
        try:
            self._program, self._kernel = self._session.kernel(KERNEL_SOURCE, "correlate")
        except Exception:
            self._session.close()
            raise

    def accepts(self, search_shape, template_shape) -> bool:
        """Whether this device can hold the search area and the template; the caller decides whether it should."""
        if len(search_shape) != 3 or search_shape[2] != 3 or not template_fits(template_shape):
            return False
        height, width = int(search_shape[0]), int(search_shape[1])
        rows, columns = height - int(template_shape[0]) + 1, width - int(template_shape[1]) + 1
        if rows <= 0 or columns <= 0 or height * width > _MAX_IMAGE_PIXELS:
            return False
        return max(height * width * 3, rows * columns * 4) <= self.device.max_allocation_bytes

    def correlate(self, search: np.ndarray, template: np.ndarray) -> np.ndarray:
        """``float32`` scores of every template position; shapes and dtypes are the caller's contract."""
        if self._session is None:
            raise RuntimeError("The OpenCL template correlator is closed")
        if search.dtype != np.uint8 or template.dtype != np.uint8 or not self.accepts(search.shape, template.shape):
            raise ValueError("The OpenCL template kernel takes BGR uint8 pixels within its size limits")
        height, width = search.shape[:2]
        th, tw = template.shape[:2]
        rows, columns = height - th + 1, width - tw + 1
        sums = [int(value) for value in template.reshape(-1, 3).sum(axis=0, dtype=np.int64)]
        squares = int(np.square(template, dtype=np.int64).sum())
        spread = tw * th * squares - sum(value * value for value in sums)
        if spread <= 0:
            # A flat template has no normalized score and matches nothing (OpenCV itself answers 1).
            return np.zeros((rows, columns), dtype=np.float32)
        padded = np.zeros((th, tw, 4), dtype=np.uint8)
        padded[:, :, :3] = template
        with self._lock:
            if self._session is None:
                raise RuntimeError("The OpenCL template correlator is closed")
            session = self._session
            source = self._buffer("source", height * width * 3, MEM_READ_ONLY)
            pattern = self._buffer("template", padded.nbytes, MEM_READ_ONLY)
            scores = self._buffer("scores", rows * columns * 4, MEM_WRITE_ONLY)
            session.fill(source, search)
            session.fill(pattern, padded)
            session.set_arguments(
                self._kernel, c_void_p(source), c_void_p(pattern), c_int(width), c_int(height),
                c_int(tw), c_int(th), c_int64(sums[0]), c_int64(sums[1]), c_int64(sums[2]),
                c_float(math.sqrt(spread)), c_void_p(scores))
            blocks = (rows + 3) // 4
            across = (columns + _WORK_GROUP - 1) // _WORK_GROUP * _WORK_GROUP
            for start in range(0, blocks, _BAND_BLOCKS):
                session.enqueue(self._kernel, (0, start), (across, min(_BAND_BLOCKS, blocks - start)),
                                (_WORK_GROUP, 1))
                session.flush()
            return session.read(scores, (rows, columns), np.float32)

    def _buffer(self, role: str, size: int, flags: int):
        handle, capacity = self._buffers.get(role, (None, 0))
        if capacity < size:
            self._session.release_buffer(handle)
            self._buffers.pop(role, None)
            capacity = (size + _BUFFER_STEP - 1) // _BUFFER_STEP * _BUFFER_STEP
            handle = self._session.buffer(capacity, flags)
            self._buffers[role] = (handle, capacity)
        return handle

    def close(self) -> None:
        with self._lock:
            session, self._session = self._session, None
            if session is None:
                return
            session.finish()
            for handle, _capacity in self._buffers.values():
                session.release_buffer(handle)
            self._buffers.clear()
            session.release_kernel(self._program, self._kernel)
            session.close()
