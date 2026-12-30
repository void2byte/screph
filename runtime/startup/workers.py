"""Helper processes that reuse the program's own executable.

A compiled program is not a Python interpreter, so a helper is started as the program itself
with an internal option. Both functions leave the process with ``SystemExit`` when the command
line names a helper and return when it does not. The imports stay inside the branches: a helper
must not load the window, sign-in or models, and the compiler must still see each module.
"""

import sys


def run_isolated_worker(arguments: list[str]) -> None:
    """Helpers that need nothing from the program: they start before any of its libraries."""
    option, values = (arguments[0], arguments[1:]) if arguments else ("", [])

    if sys.platform == "linux" and option == "--internal-linux-process-supervisor":
        from screph_process.linux_scope_worker import main

        raise SystemExit(main(values))

    # Lets the filesystem preflight prove lock contention with the shipped executable itself.
    if option == "--internal-project-lock-probe":
        from project_core.lock_probe_helper import main

        raise SystemExit(main(values))

    # Live camera and URL acquisition.
    if option == "--internal-camera-calibration-worker":
        from camera_calibration.application.worker import main

        raise SystemExit(main(values))

    # The remaining helpers take no values of their own.
    if values:
        return

    if option == "--internal-live-capture-worker":
        from screen_selector.capture.application.live_worker import main

        raise SystemExit(main())

    if sys.platform == "linux":
        # Xlib error handlers and blocking acquisition belong to this isolated helper.
        if option == "--internal-x11-window-worker":
            from screph_capture.x11_window_worker import main

            raise SystemExit(main())
        # Passive X11 key observation.
        if option == "--screph-x11-hotkeys-worker":
            from screen_selector.tray.x11_hotkey_worker import worker_main

            raise SystemExit(worker_main())

    if sys.platform == "win32":
        # Retained WinRT items and D3D acquisition.
        if option == "--internal-win32-window-worker":
            from screph_capture.win32_window_worker import main

            raise SystemExit(main())
        # The recorder of user actions and its background owner.
        if option == "--internal-action-recording-node":
            from screph_action_recording.node import main

            raise SystemExit(main())
        if option == "--internal-action-recording-control":
            from screph_action_recording.control import main

            raise SystemExit(main())


def run_runtime_worker(arguments: list[str]) -> None:
    """Helpers that need the shipped libraries, but not the settings, logs, models or window."""
    option, values = (arguments[0], arguments[1:]) if arguments else ("", [])

    # Flake8 speaks over its own stdin and stdout.
    if option == "--internal-codegen-flake8":
        from ide_interaction.codegen.packaged_flake8 import run_flake8_worker

        raise SystemExit(run_flake8_worker(values))

    if option == "--internal-recognition-lan-server":
        from automation_runtime.recognition_lan_server import main

        raise SystemExit(main(values))

    if option == "--internal-ocr-lan-client-probe":
        from vision.ocr_lan_client import main

        raise SystemExit(main(values))

    # Must answer its IPC handshake at once. The controller launches this exact command.
    if option == "--support-chat-helper" and not values:
        from auth.chat.helper_process import main

        raise SystemExit(main())
