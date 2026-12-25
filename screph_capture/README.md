# screph_capture — Screph screen capture library

Getting frames of a window or the desktop without Qt and without the rest of Screph.
The package lies in the root of the Screph repository and needs Python 3.11 or newer.
Install it together with `screph_process` from the same repository:

```bash
# From a local copy of the repository
pip install ./screph_process "./screph_capture[windows]"

# From Git
pip install "git+<url>#subdirectory=screph_process" "screph-capture[windows] @ git+<url>#subdirectory=screph_capture"
```

You can also copy both directories into your program. Window capture needs only `numpy` and
`screph_process`. The `windows` extra adds packages for desktop capture: `windows-capture`,
`mss`, `dxcam` and `pywin32` for monitor geometry. They are imported only when used.
On Linux omit `[windows]`; the system libraries are listed [below](#linux-x11).

## What is inside

| Module | Purpose |
| --- | --- |
| `contracts.py`, `window_contracts.py`, `window_target.py` | `FramePacket` (BGRA8, also BGR8 for windows), `PhysicalRect`, `WindowFrame`, `WindowInfo`, `WindowReference`, errors |
| `window_provider_factory.py`, `window_capture_session.py`, `window_provider_protocol.py` | `create_window_capture_session()`: an asynchronous window capture session with the operations `open`, `reopen`, `enumerate_windows`, `foreground_window`, `select`, `resolve`, `capture`, `suspend_capture`, `snapshot`, `request_close` |
| `window_process_provider.py`, `window_worker.py`, `window_worker_protocol.py`, `live_protocol.py`, `shared_frame.py`, `bgr.py` | The helper process on both systems: pixels go as one block of shared memory, only the header goes over the pipe |
| `win32_window_provider.py`, `win32_window_worker.py`, `win32_window_connection.py`, `win32_capture_native.py`, `win32_capture_abi.py` | Windows: Windows.Graphics.Capture and copying of the frame from Direct3D 11 |
| `x11_window_provider.py`, `x11_window_worker.py`, `x11_connection.py`, `x11_pixels.py`, `sysv_shared_memory.py` | Linux X11: the window surface through XComposite, the X server writes the pixels into shared memory (MIT-SHM) |
| `desktop_capture_session.py`, `mss_backend.py`, `wgc_desktop_backend.py`, `wgc_backend.py`, `dxcam_backend.py`, `dxcam_resources.py`, `x11_desktop_backend.py`, `desktop_targets.py`, `win32_targets.py`, `x11_targets.py` | `DesktopCaptureSession`: a monitor or a desktop region; metadata of windows and monitors |
| `window_capture_polling.py`, `window_capture_usage.py`, `desktop_capture_usage.py` | Handling of window results and accounting for source leases without Qt |

The library starts the helper process with `python -m screph_capture.win32_window_worker`
(or `x11_window_worker`); its working directory is the parent of the package. A frozen or
Nuitka program starts its own executable with the flag `--internal-win32-window-worker`
(or `--internal-x11-window-worker`). In Screph `main.py` handles these flags. Your own frozen
program must do the same before anything else: call `main()` of the matching worker module
and exit with its result.
`screph_process` owns the process: the job object and the bounded pipe transport.

Qt adapters (`QImage`, DPR) stay in Screph: `screen_selector/capture/backends/qt_*.py`.

## Example

```python
from screph_capture import create_window_capture_session
from screph_capture.window_capture_polling import window_result_error


def result(ticket):
    reply = ticket.wait(5)
    if reply is None:
        raise TimeoutError
    if not reply.ok:
        raise window_result_error(reply)
    return reply.value


def capture_once(pid, class_name, *, output_format="bgra8"):
    session = create_window_capture_session(output_format=output_format)
    try:
        result(session.open(timeout=4))
        windows = result(session.enumerate_windows())
        window, = (w for w in windows if w.process_id == pid and w.class_name == class_name)
        result(session.select(window.reference))
        return result(session.capture(timeout=2, frame_wait=0.25)).packet
    finally:
        session.request_close()
```

The example blocks its thread, so run it in a worker thread. In a GUI, call `ticket.poll()`
instead: it returns at once. For a series of frames, keep one session open.

If you need a frame newer than a given moment, pass `after_ns`. Take the moment with
`time.perf_counter_ns()`: on Windows and Linux it reads the same clock as `captured_at_ns` of a
window frame. `frame_wait` sets how long the request waits for such a frame: at most one second
and at most half of `timeout`.

Frames are available at any time, also while the program moves the cursor or presses buttons.
**Such a frame may be invalid for recognition:** the moving cursor can hover over interface elements,
open tooltips and cover or change what you are looking for. For a settled view, pass the end time of
the input action as `after_ns`.

On Windows a frame covers the whole visible window with its title bar, on X11 only the client area.

For a monitor or a region, use `DesktopCaptureSession`. `capture_rect` does not block: it starts
the capture thread and returns `None` until the first frame is ready, so call it again.
`close()` stops the thread. `backend_id` selects the source: `windows-capture-desktop` (default on
Windows), `x11` (default on Linux) or `mss`. DXcam has no identifier: pass the class
`DxcamDesktopCaptureBackend` as `backend_factory`.

### Dense BGR

The [recognition server](../screph_client/README.md) accepts BGR or gray
`uint8`. If alpha is not needed, choose `output_format="bgr8"` when creating a
window session. In the example above `capture_once` accepts this parameter.

```python
import numpy as np

packet = capture_once(pid, class_name, output_format="bgr8")
assert packet.pixel_format == "bgr8" and packet.stride == packet.width * 3
bgr = np.frombuffer(packet.pixels, dtype=np.uint8).reshape(packet.height, packet.width, 3)
```

The library converts the checked BGRA8 rows from shared memory straight into dense BGR8.
The array is read-only and owns its bytes: they stay valid after the next capture and after
the session is closed. By default a window session keeps BGRA8 with alpha.
Desktop capture always returns BGRA8.

## Checking a window frame on Windows

The variable `SCREPH_WGC_D3D_DRIVER` selects the
[Direct3D 11 driver](https://learn.microsoft.com/en-us/windows/win32/api/d3dcommon/ne-d3dcommon-d3d_driver_type)
for window capture. The default is `hardware`. If a virtual machine cannot create a hardware
device, set `warp`, the software device. Set the variable in the environment of your program before
`session.open()`: the helper process inherits it. The setting does not change the captured
application, its renderer, input permissions, the pixel source or the frame clock.

Any other value gives `win32_d3d_driver_invalid`. A failure of the selected device
gives `win32_d3d_unavailable`. The library never switches the driver itself. Either error ends the
session: correct the setting and create a new one. Before allowing input, check a fresh
frame of exactly the selected window. A monitor snapshot through MSS confirms only the state of
the desktop.

The library checks the source BGRA before alpha conversion. If it finds a band of zero rows
in an ordinary window, it copies the same surface again. With a positive `frame_wait` it can
then check one more frame with a newer timestamp in the remaining time. An opaque black
screen is allowed. No delay needs to be tuned for the computer.

If a whole frame could not be obtained, the result has `error_kind="pending"`
and `error_code="win32_frame_incomplete"`. The session and the window selection are kept.
Check cancellation and the remaining time of the operation before a new request.

## Linux (X11)

The time of a window frame is the time the window was drawn by its program
(DAMAGE extension). Rereading an unchanged window keeps the previous time,
so `after_ns` selects frames drawn after the boundary, and `frame_wait` waits for the
next drawing. The time of a desktop frame is the start of its reading.

A window may have no separate surface: the compositor is off or the window covers the whole
screen. The library then redirects the window itself for the duration of capture. The first frame of
such a window waits for the next drawing. If part of the window was covered before that and the
program redraws only changes, the covered part keeps old pixels. A program that redraws the
whole frame, such as a game, is not affected.

If the X server cannot share memory with the program, pixels go over the
connection: slower, the same result.

System libraries:

- window capture: `libX11.so.6`, `libXcomposite.so.1`, `libXdamage.so.1`;
- desktop capture and the list of monitors: `libxcb.so.1`;
- optional for windows: `libXext.so.6` for shared memory, `libXfixes.so.3` for the cursor,
  `libXRes.so.1` for `process_id` (0 without it), `libXrender.so.1` for windows with 32-bit depth.

Wayland is not supported: `open()` returns the error `window_platform_unavailable`. It would
require a separate capture through the ScreenCast portal and PipeWire.

Measured on 12 December 2026 on a Hyper-V virtual machine with Xfce without graphics
acceleration, 4 cores, 1920×1080, medians: desktop 3–6 ms, window through the helper process
15–26 ms depending on load (previously 92 ms).
