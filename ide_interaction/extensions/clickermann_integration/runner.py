from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject

from settings_modules.settings_manager import SettingsManager

from .diagnostics import export_clickermann_diagnostics_bundle
from .diagnostics import (
    should_auto_export_clickermann_diagnostics,
    should_attach_clickermann_runtime_fix_files,
    should_use_clickermann_runtime_fix_context,
    get_clickermann_runtime_fix_policy,
    list_recent_clickermann_diagnostics,
    load_clickermann_diagnostics_bundle,
)
from .history import (
    append_clickermann_history_entry,
    format_recent_clickermann_history,
    recent_clickermann_history_entries,
)
from .preflight import run_clickermann_preflight
from .runtime_monitor import ClickermannRuntimeMonitor
from .session import ClickermannSession


class ClickermannPreflightError(RuntimeError):
    def __init__(self, report: dict[str, object]):
        self.report = dict(report or {})
        errors = [str(item) for item in list(self.report.get("errors") or []) if str(item).strip()]
        message = "Preflight failed"
        if errors:
            message = message + ": " + "; ".join(errors)
        super().__init__(message)


class ClickermannCodegenRunner:
    runner_id = "clickermann_extension"
    display_name = "Clickermann"
    can_stop = True
    can_restart = True

    def __init__(
        self,
        parent: Optional[QObject] = None,
        *,
        append_runtime_log: Optional[Callable[[str], None]] = None,
        set_status: Optional[Callable[[str, str], None]] = None,
        set_summary: Optional[Callable[[dict[str, object]], None]] = None,
        settings_manager: Optional[SettingsManager] = None,
    ) -> None:
        self._session = ClickermannSession(settings_manager=settings_manager)
        self._settings_manager = settings_manager
        self._active_run_key = ""
        self._monitor = ClickermannRuntimeMonitor(
            parent,
            append_log=append_runtime_log,
            set_status=set_status,
            set_summary=set_summary,
            on_finished=self._handle_finished,
        )

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() == ".cms"

    def launch(self, path: Path, *, skip_preflight: bool = False) -> None:
        report = {}
        if not skip_preflight:
            report = run_clickermann_preflight(
                path,
                settings_manager=self._settings_manager,
            )
            errors = list(report.get("errors") or [])
            if errors:
                append_clickermann_history_entry(
                    {
                        "event": "preflight_failed",
                        "script_path": str(path),
                        "state": "preflight_failed",
                        "last_error": "; ".join(str(item) for item in errors),
                    }
                )
                raise ClickermannPreflightError(report)
        elif path.exists():
            report = run_clickermann_preflight(
                path,
                settings_manager=self._settings_manager,
            )
            warnings = list(report.get("errors") or []) + list(report.get("warnings") or [])
            if warnings:
                append_clickermann_history_entry(
                    {
                        "event": "preflight_bypassed",
                        "script_path": str(path),
                        "state": "preflight_bypassed",
                        "last_warning": "; ".join(str(item) for item in warnings),
                    }
                )
        self._session.start(path)
        self._active_run_key = f"{self._session.started_at_ts()}:{self._session.pid() or 0}"
        append_clickermann_history_entry(
            {
                "event": "start",
                "script_path": str(self.active_path() or ""),
                "log_path": str(self.log_path() or ""),
                "pid": self._session.pid(),
            }
        )
        self._monitor.start(self._session)

    def stop(self) -> None:
        try:
            stopped = self._session.stop()
            if stopped:
                self._record_terminal_event(
                    summary=self._monitor.snapshot(),
                    exit_code=self._session.last_exit_code(),
                    event="stop",
                )
        finally:
            self._monitor.stop()

    def restart(self) -> None:
        self._record_terminal_event(
            summary=self._monitor.snapshot(),
            exit_code=self._session.last_exit_code(),
            event="restart",
        )
        self._session.restart()
        self._active_run_key = f"{self._session.started_at_ts()}:{self._session.pid() or 0}"
        append_clickermann_history_entry(
            {
                "event": "start",
                "script_path": str(self.active_path() or ""),
                "log_path": str(self.log_path() or ""),
                "pid": self._session.pid(),
            }
        )
        self._monitor.start(self._session)

    def is_running(self) -> bool:
        return self._session.is_running()

    def active_path(self) -> Optional[Path]:
        return self._session.current_script_path() or self._session.current_workspace_path()

    def log_path(self) -> Optional[Path]:
        return self._session.log_path()

    def last_log_tail(self, max_chars: int = 4000) -> str:
        return self._session.last_log_tail(max_chars=max_chars)

    def recent_history_text(self, limit: int = 20) -> str:
        return format_recent_clickermann_history(limit=limit)

    def recent_history_entries(self, limit: int = 100) -> list[dict[str, object]]:
        return recent_clickermann_history_entries(limit=limit)

    def export_diagnostics_bundle(self) -> Path:
        return export_clickermann_diagnostics_bundle(
            script_path=self.active_path(),
            log_path=self.log_path(),
            summary=self._monitor.snapshot(),
            log_tail=self.last_log_tail(max_chars=8000),
            settings_manager=self._settings_manager,
        )

    def should_auto_export_diagnostics(self, summary: Optional[dict[str, object]] = None) -> bool:
        return should_auto_export_clickermann_diagnostics(
            summary or self._monitor.snapshot(),
            settings_manager=self._settings_manager,
        )

    def runtime_fix_policy(self) -> str:
        return get_clickermann_runtime_fix_policy(self._settings_manager)

    def should_use_runtime_fix_context(self) -> bool:
        return should_use_clickermann_runtime_fix_context(self._settings_manager)

    def should_attach_runtime_fix_files(self) -> bool:
        return should_attach_clickermann_runtime_fix_files(self._settings_manager)

    def recent_diagnostics_entries(self, limit: int = 30) -> list[dict[str, object]]:
        return list_recent_clickermann_diagnostics(limit=limit)

    def load_diagnostics_bundle(self, bundle_dir: Path) -> dict[str, object]:
        return load_clickermann_diagnostics_bundle(bundle_dir)

    def _handle_finished(self, summary: dict[str, object], exit_code: Optional[int]) -> None:
        self._record_terminal_event(summary=summary, exit_code=exit_code, event="finish")

    def _record_terminal_event(
        self,
        *,
        summary: dict[str, object],
        exit_code: Optional[int],
        event: str,
    ) -> None:
        if not self._active_run_key:
            return
        append_clickermann_history_entry(
            {
                "event": event,
                "script_path": str(self.active_path() or ""),
                "log_path": str(self.log_path() or ""),
                "pid": self._session.pid(),
                "exit_code": exit_code,
                "state": str(summary.get("state") or ""),
                "current_step": str(summary.get("current_step") or ""),
                "last_warning": str(summary.get("last_warning") or ""),
                "last_error": str(summary.get("last_error") or ""),
                "error_count": int(summary.get("error_count") or 0),
                "duration_s": round(self._session.duration_seconds(), 1),
            }
        )
        self._active_run_key = ""
