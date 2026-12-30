from __future__ import annotations

import faulthandler
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import traceback
import zipfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from utils.app_paths import get_runtime_file
from utils.crash_diagnostics import CrashDiagnostics
from utils.file_publication import publish_staged_file, write_json_atomic
from utils.platform_info import platform_description


logger = logging.getLogger(__name__)

DIAGNOSTICS_REPORT_SCHEMA_VERSION = "0.1.0"
_FAULTHANDLER_LOCK = threading.RLock()
_FAULTHANDLER_OWNER: CrashReportManager | None = None
# RPC_E_CANTCALLOUT_ININPUTSYNCCALL: faulthandler logs it first-chance, the program handles it and goes on.
_HARMLESS_FAULT_ENTRY = "Windows fatal exception: code 0x8001010d"
_FAULTHANDLER_READ_LIMIT = 4 * 1024 * 1024


def _native_thread_policy(requested: bool) -> tuple[bool, str]:
    # Windows VEH also observes handled HRESULTs (e.g. RPC_E_CANTCALLOUT_
    # ININPUTSYNCCALL). CPython 3.12 walks other running threads without the
    # GIL there; observed secondary AVs in PyCode_Addr2Line killed startup.
    # Keep native diagnostics on the faulting thread. Explicit, GIL-held
    # snapshots retain the user's all_threads preference.
    if sys.platform == "win32" and sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12):
        return False, "windows_cpython312_current_thread"
    return requested, "user_preference"


