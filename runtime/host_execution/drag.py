"""One source-local rectangular drag. Only the device projects areas onto its desktop."""

from runtime.host_capture.protocol import number

from .protocol import require

DRAG = "gui.drag"


def areas(operation, arguments, binding):
    require(operation == DRAG and isinstance(arguments, dict)
            and set(arguments) == {"start", "end"}, "execution.invalid_drag")
    return tuple(project_area(arguments[key], binding) for key in ("start", "end"))


def check_area(rect, binding):
    require(isinstance(rect, list) and len(rect) == 4 and all(number(v) for v in rect),
            "execution.invalid_area")
    x, y, w, h = rect
    require(w > 0 and h > 0 and x + w <= binding.width and y + h <= binding.height,
            "execution.outside_source")
    return x, y, w, h


def project_area(rect, binding):
    x, y, w, h = check_area(rect, binding)
    return (*binding.physical_point(x, y), w, h)
