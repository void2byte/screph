"""Trusted Win32 worker entrypoint; each connection owns its native items."""

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # the capture library also works without the program
    else:
        activate_worker()

from .window_worker import serve
from .window_worker_protocol import WIN32_PROTOCOL


def main():
    from .win32_window_connection import Win32WindowConnection
    from .shared_frame import SharedFrameWriter
    from screph_process.platform_support import raise_process_priority
    raise_process_priority()
    frames = SharedFrameWriter()
    return serve(WIN32_PROTOCOL, lambda: Win32WindowConnection(worker_process=True, frame_store=frames),
                 frames=frames)


if __name__ == "__main__":
    raise SystemExit(main())
