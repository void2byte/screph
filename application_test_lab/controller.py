"""Shared ownership of live sessions, run plans, results and report files."""

from dataclasses import dataclass
from copy import deepcopy
import json
from pathlib import Path
import logging
import sys
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from .catalog import scenario_catalog
from .client import ManagedScrephTestSession
from .contracts import RUN_REPORT_FORMAT, utc_now
from .plans import RunPlan
from .reports import write_document


TOUR_WORKSPACE_MARKER = ".screph-tour-workspace.json"


def prepare_demo_workspace(workspace_root: Path, scenario_ids, *, config_root: Path) -> None:
    """Create or validate the explicit marker required by guided demos.

    A marker is created only for a genuinely empty managed workspace.  This
    prevents an arbitrary user/project directory from being reclassified as a
    disposable tour workspace while allowing repeated plans in one marked
    session workspace.
    """
    if not any(str(item).startswith("demo.") for item in scenario_ids):
        return
    root = Path(workspace_root).expanduser()
    config = Path(config_root).expanduser().resolve()
    is_junction = getattr(root, "is_junction", lambda: False)
    if root.is_symlink() or is_junction():
        raise RuntimeError("The demo workspace cannot be a symbolic link")
    root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        raise RuntimeError("The demo workspace must be a directory")
    marker = root / TOUR_WORKSPACE_MARKER
    if marker.is_symlink() or getattr(marker, "is_junction", lambda: False)():
        raise RuntimeError("The demo workspace marker cannot be a symbolic link")
    if marker.exists():
        if marker.stat().st_size > 64 * 1024:
            raise RuntimeError("The demo workspace marker is too large")
        try:
            identity = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError("The demo workspace marker is corrupt") from exc
        workspace_value = identity.get("workspace") if isinstance(identity, dict) else None
        if (not isinstance(identity, dict)
                or not isinstance(workspace_value, str) or not workspace_value.strip()
                or identity.get("format") != "screph.tour-workspace.v1"
                or Path(workspace_value).expanduser().resolve() != root.resolve()):
            raise RuntimeError("The demo workspace marker belongs to another directory")
        config_value = identity.get('config')
        if (not isinstance(config_value, str) or not config_value.strip()
                or Path(config_value).resolve() != config
                or identity.get('personal_config_imported') is not False):
            raise RuntimeError("The demo workspace marker does not match the isolated configuration")
        return
    entries = [item for item in root.iterdir() if item.name != TOUR_WORKSPACE_MARKER]
    if entries:
        raise RuntimeError(
            "The demo requires a fresh managed workspace. This directory already contains files. "
            "Choose a new Test Lab session root."
        )
    payload = {"format": "screph.tour-workspace.v1", "workspace": str(root.resolve()),
               "config": str(config), "created_utc": utc_now(), "personal_config_imported": False}
    temporary = root / f"{TOUR_WORKSPACE_MARKER}.{uuid4().hex}.writing"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(marker)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"Could not create the demo workspace marker: {exc}") from exc


@dataclass(frozen=True)
class LaunchSettings:
    project_root: Path
    config_root: Path
    workspace_root: Path
    python_executable: Path = Path(sys.executable)
    platform: str = ""
    model_config_root: Path | None = None

    def to_kwargs(self) -> dict:
        return dict(project_root=self.project_root, config_root=self.config_root,
                    workspace_root=self.workspace_root, python_executable=self.python_executable,
                    platform=self.platform, model_config_root=self.model_config_root)


