"""Runtime dependency probe helpers."""

from __future__ import annotations

import json
import locale
import ntpath
import os
import posixpath
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from screph_process import platform_support
from utils.runtime_detection import is_packaged_runtime


@dataclass(frozen=True)
class ProbeResult:
    status: str
    path: str = ""
    version: str = ""
    error: str = ""

    @property
    def is_valid(self) -> bool:
        return self.status == "valid"


def probe_executable(path: str | Path) -> ProbeResult:
    candidate = Path(path)
    if not candidate.exists():
        return ProbeResult(status="missing", path=str(candidate))
    if not candidate.is_file():
        return ProbeResult(status="broken", path=str(candidate), error="Not a file")
    return ProbeResult(status="valid", path=str(candidate))


def probe_executable_command(
    path: str | Path,
    *,
    version_args: Sequence[str] = (),
    timeout_sec: int = 10,
) -> ProbeResult:
    candidate_probe = probe_executable(path)
    if not candidate_probe.is_valid or not version_args:
        return candidate_probe

    try:
        completed = subprocess.run(
            [candidate_probe.path, *version_args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=(
                subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            ),
        )
    except subprocess.TimeoutExpired as exc:
        return ProbeResult(
            status="broken",
            path=candidate_probe.path,
            error=f"Executable probe timed out after {timeout_sec}s: {exc}",
        )
    except Exception as exc:
        return ProbeResult(status="broken", path=candidate_probe.path, error=str(exc))

    output = (completed.stdout or completed.stderr or "").strip()
    version = output.splitlines()[0] if output else ""
    if completed.returncode == 0:
        return ProbeResult(
            status="valid",
            path=candidate_probe.path,
            version=version,
        )
    return ProbeResult(
        status="broken",
        path=candidate_probe.path,
        version=version,
        error=output[-800:] or f"Probe exited with {completed.returncode}",
    )


def probe_python_environment(
    command: Sequence[str],
    *,
    required_imports: Iterable[str] = (),
    timeout_sec: int = 15,
) -> ProbeResult:
    imports = tuple(str(item).strip() for item in required_imports if str(item).strip())
    script = (
        "import importlib, json, sys\n"
        f"mods = {imports!r}\n"
        "missing = []\n"
        "for name in mods:\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except Exception as exc:\n"
        "        missing.append({'name': name, 'error': str(exc)})\n"
        "payload = {'executable': sys.executable, 'version': sys.version.split()[0], 'missing': missing}\n"
        "print(json.dumps(payload, ensure_ascii=False))\n"
        "raise SystemExit(1 if missing else 0)\n"
    )
    try:
        completed = subprocess.run(
            [*command, "-I", "-B", "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=(
                subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            ),
        )
    except FileNotFoundError:
        return ProbeResult(status="missing", path=" ".join(command), error="Python executable was not found")
    except subprocess.TimeoutExpired as exc:
        return ProbeResult(
            status="broken",
            path=" ".join(command),
            error=f"Probe timed out after {timeout_sec}s: {exc}",
        )
    except Exception as exc:
        return ProbeResult(status="broken", path=" ".join(command), error=str(exc))

    stdout = (completed.stdout or "").strip()
    payload: dict[str, object] = {}
    if stdout:
        try:
            payload = json.loads(stdout.splitlines()[-1])
        except (ValueError, RecursionError):
            payload = {}
    if (type(payload) is not dict or type(payload.get("executable")) is not str
            or not payload["executable"].strip() or type(payload.get("version")) is not str
            or not payload["version"].strip() or type(payload.get("missing")) is not list):
        return ProbeResult(status="broken", path=" ".join(command), error="Invalid Python probe response")
    executable = payload["executable"]
    version = payload["version"]

    missing = payload.get("missing")
    if missing:
        return ProbeResult(
            status="broken",
            path=executable,
            version=version,
            error=f"Missing imports: {missing!r}",
        )
    if completed.returncode == 0:
        return ProbeResult(status="valid", path=executable, version=version)
    stderr_tail = (completed.stderr or "").strip()[-800:]
    return ProbeResult(
        status="broken",
        path=executable,
        version=version,
        error=stderr_tail or f"Probe exited with {completed.returncode}",
    )


_PYTHON_DISCOVERY_TIMEOUT = 3.0
_PYTHON_DISCOVERY_MAX_OUTPUT_BYTES = 64 * 1024
_PYTHON_DISCOVERY_MAX_ROWS = 64
_PYTHON_DISCOVERY_MAX_CANDIDATES = 128
_PYTHON_DISCOVERY_MAX_PATH_CHARS = 4096


def _python_discovery_path(value: object, *, windows: bool) -> str | None:
    if (type(value) is not str or not value or len(value) > _PYTHON_DISCOVERY_MAX_PATH_CHARS
            or any(ord(char) < 32 for char in value)):
        return None
    paths = ntpath if windows else posixpath
    if not paths.isabs(value) or (windows and not ntpath.splitdrive(value)[0]):
        return None
    path = paths.normpath(value)
    if windows:
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        alias_directory = ntpath.normcase(ntpath.normpath(ntpath.join(local_app_data, "Microsoft", "WindowsApps")))
        if (local_app_data and ntpath.normcase(ntpath.dirname(path)) == alias_directory
                and ntpath.basename(path).lower() in {"python.exe", "python3.exe"}):
            return None  # Unattended execution can open Store or initiate installation.
    try:
        return path if Path(path).is_file() else None
    except (OSError, ValueError):
        return None


def _python_discovery_which(name: str, *, windows: bool) -> str | None:
    try:
        return _python_discovery_path(shutil.which(name), windows=windows)
    except (OSError, ValueError):
        return None


def _run_python_enumerator(command: Sequence[str]) -> tuple[bytes, bytes] | None:
    """Known registry commands, with bounded time and response parsing.

    Temporary files avoid unbounded pipe capture in memory. They are not a
    hard disk quota or process-tree isolation for arbitrary worker commands.
    """
    try:
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            completed = subprocess.run(
                list(command), stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                timeout=_PYTHON_DISCOVERY_TIMEOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            if completed.returncode != 0:
                return None
            stdout.seek(0)
            stderr.seek(0)
            output = stdout.read(_PYTHON_DISCOVERY_MAX_OUTPUT_BYTES + 1)
            errors = stderr.read(_PYTHON_DISCOVERY_MAX_OUTPUT_BYTES + 1)
            if len(output) + len(errors) > _PYTHON_DISCOVERY_MAX_OUTPUT_BYTES:
                return None
            return output, errors
    except (OSError, subprocess.SubprocessError):
        return None


def _windows_launcher_python_paths(output: bytes) -> list[str]:
    try:
        text = output.decode("utf-16" if output.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    except UnicodeError:
        try:
            text = output.decode(locale.getpreferredencoding(False))
        except (LookupError, UnicodeError):
            return []
    paths = []
    for line in text.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            continue
        tag, path = parts
        legacy_version = tag[1:].split("-", 1)[0].split(".") if tag.startswith("-") else []
        if not ((tag.startswith("-V:") and len(tag) > 3)
                or (legacy_version and all(part.isdecimal() for part in legacy_version))):
            continue
        path = path.lstrip("* ").removesuffix(" *").strip()
        if len(path) > 1 and path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        if path:
            paths.append(path)
            if len(paths) == _PYTHON_DISCOVERY_MAX_ROWS:
                break
    return paths


def _conda_python_paths(output: bytes, *, windows: bool) -> list[str]:
    try:
        document = json.loads(output)
    except (UnicodeError, ValueError, RecursionError):
        return []
    if type(document) is not dict or type(document.get("envs")) is not list:
        return []
    paths = ntpath if windows else posixpath
    candidates = []
    for prefix in document["envs"][:_PYTHON_DISCOVERY_MAX_ROWS]:
        if (type(prefix) is not str or not prefix or len(prefix) > _PYTHON_DISCOVERY_MAX_PATH_CHARS
                or not paths.isabs(prefix)):
            continue
        candidates.append(paths.join(prefix, "python.exe") if windows else paths.join(prefix, "bin", "python"))
    return candidates


def detect_global_python_candidates() -> list[tuple[str, ...]]:
    """Find concrete existing files from finite registered sources, without scanning.

    Discovery does not prove interpreter compatibility or required imports;
    the existing selected-environment probe remains responsible for those.
    """
    windows = platform_support.current_platform() == "windows"
    paths = ntpath if windows else posixpath
    candidates: list[tuple[str, ...]] = []
    seen: set[str] = set()

    def add(value):
        if len(candidates) >= _PYTHON_DISCOVERY_MAX_CANDIDATES:
            return
        path = _python_discovery_path(value, windows=windows)
        if path is None:
            return
        key = ntpath.normcase(path) if windows else path
        if key not in seen:
            seen.add(key)
            candidates.append((path,))

    current_executable = getattr(sys, "executable", "")
    if (not is_packaged_runtime(module_globals=globals())
            and type(current_executable) is str
            and paths.basename(current_executable).lower().startswith("python")):
        add(current_executable)
    for name in ("python3", "python"):
        add(_python_discovery_which(name, windows=windows))

    launcher = _python_discovery_which("py", windows=windows) if windows else None
    if launcher:
        output = _run_python_enumerator((launcher, "-0p"))
        if output is not None:
            # Legacy launcher versions may print their listing on stderr.
            listed = _windows_launcher_python_paths(output[0]) + _windows_launcher_python_paths(output[1])
            for path in listed[:_PYTHON_DISCOVERY_MAX_ROWS]:
                add(path)
    # Concrete listing avoids py -3, which can trigger a manager installation.
    conda = _python_discovery_which("conda", windows=windows)
    if conda:
        output = _run_python_enumerator((conda, "env", "list", "--json"))
        if output is not None:
            for path in _conda_python_paths(output[0], windows=windows):
                add(path)
    return candidates


def detect_global_executable_candidates(
    names: Iterable[str],
    *,
    known_paths: Iterable[str | Path] = (),
) -> list[Path]:
    candidates: list[Path] = []
    for known_path in known_paths:
        if str(known_path or "").strip():
            candidates.append(Path(known_path).expanduser())
    for name in names:
        normalized = str(name or "").strip()
        if not normalized:
            continue
        found = shutil.which(normalized)
        if found:
            candidates.append(Path(found))

    deduped: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve())
        except Exception:
            key = str(candidate)
        normalized_key = key.lower() if sys.platform == "win32" else key
        if normalized_key in seen:
            continue
        seen.add(normalized_key)
        deduped.append(candidate)
    return deduped
