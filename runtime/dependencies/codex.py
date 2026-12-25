"""Pinned native Codex package, shared by account, voice and external code tools.

No authentication or model requests during installation. Credentials and history
belong to Codex's separate account home, never to the removable runtime directory.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import platform
import re
import shutil
import tarfile
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from screph_process import platform_support
from .install_process import InstallProcess
from utils.app_paths import get_runtime_file, get_resource_file

COMPONENT_ID = "codex.runtime"
VERSION = "0.159.2"
TARGET = "x86_64-pc-windows-msvc"
ARCHIVE = f"codex-package-{TARGET}.tar.zst"
URL = f"https://github.com/openai/codex/releases/download/rust-v{VERSION}/{ARCHIVE}"
SIZE = 116901172
SHA256 = "57133a65c41976304cfcd24367c4b7e297562ffe2efe4a6ebe560c9a8843aeb8"
_thread_lock = threading.RLock()
REQUIRED_FILES = ("bin/codex.exe", "bin/codex-code-mode-host.exe",
                  "codex-resources/codex-command-runner.exe",
                  "codex-resources/codex-windows-sandbox-setup.exe", "codex-path/rg.exe")


class CodexRuntimeError(RuntimeError):
    def __init__(self, message: str, code: str = "runtime_unavailable"):
        super().__init__(message)
        self.code = code


def native_executable_name() -> str:
    return "codex.exe" if platform_support.current_platform() == "windows" else "codex"


def _require_managed_platform() -> None:
    if platform_support.current_platform() != "windows":
        raise CodexRuntimeError("Managed Codex installation requires Windows x64.", "unsupported_platform")


def _require_available_source(source: str) -> None:
    from .manifest import default_runtime_dependency_manifest
    component = default_runtime_dependency_manifest().component(COMPONENT_ID)
    if source not in component.available_sources():
        raise CodexRuntimeError(
            f"Codex runtime source {source!r} is unavailable on {platform_support.current_platform()}.",
            "unsupported_platform")


def runtime_root() -> Path:
    return get_runtime_file("deps", "codex").resolve()


def account_home(settings_manager=None) -> Path:
    from runtime.agent_hosts.codex.account_profile import selected_account_profile
    return selected_account_profile(settings_manager).home


def _read_descriptor(root: Path) -> dict:
    path = root / "active.json"
    if not path.exists():
        return {}
    if path.is_symlink() or path.stat().st_size > 8192:
        raise CodexRuntimeError("Invalid Codex installation descriptor.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise CodexRuntimeError("Invalid Codex installation descriptor.") from exc
    if (not isinstance(value, dict) or not re.fullmatch(r"\d+\.\d+\.\d+", str(value.get("version", "")))
            or value.get("target") != TARGET or not re.fullmatch(r"[a-f0-9]{32}", str(value.get("directory", "")))):
        raise CodexRuntimeError("Incompatible Codex installation descriptor.", "runtime_incompatible")
    return value


def managed_executable(root: Path | None = None) -> Path:
    _require_managed_platform()
    root = root or runtime_root()
    descriptor = _read_descriptor(root)
    candidate = root / descriptor.get("directory", "not-installed") / "bin" / "codex.exe"
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise CodexRuntimeError("Codex package escapes the managed runtime directory.")
    if descriptor:
        package = candidate.parent.parent
        for name in REQUIRED_FILES:
            item = package / name
            if not item.is_file() or not item.resolve().is_relative_to(package.resolve()):
                raise CodexRuntimeError("Codex package is incomplete. Reinstall the managed runtime.")
    return candidate


def selected_executable(settings_manager) -> Path:
    """Cheap resolution only; never start a process from widget construction."""
    from .service import RuntimeDependencyService
    policy = RuntimeDependencyService(settings_manager=settings_manager).load_policy()[COMPONENT_ID]
    if not policy["enabled"] or policy["selected_source"] == "skip":
        raise CodexRuntimeError("Codex runtime is disabled.", "runtime_disabled")
    source = policy["selected_source"]
    _require_available_source(source)
    if source == "local":
        return managed_executable()
    if source == "custom":
        raw = policy.get("custom_path", "")
    elif source == "global":
        # Global is an explicit selection, never a fallback for local/custom.
        raw = shutil.which(native_executable_name()) or ""
    else:
        raise CodexRuntimeError("Unsupported Codex runtime source.")
    if not raw or not Path(raw).is_absolute():
        raise CodexRuntimeError(f"Select an absolute path to the native {native_executable_name()}.")
    return Path(raw).resolve()


def choose_source(settings_manager, *, custom_path: str = "", source: str = "") -> None:
    from .service import RuntimeDependencyService
    service = RuntimeDependencyService(settings_manager=settings_manager)
    policy = service.load_policy()
    source = source or ("custom" if custom_path else "local")
    if source not in {"local", "global", "custom"} or (source == "custom" and not custom_path):
        raise CodexRuntimeError("Invalid Codex runtime selection.", "settings_failed")
    _require_available_source(source)
    policy[COMPONENT_ID].update(enabled=True, selected_source=source,
                                custom_path=custom_path, local_path="")
    if settings_manager.set_setting("runtime_dependencies.components", policy) is False:
        raise CodexRuntimeError("Cannot save Codex runtime selection.", "settings_failed")


def probe(executable: Path) -> str:
    """Inspect a native Codex binary; its version recommendation is advisory."""
    executable = Path(executable).expanduser().resolve()
    host = platform_support.current_platform()
    if host not in {"windows", "linux"}:
        raise CodexRuntimeError("Codex runtime is unavailable on this platform.", "unsupported_platform")
    if not executable.is_file() or (host == "windows" and executable.suffix.lower() != ".exe"):
        raise CodexRuntimeError("Native Codex executable is missing.")
    if host == "linux":
        _check_linux_executable(executable)
    # subprocess.run's Windows timeout cleanup calls communicate() without a
    # deadline. An inherited output pipe can then keep version discovery (and
    # native turn cancellation) blocked after the root process has exited.
    process = InstallProcess([str(executable), "--version"], cwd=executable.parent,
                             timeout=5, cleanup_seconds=2, max_stdout_bytes=4096,
                             max_stderr_bytes=4096, max_output_bytes=8192)
    try:
        result = process.run()
    except OSError as exc:
        raise CodexRuntimeError("Cannot inspect Codex runtime.") from exc
    if not result.cleanup_complete and process.finish_cleanup() is not True:
        error = CodexRuntimeError("Codex runtime probe cleanup is still pending.",
                                  "runtime_probe_cleanup_pending")
        error.probe_process = process
        error.primary_error_code = result.error_code
        raise error
    process_error = result.error_code or process.error_code
    if process_error or result.cancelled:
        error = CodexRuntimeError("Cannot inspect Codex runtime.")
        error.primary_error_code = process_error
        raise error
    number = rb"(?:0|[1-9][0-9]*)"
    prerelease_id = rb"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    match = re.fullmatch(
        rb"codex-cli (" + number + rb"\." + number + rb"\." + number
        + rb"(?:-" + prerelease_id + rb"(?:\." + prerelease_id + rb")*)?"
        + rb"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)\s*",
        result.stdout,
    )
    if result.returncode or not match:
        raise CodexRuntimeError("The selected executable did not report a valid Codex version.", "runtime_incompatible")
    return match[1].decode("ascii")


def is_recommended_version(version: str) -> bool:
    """Whether this is the exact version qualified for the managed package."""
    return version == VERSION


def _check_linux_executable(executable: Path) -> None:
    architecture = platform.machine().lower()
    machine = {"x86_64": 62, "amd64": 62, "aarch64": 183, "arm64": 183}.get(architecture)
    if machine is None:
        raise CodexRuntimeError("Codex runtime requires Linux x86_64 or aarch64.", "unsupported_platform")
    if not os.access(executable, os.X_OK):
        raise CodexRuntimeError("The selected Codex file is not executable.")
    try:
        with executable.open("rb") as stream:
            header = stream.read(64)
    except OSError as exc:
        raise CodexRuntimeError("Cannot inspect native Codex executable.") from exc
    if (len(header) != 64 or header[:4] != b"\x7fELF" or header[4:7] != b"\x02\x01\x01"
            or int.from_bytes(header[16:18], "little") not in {2, 3}
            or int.from_bytes(header[18:20], "little") != machine):
        raise CodexRuntimeError(
            "Select a native Linux Codex ELF executable matching this host architecture.", "runtime_incompatible")


@contextmanager
def runtime_lock(root: Path | None = None):
    """Short launch admission / exclusive installation lock across processes."""
    root = root or runtime_root()
    root.mkdir(parents=True, exist_ok=True)
    if not _thread_lock.acquire(blocking=False):
        raise CodexRuntimeError("Codex installation is busy.", "runtime_busy")
    try:
        with _file_lock(root):
            yield
    finally:
        _thread_lock.release()


@contextmanager
def _file_lock(root: Path):
    if platform_support.current_platform() != "windows":
        from project_core.locking import AdvisoryFileLock, LockUnavailableError
        lock = AdvisoryFileLock(root / "install.lock", timeout_seconds=0)
        try:
            lock.acquire()
        except LockUnavailableError as exc:
            cause = exc.__cause__
            if isinstance(cause, OSError):
                contention = {errno.EAGAIN, errno.EWOULDBLOCK}
                # AdvisoryFileLock chooses the actual host primitive, including
                # Windows byte locks during simulated Linux platform tests.
                if os.name == "nt":
                    contention.add(errno.EACCES)
                if cause.errno not in contention:
                    raise cause from None
            raise CodexRuntimeError("Codex installation is busy.", "runtime_busy") from exc
        try:
            yield
        finally:
            lock.release()
        return
    # Preserve the existing Windows one-byte file contract. Linux owns a
    # separate persistent AdvisoryFileLock format in its runtime directory.
    import msvcrt
    with (root / "install.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise CodexRuntimeError("Codex installation is busy.", "runtime_busy") from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _assert_unused(root: Path) -> None:
    import psutil
    for process in psutil.process_iter(["exe", "name"]):
        try:
            exe = process.info["exe"]
            if exe and Path(exe).resolve().is_relative_to(root):
                raise CodexRuntimeError("Close Codex, ChatGPT and voice requests before updating.", "runtime_busy")
            if not exe and str(process.info["name"] or "").lower().startswith("codex"):
                raise CodexRuntimeError("Cannot verify an active Codex process.", "runtime_busy")
        except psutil.NoSuchProcess:
            continue


def _remove_owned(path: Path, root: Path) -> None:
    if path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(root.resolve()) or path.resolve() == root.resolve():
        raise CodexRuntimeError("Invalid Codex cleanup path.")
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _extract(archive: Path, destination: Path, cancelled=lambda: False) -> None:
    import zstandard
    seen = set()
    total = 0
    with archive.open("rb") as source, zstandard.ZstdDecompressor().stream_reader(source) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for member in tar:
                if cancelled():
                    raise CodexRuntimeError("Installation cancelled.", "cancelled")
                name = member.name.replace("\\", "/")
                parts = PurePosixPath(name).parts
                if (not parts or name.startswith("/") or any(p in {"..", "."} or ":" in p
                        or p.endswith((".", " ")) or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", p)
                        for p in parts) or not (member.isfile() or member.isdir())):
                    raise CodexRuntimeError("Unsafe Codex archive member.", "invalid_archive")
                key = "/".join(parts).casefold()
                if key in seen or len(seen) >= 20000:
                    raise CodexRuntimeError("Duplicate or excessive Codex archive members.", "invalid_archive")
                seen.add(key)
                total += member.size
                if member.size < 0 or total > 700 * 1024**2:
                    raise CodexRuntimeError("Codex archive exceeds extraction limit.", "invalid_archive")
                target = destination.joinpath(*parts)
                if not target.resolve().is_relative_to(destination.resolve()):
                    raise CodexRuntimeError("Codex archive escapes destination.", "invalid_archive")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, target.open("xb") as dst:
                        while chunk := src.read(1024 * 1024):
                            if cancelled():
                                raise CodexRuntimeError("Installation cancelled.", "cancelled")
                            dst.write(chunk)


def _package_root(staging: Path) -> Path:
    candidates = list(staging.rglob("codex-package.json"))
    if len(candidates) != 1:
        raise CodexRuntimeError("Codex package manifest is missing or ambiguous.")
    root = candidates[0].parent
    data = json.loads(candidates[0].read_text(encoding="utf-8"))
    if (data.get("layoutVersion") != 1 or data.get("version") != VERSION
            or data.get("target") != TARGET or data.get("variant") != "codex"
            or data.get("entrypoint") != "bin/codex.exe"):
        raise CodexRuntimeError("Codex package manifest is incompatible.", "runtime_incompatible")
    for name in REQUIRED_FILES:
        if not (root / name).is_file():
            raise CodexRuntimeError(f"Codex package file is missing: {name}")
    return root


def install(*, root: Path | None = None, progress=None, cancelled=lambda: False,
            archive_path: Path | None = None) -> str:
    _require_managed_platform()
    from utils.server_client import download_url_to_file
    root = root or runtime_root()
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise CodexRuntimeError("This Codex package requires Windows x64.", "unsupported_platform")
    with runtime_lock(root):
        _assert_unused(root)
        if shutil.disk_usage(root).free < 1100 * 1024**2:
            raise CodexRuntimeError("Codex installation requires 1.1 GiB of free staging space.", "disk_full")
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=root))
        candidate = root / uuid.uuid4().hex
        activated = False
        try:
            archive = archive_path or staging / ARCHIVE
            if archive_path is None:
                def report(label, downloaded, total):
                    if progress:
                        progress(label, downloaded, SIZE)
                download_url_to_file(url=URL, destination=archive, label="Codex", timeout_sec=3,
                                     allowed_redirect_hosts=("release-assets.githubusercontent.com",),
                                     progress_callback=report, cancellation_callback=cancelled, max_bytes=SIZE)
            if cancelled():
                raise CodexRuntimeError("Installation cancelled.", "cancelled")
            with archive.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if archive.stat().st_size != SIZE or digest != SHA256:
                raise CodexRuntimeError("Codex download checksum or size mismatch.", "integrity_error")
            unpacked = staging / "unpacked"
            unpacked.mkdir()
            _extract(archive, unpacked, cancelled)
            package = _package_root(unpacked)
            shutil.copyfile(get_resource_file("third_party_notices", "CODEX_APACHE-2.0.txt"),
                            package / "SCREPH-UPSTREAM-NOTICES.txt")
            if probe(package / "bin/codex.exe") != VERSION:
                raise CodexRuntimeError("Codex package version mismatch.", "runtime_incompatible")
            inventory = {}
            for path in package.rglob("*"):
                if cancelled():
                    raise CodexRuntimeError("Installation cancelled.", "cancelled")
                if path.is_file():
                    with path.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    inventory[path.relative_to(package).as_posix()] = {
                        "size": path.stat().st_size, "sha256": digest}
            (package / "screph-inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
            if cancelled():
                raise CodexRuntimeError("Installation cancelled.", "cancelled")
            os.replace(package, candidate)
            descriptor = {"version": VERSION, "target": TARGET, "directory": candidate.name}
            temp = staging / "active.json"
            temp.write_text(json.dumps(descriptor), encoding="utf-8")
            os.replace(temp, root / "active.json")
            activated = True
            # Publish first; a failed download/extraction never replaces the working version.
            # Old owned package directories are expendable after successful activation.
            for old in root.iterdir():
                if old != candidate and re.fullmatch(r"[a-f0-9]{32}", old.name):
                    try:
                        _remove_owned(old, root)
                    except OSError:
                        import logging
                        logging.getLogger(__name__).warning("Old Codex package cleanup is pending: %s", old)
            return str(candidate / "bin/codex.exe")
        finally:
            _remove_owned(staging, root)
            # Orphan candidates are never activated/reused after failed publication.
            if candidate.exists() and not activated:
                _remove_owned(candidate, root)


def remove(*, root: Path | None = None) -> None:
    _require_managed_platform()
    root = root or runtime_root()
    with runtime_lock(root):
        _assert_unused(root)
        for child in root.iterdir():
            if child.name != "install.lock":
                _remove_owned(child, root)


def child_environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "OPENAI_", "CHATGPT_"))}
    env["CODEX_HOME"] = str(account_home())
    return env
