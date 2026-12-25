"""Controlled Final Code execution for the Screph Code workspace."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from runtime.process_host import (
    ControlledProcessHost,
    ProcessStream,
    ProcessTerminalState,
)

from .final_code_execution import (
    FinalCodeExecutionEvent,
    FinalCodeExecutionEventKind,
    FinalCodeExecutionService,
    FinalCodeExecutionSnapshot,
)
from .final_code_reporting import FinalCodeReportPublisher
from .runtime_launch import (
    build_python_final_code_launch_spec,
    snapshot_python_final_code_environment,
    snapshot_runtime_dependency_settings,
)

logger = logging.getLogger(__name__)


class _RuntimeEventBridge(QObject):
    """Marshal process-thread events onto the owning Qt thread."""

    log_requested = Signal(str)
    status_requested = Signal(str, str)
    summary_requested = Signal(object)

    def __init__(
        self,
        *,
        append_log: Callable[[str], None] | None,
        set_status: Callable[[str, str], None] | None,
        set_summary: Callable[[dict[str, object]], None] | None,
        parent: QObject | None,
    ) -> None:
        super().__init__(parent)
        self._append_log = append_log
        self._set_status = set_status
        self._set_summary = set_summary
        self.log_requested.connect(self._deliver_log)
        self.status_requested.connect(self._deliver_status)
        self.summary_requested.connect(self._deliver_summary)

    @Slot(str)
    def _deliver_log(self, text: str) -> None:
        if self._append_log is not None:
            self._append_log(text)

    @Slot(str, str)
    def _deliver_status(self, text: str, color: str) -> None:
        if self._set_status is not None:
            self._set_status(text, color)

    @Slot(object)
    def _deliver_summary(self, summary: object) -> None:
        if self._set_summary is not None and isinstance(summary, dict):
            self._set_summary(summary)


@dataclass(frozen=True)
class _FrozenLaunchInputs:
    path: Path
    settings_manager: object | None
    environment_source: Mapping[str, str]


class FinalCodeFileRunner:
    """Own one exact Final Code process and its replacement lifecycle."""

    runner_id = "controlled_final_code"
    display_name = "Final Code"
    can_stop = True
    can_restart = True

    def __init__(
        self,
        *,
        settings_manager=None,
        append_runtime_log: Callable[[str], None] | None = None,
        set_status: Callable[[str, str], None] | None = None,
        set_summary: Callable[[dict[str, object]], None] | None = None,
        parent: QObject | None = None,
        process_host: ControlledProcessHost | None = None,
        report_publisher: FinalCodeReportPublisher | None = None,
        launch_spec_builder=build_python_final_code_launch_spec,
    ) -> None:
        self.settings_manager = settings_manager
        self._process_host = process_host
        if report_publisher is not None and not isinstance(
            report_publisher,
            FinalCodeReportPublisher,
        ):
            raise TypeError("report_publisher must be a FinalCodeReportPublisher")
        self._report_publisher = report_publisher
        self._build_launch_spec = launch_spec_builder
        self._bridge = _RuntimeEventBridge(
            append_log=append_runtime_log,
            set_status=set_status,
            set_summary=set_summary,
            parent=parent,
        )
        self._lock = threading.RLock()
        self._generation = 0
        self._state = "idle"
        self._path: Path | None = None
        self._execution: FinalCodeExecutionService | None = None
        self._execution_subscription = None
        self._preparation_thread: threading.Thread | None = None
        self._stop_after_start = False
        self._pending_launch: _FrozenLaunchInputs | None = None
        self._last_error = ""
        self._log_tail = ""
        self._history: list[dict[str, object]] = []

    def supports(self, path: Path) -> bool:
        return Path(path).suffix.casefold() == ".py"

    def launch(self, path: Path) -> None:
        inputs = self._freeze_inputs(path)
        with self._lock:
            if self._state in {"starting", "running", "stopping"}:
                raise RuntimeError("Final Code execution is already active")
        self._begin_launch(inputs)

    def replace(self, path: Path) -> None:
        """Run ``path`` after the current process tree has a terminal receipt."""

        inputs = self._freeze_inputs(path)
        with self._lock:
            active = self._state in {"starting", "running", "stopping"}
            if active:
                self._pending_launch = inputs
        if active:
            self.stop(
                reason="replaced by a new Final Code launch",
                cancel_pending=False,
            )
            return
        self._begin_launch(inputs)

    def stop(
        self,
        *,
        reason: str = "stopped by user",
        cancel_pending: bool = True,
    ) -> bool:
        with self._lock:
            if self._state not in {"starting", "running", "stopping"}:
                return False
            if cancel_pending:
                self._pending_launch = None
            self._state = "stopping"
            self._stop_after_start = True
            execution = self._execution
        self._emit_status(QCoreApplication.translate(
            "CodeIntegrationMessages",
            "⏹ Остановка Final Code…",
        ), "orange")
        if execution is not None:
            execution.stop(reason)
        return True

    def restart(self) -> bool:
        with self._lock:
            path = self._path
        if path is None:
            return False
        inputs = self._freeze_inputs(path)
        with self._lock:
            active = self._state in {"starting", "running", "stopping"}
            if active:
                self._pending_launch = inputs
        if active:
            self.stop(
                reason="Final Code restart requested",
                cancel_pending=False,
            )
        else:
            self._begin_launch(inputs)
        return True

    def close(self, *, timeout_seconds: float = 15.0) -> bool:
        """Stop and join the owned process lifecycle before its Qt owner closes."""

        deadline = time.monotonic() + max(0.1, float(timeout_seconds))
        requested = self.stop(reason="Screph Code workspace is closing")
        while True:
            with self._lock:
                active = self._state in {"starting", "running", "stopping"}
                execution = self._execution
                preparation = self._preparation_thread
            if not active:
                return requested
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    "Final Code execution did not stop before workspace shutdown"
                )
            if execution is not None:
                execution.close(timeout_seconds=remaining)
                continue
            if preparation is not None and preparation.is_alive():
                preparation.join(timeout=min(remaining, 0.1))
                continue
            time.sleep(min(remaining, 0.01))

    def is_running(self) -> bool:
        with self._lock:
            return self._state in {"starting", "running", "stopping"}

    def active_path(self) -> Path | None:
        with self._lock:
            return self._path

    def last_log_tail(self, *, max_chars: int = 4000) -> str:
        with self._lock:
            return self._log_tail[-max(1, int(max_chars)) :]

    def recent_history_entries(self, *, limit: int = 100) -> list[dict[str, object]]:
        with self._lock:
            return [dict(item) for item in self._history[-max(1, int(limit)) :]]

    def recent_history_text(self, *, limit: int = 20) -> str:
        entries = self.recent_history_entries(limit=limit)
        lines = []
        for entry in entries:
            state = str(entry.get("state") or "unknown")
            path = Path(str(entry.get("path") or "")).name
            exit_code = entry.get("exit_code")
            suffix = "" if exit_code is None else f" (exit {exit_code})"
            lines.append(f"{state}: {path}{suffix}")
        return "\n".join(lines)

    def recent_diagnostics_entries(
        self,
        *,
        limit: int = 30,
    ) -> list[dict[str, object]]:
        entries = self.recent_history_entries(limit=max(limit * 4, limit))
        failures = [
            item
            for item in entries
            if item.get("state")
            in {
                ProcessTerminalState.FAILED.value,
                ProcessTerminalState.PROTOCOL_ERROR.value,
                ProcessTerminalState.TIMED_OUT.value,
                "preflight_failed",
            }
        ]
        return failures[-max(1, int(limit)) :]

    def _freeze_inputs(self, path: Path) -> _FrozenLaunchInputs:
        try:
            target = Path(path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise FileNotFoundError(str(path)) from exc
        if not target.is_file():
            raise FileNotFoundError(str(target))
        if not self.supports(target):
            raise ValueError(f"Final Code runner requires a .py file: {target}")
        return _FrozenLaunchInputs(
            path=target,
            settings_manager=snapshot_runtime_dependency_settings(
                self.settings_manager
            ),
            environment_source=snapshot_python_final_code_environment(),
        )

    def _begin_launch(self, inputs: _FrozenLaunchInputs) -> None:
        with self._lock:
            if self._state in {"starting", "running", "stopping"}:
                raise RuntimeError("Final Code execution is already active")
            self._generation += 1
            generation = self._generation
            self._state = "starting"
            self._path = inputs.path
            self._execution = None
            self._execution_subscription = None
            self._stop_after_start = False
            self._last_error = ""
            self._log_tail = ""
            thread = threading.Thread(
                target=self._prepare_and_start,
                args=(generation, inputs),
                name=f"codegen-final-code-{generation}",
                daemon=True,
            )
            self._preparation_thread = thread
        self._emit_status(QCoreApplication.translate(
            "CodeIntegrationMessages",
            "⏳ Подготовка Final Code: {name}",
        ).format(name=inputs.path.name), "#f0ad4e")
        thread.start()

    def _prepare_and_start(
        self,
        generation: int,
        inputs: _FrozenLaunchInputs,
    ) -> None:
        try:
            spec = self._build_launch_spec(
                inputs.path,
                settings_manager=inputs.settings_manager,
                environment_source=inputs.environment_source,
            )
            with self._lock:
                if generation != self._generation:
                    return
                cancelled_before_start = self._stop_after_start
            if cancelled_before_start:
                self._finish_cancelled_preparation(generation)
                return
            execution = FinalCodeExecutionService(
                spec,
                process_host=self._process_host,
            )
            subscription = execution.subscribe(
                lambda event: self._on_execution_event(
                    generation,
                    execution,
                    event,
                )
            )
            with self._lock:
                if generation != self._generation:
                    stale = True
                    cancelled_before_start = False
                else:
                    stale = False
                    cancelled_before_start = self._stop_after_start
                    if not cancelled_before_start:
                        self._execution = execution
                        self._execution_subscription = subscription
                        self._preparation_thread = None
            if stale or cancelled_before_start:
                subscription.close()
                execution.close()
                if cancelled_before_start:
                    self._finish_cancelled_preparation(generation)
                return
            self._append_log(
                "[Final Code] "
                f"subject={spec.subject.digest} runtime={spec.executable}\n"
            )
            execution.start()
        except Exception as exc:
            self._on_start_failed(generation, inputs.path, exc)

    def _finish_cancelled_preparation(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            path = self._path
            self._state = "cancelled"
            self._preparation_thread = None
            pending = self._pending_launch
            self._pending_launch = None
            self._history.append(
                {
                    "runner_id": self.runner_id,
                    "state": ProcessTerminalState.CANCELLED.value,
                    "path": str(path or ""),
                    "stop_reason": "cancelled before process creation",
                }
            )
        if pending is None:
            self._append_log(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "[Final Code] запуск отменён до создания процесса.\n",
            ))
            self._emit_terminal_summary(
                state=ProcessTerminalState.CANCELLED.value,
                error="",
                duration_ms=0,
                metrics={},
            )
            self._emit_status(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "⏹ Запуск Final Code отменён",
            ), "orange")
        else:
            self._begin_launch(pending)

    def _on_start_failed(
        self,
        generation: int,
        path: Path,
        exc: BaseException,
    ) -> None:
        message = f"{type(exc).__name__}: {exc}"
        with self._lock:
            if generation != self._generation:
                return
            execution = self._execution
            subscription = self._execution_subscription
            self._execution = None
            self._execution_subscription = None
            self._state = "preflight_failed"
            self._preparation_thread = None
            self._last_error = message
            entry = {
                "runner_id": self.runner_id,
                "state": "preflight_failed",
                "path": str(path),
                "error": message,
            }
            self._history.append(entry)
            pending = self._pending_launch
            self._pending_launch = None
        if subscription is not None:
            subscription.close()
        if execution is not None:
            execution.close()
        self._append_log(f"[Final Code preflight failed] {message}\n")
        self._emit_terminal_summary(
            state="preflight_failed",
            error=message,
            duration_ms=0,
            metrics={},
        )
        self._emit_status(QCoreApplication.translate(
            "CodeIntegrationMessages",
            "❌ Final Code не запущен: {exc}",
        ).format(exc=exc), "red")
        if pending is not None:
            self._begin_launch(pending)

    def _on_execution_event(
        self,
        generation: int,
        execution: FinalCodeExecutionService,
        event: FinalCodeExecutionEvent,
    ) -> None:
        with self._lock:
            if (
                generation != self._generation
                or self._execution is not execution
            ):
                return
        if event.kind is FinalCodeExecutionEventKind.OUTPUT:
            stream = event.stream
            prefix = "[stderr] " if stream is ProcessStream.STDERR else ""
            self._append_log(prefix + event.text)
            return
        if event.kind is not FinalCodeExecutionEventKind.STATE:
            return
        snapshot = event.snapshot
        with self._lock:
            if (
                generation != self._generation
                or self._execution is not execution
            ):
                return
            self._state = snapshot.state
        if snapshot.state == "running":
            path = self.active_path()
            self._emit_status(
                QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "▶ Final Code выполняется: {value}",
                ).format(value=path.name if path else ''),
                "#4caf50",
            )
            return
        if snapshot.state in {"starting", "stopping"}:
            return
        self._finish_execution(generation, execution, snapshot)

    def _finish_execution(
        self,
        generation: int,
        execution: FinalCodeExecutionService,
        snapshot: FinalCodeExecutionSnapshot,
    ) -> None:
        receipt = snapshot.receipt
        report_metrics: dict[str, object] = {}
        report_history: dict[str, object] = {}
        report_error = ""
        if self._report_publisher is not None:
            try:
                report, report_ref = self._report_publisher.publish(
                    session_id=(
                        f"codegen:{execution.launch_spec.launch_id}:"
                        f"{snapshot.run_generation}"
                    ),
                    launch_spec=execution.launch_spec,
                    snapshot=snapshot,
                )
            except Exception as exc:
                report_error = f"{type(exc).__name__}: {exc}"
                report_history["report_error"] = report_error
                report_metrics["report_error"] = report_error
                self._append_log(
                    f"[Final Code] report publication failed: {report_error}\n"
                )
            else:
                report_history.update(
                    {
                        "report_status": report.status.value,
                        "report_id": report.report_id,
                        "report_artifact_id": report_ref.artifact_id,
                        "report_digest": report_ref.digest,
                    }
                )
                report_metrics.update(report_history)
                self._append_log(
                    "[Final Code] "
                    f"report={report.report_id} status={report.status.value} "
                    f"artifact={report_ref.artifact_id}\n"
                )
        if receipt is not None:
            document = receipt.to_document()
        else:
            document = {
                "state": snapshot.state,
                "error": snapshot.error,
            }
        with self._lock:
            if (
                generation != self._generation
                or self._execution is not execution
            ):
                return
            path = self._path
            self._preparation_thread = None
            document.update(
                {
                    "runner_id": self.runner_id,
                    "path": str(path or ""),
                    **report_history,
                }
            )
            self._history.append(document)
            pending = self._pending_launch
            self._pending_launch = None
            subscription = self._execution_subscription
            self._execution = None
            self._execution_subscription = None
        if subscription is not None:
            subscription.close()
        execution.close()
        error = snapshot.error or report_error
        if error:
            with self._lock:
                self._last_error = error
        self._emit_terminal_summary(
            state=snapshot.state,
            error=error,
            duration_ms=receipt.duration_ms if receipt is not None else 0,
            metrics=(
                {
                    "exit_code": receipt.exit_code,
                    "subject_digest": receipt.subject_digest,
                    "containment": receipt.containment,
                    "process_tree_cleanup": receipt.process_tree_cleanup,
                    "forced_termination": receipt.forced_termination,
                    **report_metrics,
                }
                if receipt is not None
                else report_metrics
            ),
        )
        status_text, color = _terminal_status(snapshot)
        self._emit_status(status_text, color)
        if pending is not None:
            self._begin_launch(pending)

    def _emit_terminal_summary(
        self,
        *,
        state: str,
        error: str,
        duration_ms: int,
        metrics: dict[str, object],
    ) -> None:
        tail = self.last_log_tail(max_chars=4000)
        lines = [line for line in tail.splitlines() if line.strip()]
        self._bridge.summary_requested.emit(
            {
                "state": state,
                "current_step": "",
                "last_warning": "",
                "last_error": error,
                "error_count": 1 if error else 0,
                "metrics": dict(metrics),
                "last_line": lines[-1] if lines else "",
                "duration_s": round(max(0, duration_ms) / 1000.0, 3),
            }
        )

    def _append_log(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._log_tail = (self._log_tail + text)[-65_536:]
        self._bridge.log_requested.emit(text)

    def _emit_status(self, text: str, color: str) -> None:
        self._bridge.status_requested.emit(text, color)


def _terminal_status(
    snapshot: FinalCodeExecutionSnapshot,
) -> tuple[str, str]:
    if snapshot.state == ProcessTerminalState.COMPLETED.value:
        return QCoreApplication.translate("CodeIntegrationMessages", "✅ Final Code завершён"), "#4caf50"
    if snapshot.state == ProcessTerminalState.CANCELLED.value:
        return QCoreApplication.translate("CodeIntegrationMessages", "⏹ Final Code остановлен"), "orange"
    if snapshot.state == ProcessTerminalState.TIMED_OUT.value:
        return QCoreApplication.translate(
            "CodeIntegrationMessages",
            "⏱ Final Code остановлен по тайм-ауту",
        ), "red"
    return QCoreApplication.translate(
        "CodeIntegrationMessages",
        "❌ Final Code завершён: {state}",
    ).format(state=snapshot.state), "red"


class CodegenFileRunnerManager:
    def __init__(
        self,
        *,
        parent=None,
        append_runtime_log: Optional[Callable[[str], None]] = None,
        set_status: Optional[Callable[[str, str], None]] = None,
        set_summary: Optional[Callable[[dict[str, object]], None]] = None,
        report_publisher: FinalCodeReportPublisher | None = None,
    ) -> None:
        qt_parent = parent if isinstance(parent, QObject) else None
        self._runners = [
            FinalCodeFileRunner(
                settings_manager=getattr(parent, "settings_manager", None),
                append_runtime_log=append_runtime_log,
                set_status=set_status,
                set_summary=set_summary,
                report_publisher=report_publisher,
                parent=qt_parent,
            )
        ]
        self._active_runner: FinalCodeFileRunner | None = None
        self._active_path: Path | None = None

    def active_status(self) -> dict[str, object]:
        runner = self._active_runner
        path = runner.active_path() if runner is not None else self._active_path
        running = bool(runner is not None and runner.is_running())
        return {
            "runner_id": runner.runner_id if runner is not None else "",
            "display_name": runner.display_name if runner is not None else "",
            "path": path,
            "log_path": None,
            "is_running": running,
            "can_stop": running,
            "can_restart": bool(runner is not None and path is not None),
        }

    def collect_active_debug_context(self, *, max_log_chars: int = 4000) -> dict[str, object]:
        payload = self.active_status()
        runner = self._active_runner
        payload["log_tail"] = (
            runner.last_log_tail(max_chars=max_log_chars) if runner is not None else ""
        )
        return payload

    def collect_recent_history_text(self, *, limit: int = 20) -> str:
        return self._runners[0].recent_history_text(limit=limit)

    def collect_recent_history_entries(self, *, limit: int = 100) -> list[dict[str, object]]:
        return self._runners[0].recent_history_entries(limit=limit)

    def collect_recent_diagnostics_entries(self, *, limit: int = 30) -> list[dict[str, object]]:
        return self._runners[0].recent_diagnostics_entries(limit=limit)

    def export_active_diagnostics_bundle(self):
        return None

    def should_auto_export_diagnostics(self, summary: Optional[dict[str, object]] = None) -> bool:
        return False

    def runtime_fix_policy(self) -> str:
        return ""

    def should_use_runtime_fix_context(self) -> bool:
        return False

    def should_attach_runtime_fix_files(self) -> bool:
        return False

    def load_diagnostics_bundle(self, bundle_dir):
        return {}

    def stop_active(self) -> bool:
        runner = self._active_runner
        return bool(runner is not None and runner.stop())

    def shutdown_active(self, *, timeout_seconds: float = 15.0) -> bool:
        runner = self._active_runner
        return bool(
            runner is not None
            and runner.close(timeout_seconds=timeout_seconds)
        )

    def restart_active(self) -> bool:
        runner = self._active_runner
        return bool(runner is not None and runner.restart())

    def launch(self, path: Path) -> bool:
        target = Path(path)
        for runner in self._runners:
            if not runner.supports(target):
                continue
            if self._active_runner is runner:
                runner.replace(target)
            else:
                if self._active_runner is not None and self._active_runner.is_running():
                    raise RuntimeError("Another Final Code runner is still active")
                runner.launch(target)
            self._active_runner = runner
            self._active_path = target
            return True
        return False


__all__ = ["CodegenFileRunnerManager", "FinalCodeFileRunner"]
