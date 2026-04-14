from __future__ import annotations

import faulthandler
import json
import logging
import os
import platform
import shutil
import sys
import threading
import traceback
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from utils.app_paths import get_runtime_file


logger = logging.getLogger(__name__)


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


@dataclass(frozen=True)
class CrashReportSettings:
    enabled: bool = True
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
    for path in paths:
        if not path.exists() or not path.is_file():
            continue
        entries.append(
            DiagnosticsBundleEntry(
                source_path=os.fspath(path),
                archive_path=f"logs/{path.name}",
                size_bytes=int(path.stat().st_size),
            )
        )
    return entries


def _write_manifest_to_archive(
    archive: zipfile.ZipFile, entries: list[DiagnosticsBundleEntry]
) -> None:
    for entry in entries:
        archive.write(entry.source_path, arcname=entry.archive_path)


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

    exception_type = str(
        last_exception.get("exception_type")
        or exception_payload.get("exception_type")
        or ""
    )
    exception_message = str(
        last_exception.get("message") or exception_payload.get("message") or ""
    )
    faulthandler_path = report_path / "faulthandler.log"
    has_faulthandler_log = False
    try:
        has_faulthandler_log = (
            faulthandler_path.exists() and faulthandler_path.stat().st_size > 0
        )
    except Exception:
        has_faulthandler_log = faulthandler_path.exists()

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
    ) -> None:
        self.settings = settings
        self.log_file = str(log_file or "")
        self.app_version = str(app_version or "")
        self.settings_manager = settings_manager
        self.started_at = _utc_now()
        self.session_id = (
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_pid{os.getpid()}"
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
        self._persist_report = False
        self._started = False

    def start(self) -> bool:
        if not self.settings.enabled:
            return False

        self.report_dir.mkdir(parents=True, exist_ok=True)
        self._write_session_payload("running")
        self._install_session_log_handler()
        self._install_faulthandler()
        self._prune_old_reports()
        self._started = True
        logger.info("Crash reporting initialized: %s", self.report_dir)
        return True

    def shutdown(self, exit_code: int = 0) -> None:
        if not self._started:
            return
        try:
            self._write_session_payload("clean_shutdown", exit_code=exit_code)
        except Exception:
            pass
        try:
            if self._faulthandler_enabled:
                faulthandler.disable()
        except Exception:
            pass
        self._faulthandler_enabled = False
        try:
            if self._faulthandler_file is not None:
                self._faulthandler_file.close()
        except Exception:
            pass
        self._faulthandler_file = None
        self._remove_session_log_handler()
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
        self.exception_json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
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
        with self.handled_exceptions_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._write_session_payload(
            "running",
            last_handled_exception=payload,
        )

    def build_diagnostics_bundle(self, destination: str | Path | None = None) -> Path:
        exports_dir = get_diagnostics_exports_dir()
        exports_dir.mkdir(parents=True, exist_ok=True)

        if destination is None:
            destination = exports_dir / (
                f"diagnostics_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
            )
        destination_path = Path(destination).expanduser().resolve()
        destination_path.parent.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(
            destination_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            _write_manifest_to_archive(archive, self.get_diagnostics_manifest())

        return destination_path

    def get_diagnostics_manifest(self) -> list[DiagnosticsBundleEntry]:
        entries: list[DiagnosticsBundleEntry] = []
        if self.report_dir.exists():
            entries.extend(_collect_tree_entries(self.report_dir, "current_session"))
        entries.extend(_collect_log_entries(self._iter_log_files()))
        return entries

    def _iter_log_files(self) -> list[Path]:
        return _iter_runtime_log_files(self.log_file)

    def _zip_tree(self, archive: zipfile.ZipFile, base_dir: Path, prefix: str) -> None:
        if not base_dir.exists():
            return
        for path in sorted(base_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(base_dir)
                archive.write(path, arcname=f"{prefix}/{rel.as_posix()}")

    def _install_session_log_handler(self) -> None:
        if not self.settings.session_log_enabled:
            return
        handler = logging.FileHandler(self.session_log_path, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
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
        if not self.settings.native_enabled:
            return
        try:
            self._faulthandler_file = open(self.faulthandler_path, "w", encoding="utf-8")
            faulthandler.enable(
                file=self._faulthandler_file,
                all_threads=self.settings.all_threads,
            )
            self._faulthandler_enabled = True
        except Exception:
            self._faulthandler_enabled = False
            logger.exception("Failed to enable faulthandler")

    def _write_session_payload(
        self,
        state: str,
        *,
        exit_code: int | None = None,
        last_exception: dict[str, Any] | None = None,
        last_handled_exception: dict[str, Any] | None = None,
    ) -> None:
        payload = {
            "session_id": self.session_id,
            "state": state,
            "updated_at": _isoformat(),
            "started_at": _isoformat(self.started_at),
            "pid": os.getpid(),
            "app_version": self.app_version,
            "log_file": self.log_file,
            "report_dir": os.fspath(self.report_dir),
            "python": sys.version,
            "platform": platform.platform(),
            "executable": sys.executable,
            "cwd": os.getcwd(),
            "language": self._read_language_code(),
            "settings": {
                "enabled": self.settings.enabled,
                "native_enabled": self.settings.native_enabled,
                "all_threads": self.settings.all_threads,
                "session_log_enabled": self.settings.session_log_enabled,
                "keep_reports": self.settings.keep_reports,
            },
        }
        if exit_code is not None:
            payload["exit_code"] = int(exit_code)
        if last_exception is not None:
            payload["last_exception"] = last_exception
        if last_handled_exception is not None:
            payload["last_handled_exception"] = last_handled_exception
        self.session_json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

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
        reports_dir = get_crash_reports_dir()
        reports_dir.mkdir(parents=True, exist_ok=True)
        report_dirs = [
            path
            for path in reports_dir.iterdir()
            if path.is_dir() and path.name != self.report_dir.name
        ]
        report_dirs.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        for stale_dir in report_dirs[self.settings.keep_reports :]:
            shutil.rmtree(stale_dir, ignore_errors=True)


class _CrashHooksController:
    def __init__(self) -> None:
        self._installed = False
        self._manager: Optional[CrashReportManager] = None
        self._observers: list[logging.Logger] = []
        self._previous_sys_hook = sys.excepthook
        self._previous_thread_hook = getattr(threading, "excepthook", None)
        self._previous_unraisablehook = getattr(sys, "unraisablehook", None)

    def register_logger(self, observer: logging.Logger) -> None:
        if observer not in self._observers:
            self._observers.append(observer)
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
                sys.excepthook = self._previous_sys_hook
            except Exception:
                pass
            if hasattr(threading, "excepthook") and self._previous_thread_hook is not None:
                try:
                    threading.excepthook = self._previous_thread_hook
                except Exception:
                    pass
            if hasattr(sys, "unraisablehook") and self._previous_unraisablehook is not None:
                try:
                    sys.unraisablehook = self._previous_unraisablehook
                except Exception:
                    pass
            self._installed = False

    def _log_to_observers(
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
        for observer in list(self._observers):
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
        self._log_to_observers(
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
        self._log_to_observers(
            "threading.excepthook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name=thread_name,
        )
        if callable(self._previous_thread_hook) and self._previous_thread_hook is not self._handle_thread_exception:
            try:
                self._previous_thread_hook(args)
                return
            except Exception:
                pass
        sys.__excepthook__(exc_type, exc_value, exc_traceback)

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
        self._log_to_observers(
            "sys.unraisablehook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name=threading.current_thread().name,
        )
        if callable(self._previous_unraisablehook) and self._previous_unraisablehook is not self._handle_unraisable_exception:
            try:
                self._previous_unraisablehook(unraisable)
            except Exception:
                pass

    def _chain_sys_hook(self, exc_type, exc_value, exc_traceback) -> None:
        previous = self._previous_sys_hook
        if callable(previous) and previous is not self._handle_sys_exception:
            try:
                previous(exc_type, exc_value, exc_traceback)
                return
            except Exception:
                pass
        sys.__excepthook__(exc_type, exc_value, exc_traceback)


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
) -> Optional[CrashReportManager]:
    settings = CrashReportSettings.from_settings_manager(settings_manager)
    if not settings.enabled:
        return None
    manager = CrashReportManager(
        settings,
        log_file=log_file,
        app_version=app_version,
        settings_manager=settings_manager,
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


def should_offer_saved_crash_report(
    settings_manager,
    report: SavedCrashReport | None = None,
) -> bool:
    if settings_manager is None:
        return report is not None or get_latest_saved_crash_report() is not None

    crash_reporting_enabled = bool(
        settings_manager.get_setting(
            "logging.crash_reports.enabled",
            True,
            expected_type=bool,
        )
    )
    if not crash_reporting_enabled:
        return False

    prompt_enabled = bool(
        settings_manager.get_setting(
            "logging.crash_reports.offer_send_on_startup",
            True,
            expected_type=bool,
        )
    )
    if not prompt_enabled:
        return False

    saved_report = report or get_latest_saved_crash_report()
    if saved_report is None:
        return False
    if not is_actionable_saved_crash_report(saved_report):
        return False

    last_prompted = str(
        settings_manager.get_setting(
            "logging.crash_reports.last_prompted_session_id",
            "",
            expected_type=str,
        )
        or ""
    ).strip()
    return last_prompted != saved_report.session_id


def is_actionable_saved_crash_report(report: SavedCrashReport | None) -> bool:
    if report is None:
        return False
    if not isinstance(report, SavedCrashReport):
        return bool(getattr(report, "session_id", "") or False)
    if report.has_exception_details or report.has_faulthandler_log:
        return True
    return report.state in {
        "python_exception",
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

    exports_dir = get_diagnostics_exports_dir()
    exports_dir.mkdir(parents=True, exist_ok=True)
    if destination is None:
        destination = exports_dir / (
            f"crash_report_{report_path.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        )

    destination_path = Path(destination).expanduser().resolve()
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        _write_manifest_to_archive(
            archive, get_diagnostics_manifest_for_report(report_path)
        )
    return destination_path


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
