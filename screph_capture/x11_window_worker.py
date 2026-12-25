"""Trusted X11 worker entrypoint; native I/O starts at the shared ``open`` gate."""

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # the capture library also works without the program
    else:
        activate_worker()

from .window_worker import serve
from .window_worker_protocol import X11_PROTOCOL


def main():
    from .x11_connection import X11WindowConnection
    from .shared_frame import SharedFrameWriter
    frames = SharedFrameWriter()
    return serve(X11_PROTOCOL, lambda: X11WindowConnection(worker_process=True, frame_store=frames),
                 frames=frames)


if __name__ == "__main__":
    raise SystemExit(main())
