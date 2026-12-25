"""Read-only/ephemeral probe for the locally installed Codex App Server.

The probe starts a short-lived ``codex app-server --stdio`` child only for the
initialize handshake, then terminates it.  It never creates a thread, starts a
turn, sends a prompt, or changes Screph's selected adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class AppServerProbeResult:
    executable: Optional[str]
    initialize_response: Optional[Mapping[str, Any]]
    available: bool
    error: str = ""


@dataclass(frozen=True)
class AppServerSchemaResult:
    executable: Optional[str]
    generated: bool
    output_dir: Optional[Path] = None
    files: tuple[str, ...] = ()
    error: str = ""


def resolve_codex_executable(
    explicit_path: Optional[str | Path] = None,
) -> Optional[str]:
    """Resolve an executable without assuming a particular IDE install path."""

    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.is_file():
            return str(candidate)
    configured = str(os.environ.get("SCREPH_CODEX_EXECUTABLE") or "").strip()
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
    return shutil.which("codex")


def _terminate_process(process: subprocess.Popen[str]) -> None:
    try:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=1.0)
    except Exception:
        try:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=1.0)
        except Exception:
            pass


def probe_initialize(
    executable: Optional[str | Path] = None,
    *,
    timeout_seconds: float = 3.0,
    client_version: str = "0.1.0",
) -> AppServerProbeResult:
    """Perform only the App Server initialize request."""

    resolved = resolve_codex_executable(executable)
    if not resolved:
        return AppServerProbeResult(
            executable=None,
            initialize_response=None,
            available=False,
            error="codex executable not found",
        )

    try:
        process = subprocess.Popen(
            [resolved, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
    except Exception as exc:
        return AppServerProbeResult(
            executable=resolved,
            initialize_response=None,
            available=False,
            error=f"failed to start app-server: {exc}",
        )

    lines: queue.Queue[str] = queue.Queue()

    def _read_lines() -> None:
        stdout = process.stdout
        if stdout is None:
            return
        try:
            for line in stdout:
                lines.put(line)
        finally:
            lines.put("")

    reader = threading.Thread(target=_read_lines, daemon=True)
    reader.start()
    request = {
        "method": "initialize",
        "id": 0,
        "params": {
            "clientInfo": {
                "name": "screph_codex_app_server_spike",
                "title": "Screph Codex App Server Probe",
                "version": client_version,
            }
        },
    }
    try:
        if process.stdin is None:
            raise RuntimeError("app-server stdin is unavailable")
        process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        process.stdin.flush()
        deadline_response: Optional[Mapping[str, Any]] = None
        deadline = max(0.1, float(timeout_seconds))
        while True:
            try:
                raw = lines.get(timeout=deadline)
            except queue.Empty:
                raise TimeoutError(
                    f"initialize response timeout after {deadline:.1f}s"
                )
            if not raw:
                break
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("id") == 0:
                deadline_response = payload
                break
        if deadline_response is None:
            raise RuntimeError("app-server exited without initialize response")
        if "error" in deadline_response:
            return AppServerProbeResult(
                executable=resolved,
                initialize_response=deadline_response,
                available=False,
                error=str(deadline_response["error"]),
            )
        return AppServerProbeResult(
            executable=resolved,
            initialize_response=deadline_response,
            available=True,
        )
    except Exception as exc:
        return AppServerProbeResult(
            executable=resolved,
            initialize_response=None,
            available=False,
            error=str(exc),
        )
    finally:
        _terminate_process(process)


def probe_schema(
    executable: Optional[str | Path] = None,
) -> AppServerSchemaResult:
    """Generate the installed protocol schema into an ephemeral temp directory."""

    resolved = resolve_codex_executable(executable)
    if not resolved:
        return AppServerSchemaResult(
            executable=None,
            generated=False,
            error="codex executable not found",
        )
    try:
        with tempfile.TemporaryDirectory(prefix="screph_codex_schema_") as raw_dir:
            output_dir = Path(raw_dir)
            completed = subprocess.run(
                [
                    resolved,
                    "app-server",
                    "generate-json-schema",
                    "--out",
                    str(output_dir),
                ],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
            files = tuple(sorted(path for path in output_dir.rglob("*") if path.is_file()))
            if completed.returncode != 0 or not files:
                details = (completed.stderr or completed.stdout or "").strip()
                return AppServerSchemaResult(
                    executable=resolved,
                    generated=False,
                    error=details or f"schema command exited {completed.returncode}",
                )
            # The temp directory is intentionally removed at return.  The
            # paths are useful only as a count/evidence during this call.
            return AppServerSchemaResult(
                executable=resolved,
                generated=True,
                files=tuple(path.name for path in files),
            )
    except Exception as exc:
        return AppServerSchemaResult(
            executable=resolved,
            generated=False,
            error=str(exc),
        )


def probe_codex_app_server(
    executable: Optional[str | Path] = None,
) -> AppServerProbeResult:
    """Run the minimal handshake probe; schema probing remains explicit."""

    return probe_initialize(executable)


__all__ = [
    "AppServerProbeResult",
    "AppServerSchemaResult",
    "resolve_codex_executable",
    "probe_initialize",
    "probe_schema",
    "probe_codex_app_server",
]
