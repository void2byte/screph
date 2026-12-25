"""Record user actions on a window of this or another machine, with a screenshot of every step.

A recording runs in the background until it is stopped. Every command prints one JSON object.
"""

from __future__ import annotations

import argparse
import json
import sys


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m screph_action_recording", description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)

    def add(name: str, text: str):
        return commands.add_parser(name, help=text, description=text)

    def machine_options(command):
        machine = command.add_mutually_exclusive_group()
        machine.add_argument("--ssh", metavar="HOST", help="a Windows machine: an address or an alias from the SSH "
                             "config. The login must need no question")
        machine.add_argument("--connect", metavar="COMMAND", help="any command whose standard streams reach "
                             "'python -m screph_action_recording.node' on the recorded machine")
        command.add_argument("--python", metavar="PATH", help="the interpreter with numpy on the SSH machine; "
                             "by default the installed Screph window node or the Python launcher")

    start = add("start", "Start a recording and print its id and folder.")
    machine_options(start)
    window = start.add_argument_group("window", "all given conditions must hold, the largest match is taken")
    window.add_argument("--process", help="executable name, for example notepad")
    window.add_argument("--title", help="a part of the window title")
    window.add_argument("--pid", type=int)
    window.add_argument("--handle", type=int)
    window.add_argument("--foreground", action="store_true", help="the window in front at the start")
    start.add_argument("--output", metavar="FOLDER",
                       help="where the folder of this recording is created; by default action_recordings in the "
                            "data folder of Screph")
    start.add_argument("--description", default="", help="what the recording is for, kept in its manifest")
    start.add_argument("--format", choices=("png", "jpg"), default="png")
    start.add_argument("--quality", type=int, default=95, help="JPEG quality")
    start.add_argument("--compression", type=int, default=1, choices=range(10), help="PNG compression level")
    start.add_argument("--after-ms", type=int, default=120, help="delay of the frame after an action")
    start.add_argument("--before", choices=("ring_buffer", "previous_after", "none"), default="ring_buffer",
                       help="where the frame before an action comes from")
    start.add_argument("--include-automation", action="store_true",
                       help="also record the input of known input emulators")
    start.add_argument("--automation-device", action="append", default=[], metavar="VID:PID",
                       help="one more emulator to leave out, in hexadecimal")
    start.add_argument("--hotkeys", action=argparse.BooleanOptionalAction, default=True,
                       help="on the recorded machine Ctrl+Alt+S adds a frame, Ctrl+Alt+P pauses and continues")
    start.add_argument("--overlay", action=argparse.BooleanOptionalAction, default=True,
                       help="the frame around the recorded window")
    start.add_argument("--notice-seconds", type=float, default=15.0,
                       help="how long the explanation for the person there stays; 0 leaves only the frame")
    start.add_argument("--max-hours", type=float, default=8.0, help="0 removes the limit")
    start.add_argument("--max-gigabytes", type=float, default=20.0, help="0 removes the limit")

    windows = add("windows", "List the windows of a machine that can be recorded.")
    machine_options(windows)

    for name, text in (
        ("pause", "Pause a recording: nothing is written until it is resumed."),
        ("resume", "Continue a paused recording."),
        ("snapshot", "Add a frame of the window to the recording now."),
        ("stop", "Finish a recording and wait until its folder is complete."),
        ("status", "Show a recording, or all recordings that run."),
        ("describe", "Write what the recording is for into its manifest."),
    ):
        command = add(name, text)
        command.add_argument("recording", nargs="?", help="id or folder; not needed while only one recording runs")
        if name == "describe":
            command.add_argument("--text", required=True)
    return parser


def _machine(arguments):
    from .machines import CommandMachine, LocalMachine, SshMachine, split_command

    if arguments.ssh:
        return SshMachine(arguments.ssh, python=arguments.python)
    if arguments.connect:
        return CommandMachine(split_command(arguments.connect))
    return LocalMachine()


def _start(arguments) -> dict:
    from .control import start_background_recording
    from .options import RecordingOptions
    from .window_source import WindowChoice

    recording = start_background_recording(
        _machine(arguments),
        window=WindowChoice(process=arguments.process, title=arguments.title, pid=arguments.pid,
                            handle=arguments.handle, foreground=arguments.foreground),
        output=arguments.output, description=arguments.description,
        options=RecordingOptions(capture_after_delay_ms=arguments.after_ms,
                                 capture_before_strategy=arguments.before),
        image_format=arguments.format, quality=arguments.quality, compression=arguments.compression,
        include_automation=arguments.include_automation,
        automation_devices=[[int(part, 16) for part in pair.split(":")] for pair in arguments.automation_device],
        hotkeys=arguments.hotkeys, overlay=arguments.overlay, notice_seconds=arguments.notice_seconds,
        max_hours=arguments.max_hours, max_gigabytes=arguments.max_gigabytes)
    return recording.status()


def _run(arguments) -> dict:
    if arguments.operation == "start":
        return _start(arguments)
    if arguments.operation == "windows":
        from .session import list_windows
        return list_windows(_machine(arguments))
    from .control import active_recordings, find_recording

    if arguments.operation == "status" and arguments.recording is None:
        return {"recordings": [recording.status() for recording in active_recordings()]}
    recording = find_recording(arguments.recording)
    if arguments.operation == "describe":
        return recording.describe(arguments.text)
    return getattr(recording, arguments.operation)()


def main() -> int:
    arguments = _arguments().parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = _run(arguments)
    except (RuntimeError, ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc), "code": getattr(exc, "code", type(exc).__name__)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
