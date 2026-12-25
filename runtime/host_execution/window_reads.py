"""library.read: listed read-only queries about the bound window, without a device or input grant.

To add a query, write its read-only wrapper in ``screph_input.windows_native.window_queries``
and list it in ``READS``. The protocol does not change. Screen coordinates are returned
relative to the bound frame, like ``window.pointer``. Clipboard writing is not a read:
it goes through ``library.input`` with the guarded command pipeline.
"""

from runtime.host_capture.protocol import number

from .protocol import Refused, require


def _frame_point(binding, x, y):
    return [x - binding.left, y - binding.top]


def _frame_rect(binding, rect):
    x, y, w, h = rect
    return [x - binding.left, y - binding.top, w, h]


def _cursor_position(q, hwnd, binding):
    return _frame_point(binding, *q.cursor_position())


def _cursor_info(q, hwnd, binding):
    info = q.cursor_info()
    x, y = _frame_point(binding, info.pop("x"), info.pop("y"))
    return dict(info, x=x, y=y)


def _window_from_point(q, hwnd, binding, x, y):
    require(number(x, -(2**31), 2**31) and number(y, -(2**31), 2**31), "window.invalid_read")
    return q.window_from_point(hwnd, x + binding.left, y + binding.top)


# name: (number of arguments, handler(queries, hwnd, binding, *args))
READS = {
    "cursor_position": (0, _cursor_position),
    "cursor_info": (0, _cursor_info),
    "window_rect": (0, lambda q, hwnd, binding: _frame_rect(binding, q.window_rect(hwnd))),
    "client_rect": (0, lambda q, hwnd, binding: _frame_rect(binding, q.client_rect(hwnd))),
    "window_state": (0, lambda q, hwnd, binding: q.window_state(hwnd)),
    "foreground_window": (0, lambda q, hwnd, binding: q.foreground_window(hwnd)),
    "window_from_point": (2, _window_from_point),
    "keyboard_layout": (0, lambda q, hwnd, binding: q.keyboard_layout(hwnd)),
    "clipboard_text": (0, lambda q, hwnd, binding: q.clipboard_text()),
    "modifiers_state": (0, lambda q, hwnd, binding: q.modifiers_state()),
    "dpi": (0, lambda q, hwnd, binding: q.dpi(hwnd)),
}


def read(mounted, binding, function, args):
    """Run one listed query between two liveness checks of the bound window."""
    from screph_input.input_devices.windows_coordinates import physical_coordinates
    from screph_input.windows_native import window_queries

    require(type(function) is str and function in READS, "window.read_denied")
    count, handler = READS[function]
    require(type(args) is list and len(args) == count, "window.invalid_read")
    mounted.check_binding(binding)
    mounted.check_live()
    try:
        with physical_coordinates():
            result = handler(window_queries, mounted.surface.hwnd, binding, *args)
    except Refused:
        raise
    except Exception:
        raise Refused("window.read_unavailable") from None
    mounted.check_live()
    return result