def _faulthandler_log_reports_crash(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            data = stream.read(_FAULTHANDLER_READ_LIMIT + 1)
    except OSError:
        return path.exists()
    text = data.decode("utf-8", errors="replace").strip()
    if not text:
        return False
    if len(data) > _FAULTHANDLER_READ_LIMIT or not text.startswith(_HARMLESS_FAULT_ENTRY):
        return True
    rest = text.replace(_HARMLESS_FAULT_ENTRY, "")
    return any(marker in rest for marker in ("Windows fatal exception:", "Fatal Python error:", "Timeout ("))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _isoformat(value: datetime | None = None) -> str:
    dt = value or _utc_now()
    return dt.isoformat().replace("+00:00", "Z")


def get_crash_reports_dir() -> Path:
    return get_runtime_file("logs", "crash_reports")


def get_diagnostics_exports_dir() -> Path:
    return get_runtime_file("logs", "diagnostics")


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return bool(value)


def _coerce_int(value: Any, default: int, minimum: int = 1, maximum: int = 100) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    return max(minimum, min(maximum, parsed))


DETAILED_DIAGNOSTICS_SETTING = "logging.crash_reports.detailed_enabled"
AUTO_SEND_SETTING = "logging.crash_reports.auto_send"
# Explicit override for one run: 1/true/yes/on enables, 0/false/no/off disables,
# taking precedence over the setting and over a debug run (main.py --verbose).
DETAILED_DIAGNOSTICS_ENV = "SCREPH_CRASH_DIAGNOSTICS"
_ENV_ON = frozenset({"1", "true", "yes", "on"})
_ENV_OFF = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class DetailedDiagnosticsState:
    """Whether the detailed level of crash diagnostics records this session.

    Crash reporting has two levels with one owner. The minimal level is always
    on while ``logging.crash_reports.enabled`` is true: faulthandler file,
    ``session.json`` written at start ("running") and at a clean exit, Python
    exception hooks. A report whose state is not ``clean_shutdown`` is the
    first-crash evidence. The detailed level adds GUI input breadcrumbs,
    heartbeat runtime snapshots and start/stop context, written while the user
    works; it is off by default for interface responsiveness.

    ``source`` names who decided: ``setting`` (the user's preference, also the
    Selector menu toggle), ``environment`` (``SCREPH_CRASH_DIAGNOSTICS``) or
    ``debug_run`` (``main.py --verbose``). Only ``setting`` changes at runtime.
    """

    active: bool
    source: str = "setting"

    @property
    def user_controllable(self) -> bool:
        return self.source == "setting"


def _detailed_override(
    *, debug_run: bool, environ=None
) -> DetailedDiagnosticsState | None:
    value = str((os.environ if environ is None else environ).get(
        DETAILED_DIAGNOSTICS_ENV, ""
    )).strip().lower()
    if value in _ENV_ON:
        return DetailedDiagnosticsState(True, "environment")
    if value in _ENV_OFF:
        return DetailedDiagnosticsState(False, "environment")
    if debug_run:
        return DetailedDiagnosticsState(True, "debug_run")
    return None


def resolve_detailed_diagnostics(
    preference: bool, *, debug_run: bool = False, environ=None
) -> DetailedDiagnosticsState:
    override = _detailed_override(debug_run=debug_run, environ=environ)
    return override or DetailedDiagnosticsState(bool(preference), "setting")


@dataclass(frozen=True)
class CrashReportSettings:
    enabled: bool = True
    detailed_enabled: bool = False
    native_enabled: bool = True
    all_threads: bool = True
    session_log_enabled: bool = True
    keep_reports: int = 10

    @classmethod
    def from_settings_manager(cls, settings_manager=None) -> "CrashReportSettings":
        if settings_manager is None:
            return cls()

        getter = settings_manager.get_setting
        return cls(
            enabled=_coerce_bool(
                getter(
                    "logging.crash_reports.enabled", True, expected_type=bool
                ),
                True,
            ),
            detailed_enabled=_coerce_bool(
                getter(DETAILED_DIAGNOSTICS_SETTING, False, expected_type=bool),
                False,
            ),
            native_enabled=_coerce_bool(
                getter(
                    "logging.crash_reports.native_enabled", True, expected_type=bool
                ),
                True,
            ),
            all_threads=_coerce_bool(
                getter(
                    "logging.crash_reports.all_threads", True, expected_type=bool
                ),
                True,
            ),
            session_log_enabled=_coerce_bool(
                getter(
                    "logging.crash_reports.session_log_enabled",
                    True,
                    expected_type=bool,
                ),
                True,
            ),
            keep_reports=_coerce_int(
                getter(
                    "logging.crash_reports.keep_reports", 10, expected_type=int
                ),
                10,
            ),
        )


@dataclass(frozen=True)
class DiagnosticsBundleEntry:
    source_path: str
    archive_path: str
    size_bytes: int


@dataclass(frozen=True)
class SavedCrashReport:
    report_dir: Path
    session_id: str
    state: str
    updated_at: str
    exception_type: str
    exception_message: str
    has_exception_details: bool
    has_faulthandler_log: bool
    is_current_session: bool = False


def _iter_runtime_log_files(configured_log_file: str | None = None) -> list[Path]:
    logs_dir = get_runtime_file("logs")
    result: list[Path] = []
    if logs_dir.exists():
        for path in sorted(logs_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in {".log", ".txt"}:
                result.append(path)
    configured = str(configured_log_file or "").strip()
    if configured:
        configured_path = Path(configured)
        if configured_path.exists() and configured_path not in result:
            result.append(configured_path)
    return result


def _collect_tree_entries(base_dir: Path, prefix: str) -> list[DiagnosticsBundleEntry]:
    if not base_dir.exists():
        return []
    entries: list[DiagnosticsBundleEntry] = []
    for path in sorted(base_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base_dir).as_posix()
        entries.append(
            DiagnosticsBundleEntry(
                source_path=os.fspath(path),
                archive_path=f"{prefix}/{rel}",
                size_bytes=int(path.stat().st_size),
            )
        )
    return entries


def _collect_log_entries(paths: list[Path]) -> list[DiagnosticsBundleEntry]:
    entries: list[DiagnosticsBundleEntry] = []
    seen_paths: set[Path] = set()
    names: set[str] = set()
    for path in paths:
        if not path.exists() or not path.is_file():
            continue
        resolved = path.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        name = path.name
        index = 1
        while name.casefold() in names:
            index += 1
            name = f"{index}_{path.name}"
        names.add(name.casefold())
        entries.append(
            DiagnosticsBundleEntry(
                source_path=os.fspath(path),
                archive_path=f"logs/{name}",
                size_bytes=int(path.stat().st_size),
            )
        )
    return entries


def _diagnostics_report_payload(
    entries: list[DiagnosticsBundleEntry],
    *,
    diagnostics_kind: str,
) -> dict[str, Any]:
    return {
        "json_role": "diagnostics_report",
        "schema_version": 1,
        "schema_version_semver": DIAGNOSTICS_REPORT_SCHEMA_VERSION,
        "producer": "Screph",
        "created_at": _isoformat(),
        "diagnostics_kind": diagnostics_kind,
        "files": [
            {
                "role": "diagnostics_file",
                "ref": entry.archive_path,
                "source_path": entry.source_path,
                "size_bytes": int(entry.size_bytes),
            }
            for entry in entries
        ],
    }


def _write_manifest_to_archive(
    archive: zipfile.ZipFile,
    entries: list[DiagnosticsBundleEntry],
    *,
    diagnostics_kind: str,
) -> None:
    written_entries: list[DiagnosticsBundleEntry] = []
    names: set[str] = {"diagnostics_report.json"}
    for entry in entries:
        key = entry.archive_path.casefold()
        if key in names:
            raise ValueError(f"Duplicate diagnostics archive path: {entry.archive_path}")
        names.add(key)
        # Live logs may grow. Copy exactly the size observed on the opened file,
        # rather than following EOF indefinitely or writing a stale manifest size.
        with Path(entry.source_path).open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            remaining = size
            with archive.open(entry.archive_path, "w", force_zip64=True) as target:
                while remaining:
                    chunk = source.read(min(64 * 1024, remaining))
                    if not chunk:
                        raise OSError(f"Diagnostics source was truncated: {entry.source_path}")
                    target.write(chunk)
                    remaining -= len(chunk)
        written_entries.append(replace(entry, size_bytes=size))
    archive.writestr(
        "diagnostics_report.json",
        json.dumps(
            _diagnostics_report_payload(written_entries, diagnostics_kind=diagnostics_kind),
            ensure_ascii=False, indent=2,
        ),
    )


def _publish_diagnostics_bundle(
    entries: list[DiagnosticsBundleEntry], destination: Path, *, diagnostics_kind: str,
) -> Path:
    destination = destination.expanduser().resolve()
    if any(Path(entry.source_path).resolve() == destination for entry in entries):
        raise ValueError("Diagnostics destination must not replace a source file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staging_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent,
    )
    staging = Path(staging_name)
    try:
        with os.fdopen(descriptor, "w+b") as stream:
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                _write_manifest_to_archive(archive, entries, diagnostics_kind=diagnostics_kind)
            stream.flush()
            os.fsync(stream.fileno())
        publish_staged_file(staging, destination, overwrite=True)
        return destination
    finally:
        staging.unlink(missing_ok=True)


def _read_json_payload(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _build_saved_crash_report(
    report_dir: Path, *, current_dir: Path | None = None
) -> SavedCrashReport:
    report_path = report_dir.expanduser().resolve()
    session_payload = _read_json_payload(report_path / "session.json")
    exception_payload = _read_json_payload(report_path / "exception.json")
    last_exception = session_payload.get("last_exception")
    if not isinstance(last_exception, dict):
        last_exception = {}
    if not last_exception:
        handled_exception = session_payload.get("last_handled_exception")
        if isinstance(handled_exception, dict):
            last_exception = handled_exception

    exception_type = str(
        last_exception.get("exception_type")
        or exception_payload.get("exception_type")
        or ""
    )
    exception_message = str(
        last_exception.get("message") or exception_payload.get("message") or ""
    )
    has_faulthandler_log = _faulthandler_log_reports_crash(report_path / "faulthandler.log")

    current_resolved = current_dir.expanduser().resolve() if current_dir else None
    return SavedCrashReport(
        report_dir=report_path,
        session_id=str(session_payload.get("session_id") or report_path.name),
        state=str(session_payload.get("state") or ""),
        updated_at=str(session_payload.get("updated_at") or ""),
        exception_type=exception_type,
        exception_message=exception_message,
        has_exception_details=bool(exception_type or exception_message),
        has_faulthandler_log=has_faulthandler_log,
        is_current_session=current_resolved == report_path,
    )


class CrashReportManager:
    def __init__(
        self,
        settings: CrashReportSettings,
        *,
        log_file: str | None = None,
        app_version: str | None = None,
        settings_manager=None,
        debug_run: bool = False,
    ) -> None:
        self.settings = settings
        # Environment and debug-run overrides are fixed for the process.
        self._detailed_override = _detailed_override(debug_run=debug_run)
        self.log_file = str(log_file or "")
        self.app_version = str(app_version or "")
        self.settings_manager = settings_manager
        self.started_at = _utc_now()
        self.session_id = (
            f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_pid{os.getpid()}_{uuid4().hex}"
        )
        self.report_dir = get_crash_reports_dir() / self.session_id
        self.session_log_path = self.report_dir / "session.log"
        self.faulthandler_path = self.report_dir / "faulthandler.log"
        self.session_json_path = self.report_dir / "session.json"
        self.exception_json_path = self.report_dir / "exception.json"
        self.handled_exceptions_path = self.report_dir / "handled_exceptions.jsonl"
        self._session_handler: Optional[logging.Handler] = None
        self._faulthandler_file = None
        self._faulthandler_enabled = False
        self._native_all_threads, self._native_thread_policy = _native_thread_policy(settings.all_threads)
        self._faulthandler_error = ""
        self._diagnostics = CrashDiagnostics(self.report_dir, all_threads=settings.all_threads)
        self._persist_report = False
        self._started = False
        self._closed = False
        self._lock = threading.RLock()

    def start(self) -> bool:
        with self._lock:
            if self._closed:
                raise RuntimeError("Crash report session is closed")
            if self._started:
                return True
            if not self.settings.enabled:
                return False

            self.report_dir.mkdir(parents=True, exist_ok=False)
            try:
                self._write_session_payload("running")
                self._install_session_log_handler()
                self._install_faulthandler()
                # Persist the actual installation result, not just the preference.
                self._write_session_payload("running")
                self._prune_old_reports()
            except BaseException:
                self._uninstall_faulthandler()
                self._remove_session_log_handler()
                self._closed = True
                raise
            self._started = True
            detailed = self.detailed_diagnostics
            if detailed.active:
                self.record_breadcrumb("session.started")
                self.record_runtime_snapshot()
            logger.info(
                "Crash reporting initialized: %s (detailed=%s, source=%s)",
                self.report_dir, detailed.active, detailed.source,
            )
            return True

    @property
    def detailed_diagnostics(self) -> DetailedDiagnosticsState:
        return self._detailed_override or DetailedDiagnosticsState(
            bool(self.settings.detailed_enabled), "setting"
        )

    def set_detailed_preference(self, enabled: bool) -> DetailedDiagnosticsState:
        """Apply the user's preference now; GUI recording follows this state."""
        with self._lock:
            enabled = bool(enabled)
            if enabled != self.settings.detailed_enabled:
                self.settings = replace(self.settings, detailed_enabled=enabled)
                if self._started:
                    try:
                        current = _read_json_payload(self.session_json_path)
                        self._write_session_payload(str(current.get("state") or "running"))
                    except Exception:
                        logger.exception("Failed to record crash diagnostics level")
            return self.detailed_diagnostics

    def shutdown(self, exit_code: int = 0) -> None:
        with self._lock:
            if not self._started:
                return
            if self.detailed_diagnostics.active:
                self.record_breadcrumb(
                    "session.stopping", context={"exit_code": int(exit_code)}
                )
                self.record_runtime_snapshot()
            try:
                if int(exit_code) != 0:
                    self._persist_report = True
                    current_payload = _read_json_payload(self.session_json_path)
                    current_state = str(current_payload.get("state") or "")
                    failed_state = (
                        current_state
                        if current_state in {"python_exception", "handled_exception"}
                        else "failed_exit"
                    )
                    self._write_session_payload(failed_state, exit_code=exit_code)
                elif self._persist_report:
                    current_payload = _read_json_payload(self.session_json_path)
                    current_state = str(current_payload.get("state") or "")
                    self._write_session_payload(
                        current_state or "handled_exception", exit_code=exit_code
                    )
                else:
                    self._write_session_payload("clean_shutdown", exit_code=exit_code)
            except Exception:
                logger.exception("Failed to finalize crash report metadata")
                self._persist_report = True
            self._uninstall_faulthandler()
            self._remove_session_log_handler()
            self._diagnostics.close()
            self._started = False
            self._closed = True
            if not self._persist_report:
                shutil.rmtree(self.report_dir, ignore_errors=True)

    def record_unhandled_exception(
        self,
        kind: str,
        exc_type,
        exc_value,
        exc_traceback,
        *,
        thread_name: str | None = None,
        object_repr: str | None = None,
    ) -> None:
        with self._lock:
            if not self._started:
                return
            payload = {
                "kind": kind,
                "captured_at": _isoformat(),
                "thread_name": thread_name or "",
                "object": object_repr or "",
                "exception_type": getattr(exc_type, "__name__", str(exc_type or "")),
                "message": str(exc_value or ""),
                "traceback": "".join(
                    traceback.format_exception(exc_type, exc_value, exc_traceback)
                ),
            }
            self._persist_report = True
            self.record_breadcrumb("exception.unhandled", context={
                "hook": kind, "exception_type": payload["exception_type"],
                "thread_name": thread_name or threading.current_thread().name,
            })
            self.record_runtime_snapshot()
            self._diagnostics.capture_threads()
            write_json_atomic(self.exception_json_path, payload, overwrite=True)
            self._write_session_payload(
                "python_exception",
                last_exception=payload,
            )

    def record_handled_exception(
        self,
        kind: str,
        exc: BaseException,
        *,
        thread_name: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            if not self._started:
                return
            exc_type = type(exc)
            payload = {
                "kind": str(kind or ""),
                "captured_at": _isoformat(),
                "thread_name": thread_name or threading.current_thread().name,
                "exception_type": getattr(exc_type, "__name__", str(exc_type or "")),
                "message": str(exc or ""),
                "traceback": "".join(
                    traceback.format_exception(exc_type, exc, exc.__traceback__)
                ),
                "context": dict(context or {}),
            }
            self._persist_report = True
            self.record_breadcrumb("exception.handled", context={
                "hook": kind, "exception_type": payload["exception_type"],
                "thread_name": payload["thread_name"],
            })
            self.record_runtime_snapshot()
            self._diagnostics.capture_threads()
            with self.handled_exceptions_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._write_session_payload(
                "handled_exception",
                last_handled_exception=payload,
            )

    def record_breadcrumb(self, kind: str, *, context: dict | None = None) -> bool:
        with self._lock:
            if not self._started:
                return False
            return self._diagnostics.breadcrumb(kind, context)

    def record_runtime_snapshot(self, *, gui_state: dict | None = None) -> bool:
        with self._lock:
            if not self._started:
                return False
            return self._diagnostics.snapshot(gui_state)

    def build_diagnostics_bundle(self, destination: str | Path | None = None) -> Path:
        if destination is None:
            destination = get_diagnostics_exports_dir() / f"diagnostics_{uuid4().hex}.zip"
        return _publish_diagnostics_bundle(
            self.get_diagnostics_manifest(), Path(destination),
            diagnostics_kind="current_crash_session",
        )

    def get_diagnostics_manifest(self) -> list[DiagnosticsBundleEntry]:
        entries: list[DiagnosticsBundleEntry] = []
        if self.report_dir.exists():
            entries.extend(_collect_tree_entries(self.report_dir, "current_session"))
        entries.extend(_collect_log_entries(self._iter_log_files()))
        return entries

    def _iter_log_files(self) -> list[Path]:
        return _iter_runtime_log_files(self.log_file)

    def _install_session_log_handler(self) -> None:
        if not self.settings.session_log_enabled:
            return
        handler = logging.FileHandler(self.session_log_path, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - "
            "[pid=%(process)d thread=%(threadName)s ident=%(thread)d] %(message)s"
        )
        handler.setFormatter(formatter)
        setattr(handler, "_screph_preserve_on_setup", True)
        try:
            from logging_config import attach_global_module_filter

            attach_global_module_filter(handler)
        except Exception:
            pass
        logging.getLogger().addHandler(handler)
        self._session_handler = handler

    def _remove_session_log_handler(self) -> None:
        if self._session_handler is None:
            return
        try:
            logging.getLogger().removeHandler(self._session_handler)
        except Exception:
            pass
        try:
            self._session_handler.close()
        except Exception:
            pass
        self._session_handler = None

    def _install_faulthandler(self) -> None:
        global _FAULTHANDLER_OWNER
        if not self.settings.native_enabled:
            return
        with _FAULTHANDLER_LOCK:
            stream = None
            try:
                stream = self.faulthandler_path.open("w", encoding="utf-8")
                faulthandler.enable(file=stream, all_threads=self._native_all_threads)
            except Exception as error:
                if stream is not None:
                    stream.close()
                self._faulthandler_error = f"{type(error).__name__}: {error}"
                logger.exception("Failed to enable faulthandler")
                return
            previous = _FAULTHANDLER_OWNER
            self._faulthandler_file = stream
            self._faulthandler_enabled = True
            _FAULTHANDLER_OWNER = self
            if previous is not None and previous is not self:
                previous._uninstall_faulthandler()

    def _uninstall_faulthandler(self) -> None:
        global _FAULTHANDLER_OWNER
        with _FAULTHANDLER_LOCK:
            if _FAULTHANDLER_OWNER is self:
                faulthandler.disable()
                _FAULTHANDLER_OWNER = None
            self._faulthandler_enabled = False
            if self._faulthandler_file is not None:
                self._faulthandler_file.close()
                self._faulthandler_file = None

    def _write_session_payload(
        self,
        state: str,
        *,
        exit_code: int | None = None,
        last_exception: dict[str, Any] | None = None,
        last_handled_exception: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            payload = _read_json_payload(self.session_json_path)
            payload.update({
                "session_id": self.session_id,
                "state": state,
                "updated_at": _isoformat(),
                "started_at": _isoformat(self.started_at),
                "pid": os.getpid(),
                "app_version": self.app_version,
                "log_file": self.log_file,
                "report_dir": os.fspath(self.report_dir),
                "python": sys.version,
                "platform": platform_description(),
                "executable": sys.executable,
                "cwd": os.getcwd(),
                "language": self._read_language_code(),
                "settings": {
                    "enabled": self.settings.enabled,
                    "detailed_enabled": self.settings.detailed_enabled,
                    "native_enabled": self.settings.native_enabled,
                    "all_threads": self.settings.all_threads,
                    "session_log_enabled": self.settings.session_log_enabled,
                    "keep_reports": self.settings.keep_reports,
                },
                "detailed_diagnostics": {
                    "active": self.detailed_diagnostics.active,
                    "source": self.detailed_diagnostics.source,
                },
                "native_handler": {
                    "requested": self.settings.native_enabled,
                    "installed": self._faulthandler_enabled,
                    "requested_all_threads": self.settings.all_threads,
                    "all_threads": self._native_all_threads,
                    "thread_policy": self._native_thread_policy,
                    "error": self._faulthandler_error,
                },
            })
            if exit_code is not None:
                payload["exit_code"] = int(exit_code)
            if last_exception is not None:
                payload["last_exception"] = last_exception
            if last_handled_exception is not None:
                payload["last_handled_exception"] = last_handled_exception
            write_json_atomic(self.session_json_path, payload, overwrite=True)

    def _read_language_code(self) -> str:
        if self.settings_manager is None:
            return ""
        try:
            return str(
                self.settings_manager.get_setting("language", "", expected_type=str)
                or ""
            )
        except Exception:
            return ""

    def _prune_old_reports(self) -> None:
        from utils.crash_retention import (
            execute_crash_report_prune,
            preview_crash_report_prune,
        )

        try:
            plan = preview_crash_report_prune(
                get_crash_reports_dir(),
                max_reports=self.settings.keep_reports,
                minimum_retained=1,
                grace_period_hours=0,
                protected_report_ids=(self.report_dir.name,),
            )
            execute_crash_report_prune(
                plan,
                get_crash_reports_dir(),
            )
        except Exception:
            logger.exception("Failed to apply crash report retention")


class _CrashHooksController:
    def __init__(self) -> None:
        self._installed = False
        self._manager: Optional[CrashReportManager] = None
        self._observer: Optional[logging.Logger] = None
        self._previous_sys_hook = sys.excepthook
        self._previous_thread_hook = getattr(threading, "excepthook", None)
        self._previous_unraisablehook = getattr(sys, "unraisablehook", None)

    def register_logger(self, observer: logging.Logger) -> None:
        if self._observer is None:
            self._observer = observer
        elif self._observer is not observer:
            logger.debug(
                "Ignoring additional global exception logger %s; primary=%s",
                observer.name,
                self._observer.name,
            )
        self.install_hooks()

    def install_manager(self, manager: CrashReportManager) -> None:
        if self._manager is manager:
            self.install_hooks()
            return
        if self._manager is not None:
            try:
                self._manager.shutdown(exit_code=0)
            except Exception:
                pass
        self._manager = manager
        self.install_hooks()

    def install_hooks(self) -> None:
        if self._installed:
            return
        self._previous_sys_hook = sys.excepthook
        self._previous_thread_hook = getattr(threading, "excepthook", None)
        self._previous_unraisablehook = getattr(sys, "unraisablehook", None)
        sys.excepthook = self._handle_sys_exception
        if hasattr(threading, "excepthook"):
            threading.excepthook = self._handle_thread_exception
        if hasattr(sys, "unraisablehook"):
            sys.unraisablehook = self._handle_unraisable_exception
        self._installed = True

    def shutdown(self, exit_code: int = 0) -> None:
        if self._manager is not None:
            self._manager.shutdown(exit_code=exit_code)
            self._manager = None
        if self._installed:
            try:
                if sys.excepthook == self._handle_sys_exception:
                    sys.excepthook = self._previous_sys_hook
            except Exception:
                pass
            if hasattr(threading, "excepthook") and self._previous_thread_hook is not None:
                try:
                    if threading.excepthook == self._handle_thread_exception:
                        threading.excepthook = self._previous_thread_hook
                except Exception:
                    pass
            if hasattr(sys, "unraisablehook") and self._previous_unraisablehook is not None:
                try:
                    if sys.unraisablehook == self._handle_unraisable_exception:
                        sys.unraisablehook = self._previous_unraisablehook
                except Exception:
                    pass
            self._installed = False
        self._observer = None

    def _log_to_observer(
        self,
        kind: str,
        exc_type,
        exc_value,
        exc_traceback,
        *,
        thread_name: str = "",
    ) -> None:
        title = f"Unhandled exception ({kind})"
        if thread_name:
            title += f" [thread={thread_name}]"
        observer = self._observer
        if observer is None:
            return
        try:
            observer.critical(
                "%s\n%s",
                title,
                "".join(
                    traceback.format_exception(exc_type, exc_value, exc_traceback)
                ),
            )
        except Exception:
            pass

    def _handle_sys_exception(self, exc_type, exc_value, exc_traceback) -> None:
        thread_name = threading.current_thread().name
        if self._manager is not None:
            try:
                self._manager.record_unhandled_exception(
                    "sys.excepthook",
                    exc_type,
                    exc_value,
                    exc_traceback,
                    thread_name=thread_name,
                )
            except Exception:
                pass
        self._log_to_observer(
            "sys.excepthook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name=thread_name,
        )
        self._chain_sys_hook(exc_type, exc_value, exc_traceback)

    def _handle_thread_exception(self, args) -> None:
        exc_type = getattr(args, "exc_type", None)
        exc_value = getattr(args, "exc_value", None)
        exc_traceback = getattr(args, "exc_traceback", None)
        thread = getattr(args, "thread", None)
        thread_name = getattr(thread, "name", "") or ""
        if self._manager is not None:
            try:
                self._manager.record_unhandled_exception(
                    "threading.excepthook",
                    exc_type,
                    exc_value,
                    exc_traceback,
                    thread_name=thread_name,
                )
            except Exception:
                pass
        self._log_to_observer(
            "threading.excepthook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name=thread_name,
        )
        default_thread_hook = getattr(threading, "__excepthook__", None)
        if (
            callable(self._previous_thread_hook)
            and self._previous_thread_hook != self._handle_thread_exception
            and self._previous_thread_hook is not default_thread_hook
        ):
            try:
                self._previous_thread_hook(args)
                return
            except Exception:
                pass

    def _handle_unraisable_exception(self, unraisable) -> None:
        exc_type = getattr(unraisable, "exc_type", None)
        exc_value = getattr(unraisable, "exc_value", None)
        exc_traceback = getattr(unraisable, "exc_traceback", None)
        object_repr = repr(getattr(unraisable, "object", None))
        if self._manager is not None:
            try:
                self._manager.record_unhandled_exception(
                    "sys.unraisablehook",
                    exc_type,
                    exc_value,
                    exc_traceback,
                    thread_name=threading.current_thread().name,
                    object_repr=object_repr,
                )
            except Exception:
                pass
        self._log_to_observer(
            "sys.unraisablehook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name=threading.current_thread().name,
        )
        default_unraisable_hook = getattr(sys, "__unraisablehook__", None)
        if (
            callable(self._previous_unraisablehook)
            and self._previous_unraisablehook != self._handle_unraisable_exception
            and self._previous_unraisablehook is not default_unraisable_hook
        ):
            try:
                self._previous_unraisablehook(unraisable)
            except Exception:
                pass

    def _chain_sys_hook(self, exc_type, exc_value, exc_traceback) -> None:
        previous = self._previous_sys_hook
        if (
            callable(previous)
            and previous != self._handle_sys_exception
            and previous is not sys.__excepthook__
        ):
            try:
                previous(exc_type, exc_value, exc_traceback)
                return
            except Exception:
                pass


_CONTROLLER = _CrashHooksController()


def register_exception_logger(observer: logging.Logger | str) -> None:
    if isinstance(observer, str):
        observer = logging.getLogger(observer)
    _CONTROLLER.register_logger(observer)


def initialize_crash_reporting(
    *,
    settings_manager=None,
    log_file: str | None = None,
    app_version: str | None = None,
    debug_run: bool = False,
) -> Optional[CrashReportManager]:
    """Start the minimal level; the detailed level follows DetailedDiagnosticsState."""
    settings = CrashReportSettings.from_settings_manager(settings_manager)
    if not settings.enabled:
        return None
    manager = CrashReportManager(
        settings,
        log_file=log_file,
        app_version=app_version,
        settings_manager=settings_manager,
        debug_run=debug_run,
    )
    if manager.start():
        _CONTROLLER.install_manager(manager)
        return manager
    return None


def shutdown_crash_reporting(exit_code: int = 0) -> None:
    _CONTROLLER.shutdown(exit_code=exit_code)


def get_crash_report_manager() -> Optional[CrashReportManager]:
    return _CONTROLLER._manager


def get_latest_crash_report_dir() -> Optional[Path]:
    reports_dir = get_crash_reports_dir()
    if not reports_dir.exists():
        return None
    report_dirs = [path for path in reports_dir.iterdir() if path.is_dir()]
    if not report_dirs:
        return None
    report_dirs.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return report_dirs[0]


def get_saved_crash_reports(*, exclude_current: bool = True) -> list[SavedCrashReport]:
    reports_dir = get_crash_reports_dir()
    if not reports_dir.exists():
        return []

    manager = get_crash_report_manager()
    current_dir = manager.report_dir if manager is not None else None
    report_dirs = [path for path in reports_dir.iterdir() if path.is_dir()]
    report_dirs.sort(key=lambda item: item.stat().st_mtime, reverse=True)

    result: list[SavedCrashReport] = []
    for report_dir in report_dirs:
        report = _build_saved_crash_report(report_dir, current_dir=current_dir)
        if exclude_current and report.is_current_session:
            continue
        if report.state == "clean_shutdown":
            continue
        result.append(report)
    return result


def get_latest_saved_crash_report() -> Optional[SavedCrashReport]:
    reports = get_saved_crash_reports(exclude_current=True)
    return reports[0] if reports else None


def get_detailed_crash_diagnostics(settings_manager=None) -> DetailedDiagnosticsState:
    """The detailed level of this session, or what the next start would use."""
    manager = get_crash_report_manager()
    if manager is not None:
        return manager.detailed_diagnostics
    preference = False
    if settings_manager is not None:
        preference = bool(
            settings_manager.get_setting(DETAILED_DIAGNOSTICS_SETTING, False, expected_type=bool)
        )
    return resolve_detailed_diagnostics(preference)


def apply_detailed_crash_diagnostics_preference(settings_manager) -> DetailedDiagnosticsState:
    """Hand the stored preference to the running session after a settings write."""
    manager = get_crash_report_manager()
    if manager is None or settings_manager is None:
        return get_detailed_crash_diagnostics(settings_manager)
    return manager.set_detailed_preference(
        bool(settings_manager.get_setting(DETAILED_DIAGNOSTICS_SETTING, False, expected_type=bool))
    )


# What the next start does with an unprompted saved crash report.
STARTUP_CRASH_NONE = "none"
STARTUP_CRASH_OFFER_DETAILED = "offer_detailed"
STARTUP_CRASH_ASK_SEND = "ask_send"
STARTUP_CRASH_AUTO_SEND = "auto_send"

# Answers to the offer shown after a crash with the detailed level off.
DETAILED_CHOICE_AUTO_SEND = "enable_auto_send"
DETAILED_CHOICE_ASK = "enable_ask"
DETAILED_CHOICE_DECLINE = "decline"


def startup_crash_report_action(
    settings_manager,
    report: SavedCrashReport | None = None,
    *,
    detailed: DetailedDiagnosticsState | None = None,
) -> str:
    """Choose one startup reaction to a saved, not yet prompted crash report.

    ``auto_send`` uploads in the background without a question. Otherwise,
    when the detailed level is off, one dialog offers to enable it and to send
    this report; with the detailed level on, the plain send question remains.
    """
    saved_report = report or get_latest_saved_crash_report()
    if not is_actionable_saved_crash_report(saved_report):
        return STARTUP_CRASH_NONE
    if settings_manager is None:
        return STARTUP_CRASH_ASK_SEND

    def setting(key: str, default):
        return settings_manager.get_setting(
            f"logging.crash_reports.{key}", default, expected_type=type(default)
        )

    if not bool(setting("enabled", True)):
        return STARTUP_CRASH_NONE
    last_prompted = str(setting("last_prompted_session_id", "") or "").strip()
    if last_prompted == saved_report.session_id:
        return STARTUP_CRASH_NONE
    if bool(setting("auto_send", False)):
        return STARTUP_CRASH_AUTO_SEND
    if not bool(setting("offer_send_on_startup", True)):
        return STARTUP_CRASH_NONE
    if detailed is None:
        detailed = get_detailed_crash_diagnostics(settings_manager)
    if not detailed.active:
        return STARTUP_CRASH_OFFER_DETAILED
    return STARTUP_CRASH_ASK_SEND


def remember_detailed_diagnostics_choice(settings_manager, choice: str) -> DetailedDiagnosticsState:
    """Store the answer to the post-crash offer as one settings commit."""
    if choice not in {DETAILED_CHOICE_AUTO_SEND, DETAILED_CHOICE_ASK, DETAILED_CHOICE_DECLINE}:
        raise ValueError(f"Unknown detailed diagnostics choice: {choice}")
    if choice != DETAILED_CHOICE_DECLINE:
        with settings_manager.one_commit():
            settings_manager.set_setting(DETAILED_DIAGNOSTICS_SETTING, True)
            settings_manager.set_setting(
                AUTO_SEND_SETTING, choice == DETAILED_CHOICE_AUTO_SEND
            )
    return apply_detailed_crash_diagnostics_preference(settings_manager)


def is_actionable_saved_crash_report(report: SavedCrashReport | None) -> bool:
    if report is None:
        return False
    if not isinstance(report, SavedCrashReport):
        return bool(getattr(report, "session_id", "") or False)
    if report.has_exception_details or report.has_faulthandler_log:
        return True
    return report.state in {
        "python_exception",
        "handled_exception",
        "failed_exit",
        "native_crash",
        "native_exception",
        "fatal_qt_message",
    }


def remember_prompted_saved_crash_report(
    settings_manager,
    report: SavedCrashReport | str | None,
) -> None:
    if settings_manager is None or report is None:
        return
    if isinstance(report, SavedCrashReport):
        session_id = report.session_id
    elif hasattr(report, "session_id"):
        session_id = str(getattr(report, "session_id", "") or "").strip()
    else:
        session_id = str(report or "").strip()
    if not session_id:
        return
    settings_manager.set_setting(
        "logging.crash_reports.last_prompted_session_id",
        session_id,
    )


def report_handled_exception(
    kind: str,
    exc: BaseException,
    *,
    context: dict[str, Any] | None = None,
) -> None:
    manager = get_crash_report_manager()
    if manager is None:
        return
    try:
        manager.record_handled_exception(
            kind,
            exc,
            thread_name=threading.current_thread().name,
            context=context,
        )
    except Exception:
        logger.exception("Failed to record handled exception kind=%s", kind)


def get_diagnostics_manifest_for_report(
    report_dir: str | Path | None,
) -> list[DiagnosticsBundleEntry]:
    if report_dir is None:
        return []
    report_path = Path(report_dir).expanduser().resolve()
    if not report_path.exists():
        return []

    entries: list[DiagnosticsBundleEntry] = []
    entries.extend(_collect_tree_entries(report_path, report_path.name))
    entries.extend(_collect_log_entries(_iter_runtime_log_files()))
    return entries


def export_diagnostics_bundle(destination: str | Path | None = None) -> Optional[Path]:
    manager = get_crash_report_manager()
    if manager is not None:
        return manager.build_diagnostics_bundle(destination=destination)
    return build_latest_diagnostics_bundle(destination=destination)


def build_diagnostics_bundle_for_report(
    report_dir: str | Path | None,
    destination: str | Path | None = None,
) -> Optional[Path]:
    if report_dir is None:
        return None
    report_path = Path(report_dir).expanduser().resolve()
    if not report_path.exists():
        return None

    if destination is None:
        destination = get_diagnostics_exports_dir() / f"crash_report_{uuid4().hex}.zip"
    return _publish_diagnostics_bundle(
        get_diagnostics_manifest_for_report(report_path), Path(destination),
        diagnostics_kind="saved_crash_report",
    )


def build_latest_diagnostics_bundle(destination: str | Path | None = None) -> Optional[Path]:
    latest = get_latest_crash_report_dir()
    if latest is None:
        return None
    return build_diagnostics_bundle_for_report(latest, destination=destination)


def get_diagnostics_manifest() -> list[DiagnosticsBundleEntry]:
    manager = get_crash_report_manager()
    if manager is not None:
        return manager.get_diagnostics_manifest()

    latest = get_latest_crash_report_dir()
    if latest is None:
        return []
    return get_diagnostics_manifest_for_report(latest)
