"""Windows practice endpoint. It creates its own window and never accepts a selector."""

import os

from . import bridge, recipe
from .protocol import require


def _assignment(a):
    require(set(a) == {"run", "release", "driver", "node", "permission", *bridge.LANES}
            and a["driver"] in ("hardware", "warp") and bridge.identifiers(a)
            and a["release"] == recipe.RELEASE and a["permission"] in recipe.PERMISSIONS,
            "practice.assignment")
    return bridge.validate_routes(a)


def _start(stack, assignment, *, opening_deadline=None):
    permission = assignment["permission"]

    def prepare(owner):
        from runtime.host_capture.window import WindowSource
        from .practice_device import PracticeDevice
        from .practice_window import PracticeWindow

        window = owner.enter_context(PracticeWindow(observe_only=permission == recipe.STOP_ONLY))
        source = WindowSource(os.getpid(), hwnd=window.hwnd)
        return source, lambda _: PracticeDevice(window, permission=permission)

    return bridge.serve(stack, assignment, prepare, resource=recipe.RESOURCE,
                        slot=recipe.SLOT, release=recipe.RELEASE + "." + permission,
                        opening_deadline=opening_deadline)


if __name__ == "__main__":
    bridge.main("practice", _assignment, _start)
