"""ConPTY/Linux PTY worker owned by ControlledProcessHost containment.

No Qt and no network listener. Stdin accepts typed input/resize/ack frames;
stdout contains only the existing screph.process.v1 protocol.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

PROTOCOL = "screph.process.v1"
HIGH_WATERMARK = 256 * 1024
MAX_CONTROL_BYTES = 65536


def wait_for_linux_activation() -> bool:
    """Do not create any shell before the parent has captured session ownership."""
    raw = bytearray()
    while True:
        chunk = os.read(sys.stdin.fileno(), 1)
        if not chunk:
            return False
        if chunk == b"\n":
            break
        raw.extend(chunk)
        if len(raw) >= MAX_CONTROL_BYTES:
            raise ValueError("oversized terminal activation frame")
    frame = json.loads(raw)
    if frame.get("protocol") != PROTOCOL:
        raise ValueError("unsupported terminal activation protocol")
    if frame.get("type") == "stop":
        return False
    if frame.get("type") != "control" or frame.get("payload") != {"kind": "activate"}:
        raise ValueError("Linux terminal requires host activation")
    return True


def emit(kind: str, payload: dict) -> None:
    frame = json.dumps({"protocol": PROTOCOL, "type": kind, "payload": payload},
                       ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(frame + "\n")
    sys.stdout.flush()


def read_controls(inbox: queue.Queue) -> None:
    try:
        pending = bytearray()
        while True:
            # Use the raw descriptor: a daemon blocked in BufferedReader at
            # shell exit prevents CPython from finalizing its stdin lock.
            chunk = os.read(sys.stdin.fileno(), 4096)
            if not chunk:
                inbox.put({"type": "stop"})
                return
            pending.extend(chunk)
            while b"\n" in pending:
                newline = pending.index(b"\n")
                if newline >= MAX_CONTROL_BYTES:
                    raise ValueError("oversized terminal control frame")
                raw = bytes(pending[:newline])
                del pending[:newline + 1]
                frame = json.loads(raw)
                if frame.get("protocol") != PROTOCOL or frame.get("type") not in {"control", "stop"}:
                    raise ValueError("unsupported terminal control protocol")
                inbox.put(frame)
            if len(pending) >= MAX_CONTROL_BYTES:
                raise ValueError("oversized terminal control frame")
    except Exception as exc:
        inbox.put({"type": "invalid", "error": str(exc)})


def main(config_path: str) -> int:
    # This entrypoint is an owned helper, never a general-purpose evaluator.
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    pty = None
    emit("ready", {"kind": "terminal_worker"})
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        cols, rows = int(config["cols"]), int(config["rows"])
        if not (2 <= cols <= 1000 and 1 <= rows <= 500):
            raise ValueError("invalid initial terminal dimensions")
        executable = Path(config["executable"])
        cwd = Path(config["cwd"])
        if not executable.is_absolute() or not executable.is_file() or not cwd.is_dir():
            raise ValueError("terminal executable or working directory is unavailable")
        args = config["args"]
        if not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args):
            raise ValueError("invalid terminal shell arguments")
        if os.name == "nt":
            from winpty import Backend, PTY

            pty = PTY(cols, rows, backend=Backend.ConPTY)
            if not pty.spawn(str(executable), cwd=str(cwd), cmdline=" " + subprocess.list2cmdline(args)):
                raise RuntimeError("ConPTY could not launch the selected shell")
        elif sys.platform == "linux":
            if not os.access(executable, os.X_OK):
                raise ValueError("selected Linux shell is not executable")
            if not wait_for_linux_activation():
                emit("terminal", {"status": "cancelled", "summary": "terminal closed before activation", "result": {}})
                return 0
            if not __package__:
                # -I removes the script directory. This fixed source root is
                # derived from the owned worker, never the caller's cwd/env.
                sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
            from ide_interaction.codegen.terminal.linux_pty import LinuxPty

            pty = LinuxPty(cols, rows)
            pty.spawn(str(executable), args=tuple(args), cwd=str(cwd))
        else:
            raise RuntimeError("Interactive terminals require Windows or Linux")
        emit("event", {"kind": "started", "pid": pty.pid})
        inbox: queue.Queue = queue.Queue(maxsize=128)
        threading.Thread(target=read_controls, args=(inbox,), daemon=True).start()
        outstanding = 0
        exit_seen = None
        cancelled = False
        while True:
            # Limit each batch so keyboard floods cannot starve output/exit.
            for _ in range(128):
                try:
                    frame = inbox.get_nowait()
                except queue.Empty:
                    break
                if frame["type"] == "stop":
                    cancelled = True
                    break
                if frame["type"] == "invalid":
                    raise ValueError(frame["error"])
                payload = frame.get("payload", {})
                kind = payload.get("kind")
                if kind == "input":
                    text = payload.get("text")
                    if not isinstance(text, str) or len(text.encode("utf-8")) > 16384:
                        raise ValueError("invalid terminal input")
                    if pty.isalive():
                        pty.write(text)
                elif kind == "resize":
                    cols, rows = payload.get("cols"), payload.get("rows")
                    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 1000 and 1 <= rows <= 500):
                        raise ValueError("invalid terminal dimensions")
                    if pty.isalive():
                        pty.set_size(cols, rows)
                elif kind == "ack":
                    count = payload.get("count")
                    if type(count) is not int or count < 0 or count > outstanding:
                        raise ValueError("invalid terminal output acknowledgement")
                    outstanding -= count
                else:
                    raise ValueError("unsupported terminal control")
            if cancelled:
                break
            alive = pty.isalive()
            if alive and sys.platform == "linux":
                pty.flush_input()
            data = ""
            if outstanding < HIGH_WATERMARK:
                try:
                    data = pty.read(blocking=False)
                except Exception:
                    if alive:
                        raise
                if data:
                    # Bound protocol frames even when ConPTY returns a large burst.
                    for offset in range(0, len(data), 8192):
                        chunk = data[offset:offset + 8192]
                        outstanding += len(chunk.encode("utf-8"))
                        emit("event", {"kind": "output", "text": chunk})
            # Like VS Code, let final output drain before publishing exit. A
            # renderer under backpressure must acknowledge before we can drain.
            if not alive and outstanding < HIGH_WATERMARK:
                if data or exit_seen is None:
                    exit_seen = time.monotonic()
                elif outstanding == 0 and time.monotonic() - exit_seen >= .25:
                    break
            time.sleep(.01)
        code = pty.get_exitstatus() if not pty.isalive() else None
        emit("terminal", {"status": "cancelled" if cancelled else "succeeded",
                          "summary": "terminal closed" if cancelled else "shell exited",
                          "result": {"exit_code": code}})
        # The host owns Windows Job/Linux session cleanup, including jobs in
        # other foreground/background process groups.
        return 0
    except Exception as exc:
        emit("terminal", {"status": "failed", "summary": str(exc), "result": {}})
        return 1
    finally:
        if pty is not None and sys.platform == "linux":
            pty.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
