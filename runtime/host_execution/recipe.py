"""One fixed desktop exercise. Nothing from a running application selects a window or device."""

from .drag import DRAG, areas
from .protocol import DESKTOP_RESOURCE, require

RELEASE = "practice.transfer.2"
SLOT = "practice"
RESOURCE = DESKTOP_RESOURCE
SIZE = 800, 480
START, END = (200, 240), (600, 240)
ACTIVATE = "practice.activate"
FOCUS = (400, 140)
STOP_ONLY, TRANSFER, ACTIVATE_TRANSFER = "stop-only", "one-drag", "activate-and-drag"
PERMISSIONS = (STOP_ONLY, TRANSFER, ACTIVATE_TRANSFER)
# RGB. The source protocol carries BGR.
ORIGIN, TARGET, DONE, EMPTY = (30, 114, 222), (224, 159, 35), (30, 187, 105), (32, 38, 53)
ACTIVE, INACTIVE = (104, 217, 242), (158, 123, 221)


def arguments():
    return {name: [x - 6, y - 6, 12, 12] for name, (x, y) in (("start", START), ("end", END))}


def placement(operation, fields, binding):
    require(binding.slot == SLOT
            and binding.kind == "window" and (binding.width, binding.height) == SIZE, "practice.outside_recipe")
    if operation == ACTIVATE:
        require(fields == {}, "practice.outside_recipe")
        return ((*binding.physical_point(*FOCUS), 1, 1),)
    require(operation == DRAG and fields == arguments(), "practice.outside_recipe")
    return areas(operation, fields, binding)