class TestLabController(QObject):
    state_changed = Signal(str, str)
    cancel_requested = Signal()
    catalog_received = Signal(object)
    event_received = Signal(object)
    report_saved = Signal(object, str)
    process_output = Signal(str, str)
    error_received = Signal(str)
    process_finished = Signal(int)

    def __init__(self, settings: LaunchSettings, *, session_root: Path, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.session_root = Path(session_root)
        from .verification_log import VerificationLog, diagnostic_root
        self.diagnostics_root = diagnostic_root(self.session_root, settings.project_root)
        self.verification_log = VerificationLog(self.diagnostics_root / "logs")
        self._process_log_handler = None
        self.destroyed.connect(lambda: self._close_logs())
        self.session = ManagedScrephTestSession(self)
        self.session.state_changed.connect(self._on_state)
        self.session.catalog_received.connect(self._on_catalog)
        self.session.event_received.connect(self._on_event)
        self.session.process_output.connect(self._on_output)
        self.session.error_received.connect(self._on_error)
        self.session.process_finished.connect(self._on_finished)
        self.state = "stopped"
        self.message = self.tr("Screph ещё не запущен")
        self.plan: RunPlan | None = None
        self.report: dict | None = None
        self.report_path: Path | None = None
        self.process_log_path: Path | None = None
        self.results: list[dict] = []
        self.active_scenario = ""
        self._demo_ack_connected = False
        self._active_started = {}
        self._run_id = ""
        self.active_progress = {}
        self.model_usage = {}
        self.last_error = ""
        self._pending_plan: RunPlan | None = None
        self._plan_active = False
        from .narration_preparation import NarrationPreparation
        self._narration_preparation = NarrationPreparation(self)
        self._narration_preparation.progress.connect(self._narration_progress)
        self._narration_preparation.finished.connect(self._narration_prepared)
        self._preparing_narration = False
        self._shutdown_when_idle = False
        self._cancel_deadline = QTimer(self)
        self._cancel_deadline.setSingleShot(True)
        self._cancel_deadline.setInterval(10_000)
        self._cancel_deadline.timeout.connect(self._cancel_timed_out)

    @property
    def is_running(self) -> bool:
        return self._plan_active

    def catalog(self) -> dict:
        return {"scenarios": [item.to_document() for item in scenario_catalog()]}

    def snapshot(self) -> dict:
        return {"state": self.state, "message": self.message, "running": self.is_running,
                "process_running": self.session.is_process_running,
                "active_scenario": self.active_scenario,
                "results": [{key: result.get(key) for key in (
                    "scenario_id", "iteration", "status", "duration_ms", "summary", "error")}
                            for result in self.results],
                "active_progress": dict(self.active_progress),
                "model_usage": dict(self.model_usage),
                "plan": self.plan.to_document() if self.plan else None,
                "report_path": str(self.report_path or ""),
                "process_log_path": str(self.process_log_path or ""),
                "verification_log_path": str(self.verification_log.path),
                "verification_sequence": self.verification_log.sequence,
                "error": self.last_error}

    def configure(self, settings: LaunchSettings) -> None:
        if self.session.is_process_running or self.is_running:
            raise RuntimeError("Session paths cannot change while Screph is running")
        self.settings = settings

    def launch(self) -> None:
        if self.session.is_process_running:
            raise RuntimeError("Screph is already running")
        self.last_error = ""
        self.process_log_path = self.diagnostics_root / "logs" / f"main-{uuid4().hex}.log"
        self.process_log_path.parent.mkdir(parents=True, exist_ok=True)
        if self._process_log_handler is not None:
            self._process_log_handler.close()
        from .verification_log import ByteRotatingFileHandler
        self._process_log_handler = ByteRotatingFileHandler(self.process_log_path, maxBytes=4 * 1024 * 1024,
                                                       backupCount=1, encoding="utf-8")
        self._process_log_handler.setFormatter(logging.Formatter("%(message)s"))
        try:
            self.session.launch(**self.settings.to_kwargs())
        except Exception as error:
            self._on_error(str(error))
            raise

    def run(self, plan: RunPlan, *, report_path: Path | None = None) -> None:
        if self.is_running or self._narration_preparation.busy or self.state in {"starting", "connecting", "stopping"}:
            raise RuntimeError("Test Lab is busy")
        if self.report and self.report.get("requires_restart") and self.session.is_process_running:
            raise RuntimeError("Restart Screph after a scenario timeout")
        plan = plan.validated()
        from .narration_locales import narration_locale_for_parameters
        from dataclasses import replace
        parameters = deepcopy(plan.parameters)
        for values in parameters.values():
            if values.get("narration_locale") == "auto":
                values["narration_locale"] = narration_locale_for_parameters(values)
        plan = replace(plan, parameters=parameters)
        from .demonstrations import DEMONSTRATIONS
        if set(plan.scenario_ids).intersection(d.scenario_id for d in DEMONSTRATIONS):
            from .distribution import missing_demo_assets
            if missing_demo_assets():
                raise RuntimeError(self.tr('Учебные демонстрации не установлены или их файлы неполны. Выберите компонент «Учебные демонстрации» в установщике Screph.'))
        prepare_demo_workspace(self.settings.workspace_root, plan.scenario_ids, config_root=self.settings.config_root)
        self.plan = plan
        self.report = None
        self.results = []
        self.last_error = ""
        self.active_scenario = ""
        self._active_started = {}
        self._run_id = ""
        self.active_progress = {}
        self.model_usage = {}
        self.report_path = Path(report_path) if report_path else self.diagnostics_root / "reports" / f"run-{uuid4().hex}.json"
        self._pending_plan = plan
        self.session.set_connect_timeout_multiplier(plan.timeout_multiplier)
        self._plan_active = True
        self.verification_log.append("plan_queued", scenario_ids=list(plan.scenario_ids))
        self.event_received.emit({"event": "plan_queued", "plan": plan.to_document()})
        if any(parameters.get("narration_enabled", False) for parameters in plan.parameters.values()):
            self._preparing_narration = True
            self._set_state("preparing", self.tr("Подготавливаем озвучку демонстраций…"))
            narrated_ids = tuple(identity for identity in plan.scenario_ids
                                 if plan.parameters[identity].get("narration_enabled", False))
            preparation_options = {"include_launch_notice": False, "scenario_parameters": plan.parameters}
            if any(plan.parameters[identity].get("demo_script") for identity in narrated_ids):
                from .demo_authoring import validated_parameter
                preparation_options["script_documents"] = {
                    identity: validated_parameter(plan.parameters[identity]["demo_script"], identity)
                    for identity in narrated_ids if plan.parameters[identity].get("demo_script")}
            self._narration_preparation.start(narrated_ids, **preparation_options)
            return
        self._launch_pending_plan()

    def _narration_progress(self, completed, total):
        if self._preparing_narration and self.is_running:
            self._set_state("preparing", self.tr("Подготавливаем озвучку: {completed} из {total}…").format(
                completed=completed, total=total))

    def _narration_prepared(self, result):
        self._preparing_narration = False
        if not self.is_running:
            return
        if not result.ok:
            self._on_error(result.error.message)
            if not self.session.is_process_running:
                self.process_finished.emit(-1)
            return
        try:
            self._launch_pending_plan()
        except Exception as error:
            self._on_error(str(error))
            if not self.session.is_process_running:
                self.process_finished.emit(-1)

    def _launch_pending_plan(self):
        if self.session.client.is_connected:
            self._dispatch_pending_plan()
        else:
            self.launch()

    def _dispatch_pending_plan(self) -> None:
        plan = self._pending_plan
        if plan is None or self._preparing_narration:
            return
        self._pending_plan = None
        try:
            self.session.run(plan)
            self._set_state("running", self.tr("Выполняется набор тестов"))
        except Exception as error:
            self._on_error(str(error))

    def cancel(self) -> None:
        self.cancel_requested.emit()
        if not self.is_running:
            return
        if self._preparing_narration:
            self._narration_preparation.cancel()
            self._pending_plan = None
            self._abort_plan(self.tr("Подготовка озвучки отменена"), status="cancelled")
            if not self.session.is_process_running:
                self.process_finished.emit(0)
            return
        if self._pending_plan is not None:
            self._abort_plan(self.tr("Запуск отменён"), status="cancelled")
        else:
            self._set_state("cancelling", self.tr("Ожидаем завершения отмены…"))
            self._cancel_deadline.start()
            self.session.cancel()

    def approve_reviewed_code(self, review: dict) -> str:
        if not self.is_running or self.active_scenario != "agent.explorer-items.external":
            raise RuntimeError("Code review requires the active owned Explorer scenario")
        return self.session.client.request("approve-reviewed-code", review=review)

    def thread_snapshot(self) -> str:
        if not self.session.is_process_running or not self.session.client.is_connected:
            raise RuntimeError("Thread diagnostics require the connected managed application")
        return self.session.client.request("thread-snapshot")

    def acknowledge_demo_document(self, request_id, scenario_id, *, document=None, error=None) -> str:
        """Confirm only an actual store write, using the owned live session."""
        from .demo_document_protocol import validate_document_ack

        if (document is None) == (error is None):
            raise ValueError("A document acknowledgement requires either the saved document or an error")
        acknowledgement = {"request_id": request_id, "scenario_id": scenario_id,
                           "status": "saved" if error is None else "rejected"}
        acknowledgement.update({"document": document} if error is None else {"error": error})
        acknowledgement = validate_document_ack(acknowledgement)
        if not self.is_running or self.active_scenario != scenario_id:
            raise RuntimeError("Document acknowledgement requires its active owned demonstration")
        if not self._demo_ack_connected:
            self.session.client.response_received.connect(self._demo_document_ack_response)
            self._demo_ack_connected = True
        return self.session.client.request("demo-editor-document-ack", ack=acknowledgement)

    def _demo_document_ack_response(self, response):
        if response.get("command") != "demo-editor-document-ack":
            return
        result = response.get("result") or {}
        if result.get("accepted") is not True:
            self.error_received.emit(self.tr("Подтверждение сохранения отклонено проигрывателем: {error}").format(
                error=str(result.get("error") or "Unknown acknowledgement")[:2000]))

    def _cancel_timed_out(self):
        if self.is_running:
            self._abort_plan("Scenario did not acknowledge cancellation; managed process terminated", status="cancelled")
            self.session.terminate()

    def shutdown(self) -> None:
        if self.is_running:
            self._shutdown_when_idle = True
            self.cancel()
        else:
            self.session.shutdown()

    def _on_catalog(self, payload: object) -> None:
        self.catalog_received.emit(payload)
        if self._pending_plan is not None:
            available = {item.get("scenario_id") for item in payload.get("scenarios", ())}
            if set(self._pending_plan.scenario_ids).difference(available):
                self._on_error("Live application catalog does not contain the selected tests")
                return
            self._dispatch_pending_plan()

    def _on_state(self, state: str, message: str) -> None:
        self.verification_log.append("session_state", state=state, message=message)
        if state == "ready" and self.is_running:
            return
        self._set_state(state, message)

    def _set_state(self, state: str, message: str) -> None:
        self.state, self.message = state, message
        self.state_changed.emit(state, message)

    def _on_event(self, event: object) -> None:
        if not isinstance(event, dict):
            return
        name = event.get("event")
        if name in {"run_started", "scenario_started", "scenario_completed", "run_completed"}:
            if name == "scenario_completed":
                result = event.get("result") or {}
                self.verification_log.append(name, **{key: result.get(key) for key in
                    ("scenario_id", "status", "duration_ms", "error", "summary")})
            elif name == "run_completed":
                report = event.get("report") or {}
                self.verification_log.append(name, **{key: report.get(key) for key in
                    ("run_id", "status", "duration_ms", "passed", "failed", "blocked", "requires_restart")})
            else:
                self.verification_log.append(name, **{key: value for key, value in event.items()
                                                     if key not in {"event", "type"}})
        if name == "run_started":
            self._run_id = str(event.get("run_id", ""))
        if name == "model_usage":
            self.model_usage = deepcopy(event.get("usage") or {})
            if self.plan is not None and self.model_usage.get("reviews"):
                from dataclasses import replace
                from .model_budget import ModelLimits
                self.plan = replace(self.plan, model_limits=ModelLimits.from_document(self.model_usage["limits"]))
        if name == "scenario_started":
            self.active_scenario = str(event.get("scenario_id", ""))
            self._active_started = {"iteration": event.get("iteration", 1), "started_at": utc_now()}
            self.active_progress = {}
        elif name == "scenario_progress":
            self.active_progress = {"value": event.get("value", 0), "message": str(event.get("message", ""))}
        elif name == "scenario_completed":
            self.results.append(dict(event["result"]))
            self.active_scenario = ""
            self._active_started = {}
            self.active_progress = {}
        elif name == "run_completed":
            report = event.get("report")
            if not isinstance(report, dict):
                self._on_error("Live application returned no report")
                return
            self._complete_report(report)
        self.event_received.emit(event)

    def _complete_report(self, report: dict) -> None:
        self._cancel_deadline.stop()
        self.report = dict(report)
        self.model_usage = deepcopy(report.get("model_usage", self.model_usage))
        self.report["model_usage"] = deepcopy(self.model_usage)
        self.report["process_log_path"] = str(self.process_log_path or "")
        self.report["verification_log_path"] = str(self.verification_log.path)
        self._plan_active = False
        self._pending_plan = None
        self.active_scenario = ""
        try:
            write_document(self.report_path, self.report)
            self.report_saved.emit(self.report, str(self.report_path))
        except OSError as error:
            self.last_error = f"Report could not be saved: {error}"
            self.error_received.emit(self.last_error)
        self._set_state("ready" if self.session.client.is_connected else "stopped", self.tr("Набор тестов завершён"))
        if self._shutdown_when_idle:
            self._shutdown_when_idle = False
            self.session.shutdown()

    def _abort_plan(self, message: str, *, status="failed") -> None:
        if self.active_scenario:
            self.results.append({"scenario_id": self.active_scenario, "status": status,
                **self._active_started, "completed_at": utc_now(), "duration_ms": 0,
                "summary": "Managed process stopped before returning a scenario result",
                "error": message, "details": "",
                "evidence": {"interrupted_progress": dict(self.active_progress),
                             "duration_unavailable": True}})
        report = {"format": RUN_REPORT_FORMAT, "run_id": self._run_id or f"test-run:{uuid4().hex}",
                  "status": status, "completed_at": utc_now(),
                  "scenario_ids": list(self.plan.scenario_ids), "plan": self.plan.to_document(),
                  "results": list(self.results), "passed": sum(item["status"] == "passed" for item in self.results),
                  "failed": sum(item["status"] == "failed" for item in self.results),
                  "cancelled": int(status == "cancelled"), "error": message,
                  "model_usage": deepcopy(self.model_usage)}
        report["total"] = len(self.plan.scenario_ids) * self.plan.repetitions
        report["skipped"] = report["total"] - len(self.results)
        report["requires_restart"] = True
        self._complete_report(report)
        self.event_received.emit({"event": "run_completed", "report": report})

    def _on_error(self, message: str) -> None:
        self.last_error = str(message)
        self.verification_log.append("session_error", scenario=self.active_scenario, error=self.last_error)
        self.error_received.emit(self.last_error)
        if self.is_running:
            self._abort_plan(self.last_error)
            self.session.shutdown()

    def _on_output(self, channel: str, text: str) -> None:
        self.verification_log.ingest(channel, text, scenario=self.active_scenario)
        if self.process_log_path is not None:
            try:
                self._process_log_handler.emit(logging.LogRecord("test_lab.process", logging.INFO, "", 0,
                    f"[{channel}] {text[:64 * 1024]}", (), None))
            except OSError as error:
                self.error_received.emit(f"Process log could not be saved: {error}")
        self.process_output.emit(channel, text)

    def _on_finished(self, exit_code: int) -> None:
        self.verification_log.finish_output()
        self.verification_log.append("process_exit", exit_code=int(exit_code),
                                     shutdown_passed=exit_code == 0)
        if self._process_log_handler is not None:
            self._process_log_handler.close()
        if self.is_running:
            self._abort_plan(f"Screph exited before completing the plan: {exit_code}")
        if self.report is not None:
            self.report["shutdown_diagnostics"] = deepcopy(getattr(self.session, "shutdown_diagnostics", {}))
            self.report["process_exit_code"] = int(exit_code)
            self.report["shutdown_status"] = "passed" if exit_code == 0 else "failed"
            if exit_code != 0:
                self.report["status"] = "failed"
                self.report["session_error"] = f"Screph exited with {exit_code} after the scenario report"
            try:
                write_document(self.report_path, self.report)
                self.report_saved.emit(self.report, str(self.report_path))
            except OSError as error:
                self.error_received.emit(f"Process exit could not be recorded: {error}")
        self.process_finished.emit(exit_code)

    def _close_logs(self):
        self.verification_log.close()
        if self._process_log_handler is not None:
            self._process_log_handler.close()
