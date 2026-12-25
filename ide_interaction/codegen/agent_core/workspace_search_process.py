"""Bounded streaming pump for the fixed ripgrep command, not a shell runner."""
from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import threading
import time

CHUNK_BYTES = 8192
STDERR_CHARS = 4096
# Failed cleanup retains the actual process/readers; subsequent calls cannot
# accumulate unbounded owners. No timed-out process is declared reaped.
_SLOTS = threading.BoundedSemaphore(2)
_RETAINED = []
_RETAINED_LOCK = threading.Lock()


class SearchProcessLaunchError(OSError):
    """The executable could not be started; no fallback is permitted here."""


@dataclass(frozen=True)
class SearchProcessResult:
    exit_code: int | None
    stop_reason: str
    stderr: str
    stderr_truncated: bool
    cleanup: str
    cleanup_error: str
    read_error: str
    pid: int


class _Pump:
    def __init__(self, command, cwd, on_stdout):
        self.command, self.cwd, self.on_stdout = command, cwd, on_stdout
        self.process = None
        self.threads = []
        self.errors = []
        self.stderr = ""
        self.stderr_truncated = False
        self.failed = threading.Event()

    def read(self, pipe, stdout):
        import codecs
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while chunk := pipe.read(CHUNK_BYTES):
                self.accept(decoder.decode(chunk), stdout)
            self.accept(decoder.decode(b"", final=True), stdout)
        except Exception as error:
            self.errors.append(f"{'stdout' if stdout else 'stderr'}: {type(error).__name__}: {error}"[:STDERR_CHARS])
            self.failed.set()

    def accept(self, text, stdout):
        if stdout:
            if text:
                self.on_stdout(text)
        else:
            self.stderr_truncated |= len(self.stderr) + len(text) > STDERR_CHARS
            self.stderr = (self.stderr + text)[-STDERR_CHARS:]

    def finish(self):
        """One finite teardown pass; failed resources stay owned by this pump."""
        errors = []
        process = self.process
        reaped = process is None
        if process is not None:
            try:
                if process.poll() is None:
                    process.kill()  # Only this exact Popen; rg has no shell/preprocessor.
            except Exception as error:
                errors.append(f"kill:{type(error).__name__}: {error}")
            try:
                process.wait(timeout=2.0)
                reaped = True
            except Exception as error:
                errors.append(f"reap:{type(error).__name__}: {error}")
        for thread in self.threads:
            try:
                if thread.ident is not None:
                    thread.join(timeout=2.0)
            except RuntimeError as error:
                errors.append(f"reader_join:{error}")
        readers_done = all(not t.is_alive() for t in self.threads)
        # Never close a file object concurrently with its blocking reader.
        if readers_done and process is not None:
            for name in ("stdout", "stderr"):
                stream = getattr(process, name)
                try:
                    if stream is not None:
                        stream.close()
                except Exception as error:
                    errors.append(f"{name}_close:{type(error).__name__}: {error}")
        if not readers_done:
            errors.append("reader_exit_unconfirmed")
        if reaped and readers_done and process is not None and os.name == "nt":
            # wait() records the exit code but leaves the Windows process
            # handle open until Popen is collected. Release our ownership now.
            try:
                process._handle.Close()
            except Exception as error:
                errors.append(f"process_handle_close:{type(error).__name__}: {error}")
        if errors or not reaped:
            with _RETAINED_LOCK:
                _RETAINED.append(self)
            return "unconfirmed", "; ".join(errors)[:STDERR_CHARS]
        _SLOTS.release()
        return "reaped_and_closed", ""


def run_rg(command, *, cwd, on_stdout, checkpoint, limit_reached, on_cleanup) -> SearchProcessResult:
    if not _SLOTS.acquire(blocking=False):
        raise RuntimeError("Search process capacity is unavailable; an earlier cleanup may be unconfirmed")
    pump = _Pump(command, cwd, on_stdout)
    reason = ""
    cleanup = cleanup_error = ""
    try:
        # Do not inherit RIPGREP_CONFIG_PATH or custom rg/preprocessor options.
        env = {k: v for k, v in os.environ.items() if k.upper() != "RIPGREP_CONFIG_PATH"}
        try:
            pump.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as error:
            raise SearchProcessLaunchError(str(error)) from error
        for pipe, stdout in ((pump.process.stdout, True), (pump.process.stderr, False)):
            thread = threading.Thread(target=pump.read, args=(pipe, stdout),
                                      name="screph-search-output", daemon=True)
            pump.threads.append(thread)
            thread.start()
        while pump.process.poll() is None:
            checkpoint()
            if pump.failed.is_set():
                reason = "read_error"
                break
            if limit_reached():
                reason = "limit"
                break
            time.sleep(0.01)
    finally:
        cleanup, cleanup_error = pump.finish()
        # On cancellation/timeout the caller still receives truthful cleanup.
        on_cleanup(cleanup, cleanup_error)
    return SearchProcessResult(pump.process.returncode, reason, pump.stderr,
        pump.stderr_truncated, cleanup, cleanup_error, "; ".join(pump.errors), pump.process.pid)
