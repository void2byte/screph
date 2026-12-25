from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Optional, Dict, Any

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.probes import ProbeResult, probe_python_environment
from runtime.dependencies.service import RuntimeDependencyServiceError
from automation_runtime.manager_gui.gui_automation.events import (
    GuiRuntimeEventEnvelope,
    GuiRuntimeEventError,
)
from screph_input.control_state import (
    GuiInputControlState,
)
from screph_input.actuation import ActuationMode
from screph_input.preflight import (
    GuiActuationPreflight,
)
from automation_runtime.manager_gui.gui_automation.recorded_capture import (
    RecordedScreenCapture,
)

from .config import get_project_root
from .launch_readiness import (
    GuiLaunchReadinessIssue,
    GuiLaunchReadinessReport,
    GuiOcrReadiness,
)
from .run_output import GuiRunOutput

ROOT_DIR = get_project_root()
logger = logging.getLogger("automation_manager.runner")
ACTUATION_PREFLIGHT_MODULE = "screph_input.preflight"
MAX_ACCEPTED_GUI_EVENTS = 5_000
COOPERATIVE_STOP_GRACE_SECONDS = 1.5
COOPERATIVE_STOP_POLL_SECONDS = 0.05
GUI_SCRIPT_BASE_IMPORTS = ("numpy", "PIL", "cv2", "automation_runtime")
_RUNTIME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ScriptRunner(QObject):
    log_message = Signal(str)
    runtime_dependency_error = Signal(dict)
    screen_updated = Signal(np.ndarray, str, object)  # image, text, (left, top) on the screen
    template_updated = Signal(np.ndarray, str)
    text_search_updated = Signal(str, str)  # text, description
    # confidence (None when it was not measured, e.g. OCR), x, y, w, h
    match_detected = Signal(object, int, int, int, int)
    progress_changed = Signal(int, int, str)
    action_event = Signal(str)
    state_changed = Signal(str)
    finished = Signal(bool)

    def __init__(
        self,
        script_path: Path,
        parent: Optional[QObject] = None,
        *,
        settings_manager=None,
        run_output_root: Optional[Path] = None,
    ):
        super().__init__(parent)
        self._script_path = Path(script_path)
        self._dependency_service = RuntimeDependencyService(
            settings_manager=settings_manager,
        )
        self._process: Optional[subprocess.Popen[str]] = None
        self._is_running = False
        self._paused = False
        self._speed_factor = 1.0
        self._lock = threading.Lock()
        self._termination_lock = threading.Lock()
        self._control_lock = threading.RLock()
        self._control_path: Optional[Path] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._run_output_root = (
            None if run_output_root is None else Path(run_output_root)
        )
        self._run_output: Optional[GuiRunOutput] = None
        self._active_run_id: Optional[str] = None
        self._active_gui_session_id: Optional[str] = None
        self._gui_event_sequence = 0
        self._accepted_gui_events = 0
        self._stop_requested = False
        self._stop_mode: Optional[str] = None
        self._control_revision = 0

    def set_paused(self, paused: bool):
        """Sets the pause state."""
        self._paused = paused
        self._write_control_state()

    def set_speed(self, speed: float):
        """Sets the playback speed."""
        self._speed_factor = speed
        self._write_control_state()

    def inspect_launch_readiness(
        self,
        params: Dict[str, Any],
    ) -> GuiLaunchReadinessReport:
        """Passively inspect one concrete GUI script launch configuration."""

        params = dict(params)
        requested_mode = (
            str(params.get("actuation_mode") or ActuationMode.DISABLED.value)
            .strip()
            .lower()
        )
        try:
            actuation_mode = ActuationMode(requested_mode)
        except ValueError:
            actuation_mode = ActuationMode.DISABLED

        issues: list[GuiLaunchReadinessIssue] = []
        script_path = self._script_path.expanduser().resolve(strict=False)
        if not script_path.exists():
            issues.append(
                GuiLaunchReadinessIssue(
                    code="script_missing",
                    component="script",
                    detail=f"GUI automation script does not exist: {script_path}",
                    repair_hint="Select an existing Python script.",
                )
            )
        elif not script_path.is_file():
            issues.append(
                GuiLaunchReadinessIssue(
                    code="script_not_file",
                    component="script",
                    detail=f"GUI automation script is not a file: {script_path}",
                    repair_hint="Select a Python file instead of a directory.",
                )
            )
        elif script_path.suffix.lower() != ".py":
            issues.append(
                GuiLaunchReadinessIssue(
                    code="script_extension_unsupported",
                    component="script",
                    detail="Automation Manager runs Python scripts with the .py suffix.",
                    repair_hint="Select or export a .py automation script.",
                )
            )

        python_cmd: list[str] = []
        python_executable = ""
        python_version = ""
        try:
            python_cmd = self._resolve_python_command()
        except RuntimeDependencyServiceError as exc:
            issues.append(
                GuiLaunchReadinessIssue(
                    code="script_runtime_unavailable",
                    component="script.runtime",
                    detail=str(exc),
                    repair_hint=(
                        "Install, repair, or select script.runtime in Runtime "
                        "Dependency Manager."
                    ),
                )
            )
        if python_cmd:
            runtime_probe = self._probe_gui_script_runtime(python_cmd, params)
            python_executable = runtime_probe.path
            python_version = runtime_probe.version
            if not runtime_probe.is_valid:
                issues.append(
                    GuiLaunchReadinessIssue(
                        code="script_runtime_imports_unavailable",
                        component="script.runtime",
                        detail=(
                            runtime_probe.error
                            or f"script.runtime probe returned {runtime_probe.status}"
                        ),
                        repair_hint=(
                            "Repair the selected script.runtime so numpy, Pillow, "
                            "OpenCV, and automation_runtime import successfully."
                        ),
                    )
                )
                python_cmd = []

        recording_path, recording_kind, recording_issue = (
            self._inspect_recording_source(
                params.get("recording_path"),
                required="recording_path" in params,
            )
        )
        if recording_issue is not None:
            issues.append(recording_issue)

        ocr_language = str(params.get("ocr_lang") or "eng").strip() or "eng"
        ocr_required = self._parse_bool(params.get("ocr_required"))
        if python_cmd:
            ocr_readiness = self._inspect_ocr_in_runtime(
                python_cmd,
                language=ocr_language,
                required=ocr_required,
                params=params,
            )
        else:
            ocr_readiness = GuiOcrReadiness(
                ready=False,
                required=ocr_required,
                language=ocr_language,
                detail="OCR was not checked because script.runtime is unavailable",
                repair_hint="Repair script.runtime, then check launch readiness again.",
            )
        if ocr_required and not ocr_readiness.ready:
            issues.append(
                GuiLaunchReadinessIssue(
                    code="ocr_not_ready",
                    component="ocr.runtime",
                    detail=ocr_readiness.detail,
                    repair_hint=ocr_readiness.repair_hint,
                )
            )

        if actuation_mode is ActuationMode.LIVE:
            if python_cmd:
                actuation_readiness = self._inspect_actuation_in_runtime(
                    python_cmd,
                    params,
                )
            else:
                actuation_readiness = GuiActuationPreflight(
                    mode=actuation_mode,
                    ready=False,
                    backend=None,
                    detail="live input was not checked because script.runtime is unavailable",
                    repair_hint="Repair script.runtime, then check launch readiness again.",
                )
        elif actuation_mode in {ActuationMode.DISABLED, ActuationMode.RECORD}:
            actuation_readiness = GuiActuationPreflight(
                mode=actuation_mode,
                ready=True,
                backend=None,
                detail=f"{actuation_mode.value} mode does not use an input backend",
            )
        else:
            actuation_readiness = GuiActuationPreflight(
                mode=actuation_mode,
                ready=False,
                backend=None,
                detail=f"unsupported GUI actuation mode: {requested_mode!r}",
            )
        if not actuation_readiness.ready:
            issues.append(
                GuiLaunchReadinessIssue(
                    code="actuation_not_ready",
                    component="gui.input",
                    detail=actuation_readiness.detail,
                    repair_hint=actuation_readiness.repair_hint or "",
                )
            )

        return GuiLaunchReadinessReport(
            script_path=str(script_path),
            actuation_mode=actuation_mode,
            actuation_readiness=actuation_readiness,
            python_executable=python_executable,
            python_version=python_version,
            recording_path=recording_path,
            recording_kind=recording_kind,
            ocr_readiness=ocr_readiness,
            issues=tuple(issues),
        )

    def _probe_gui_script_runtime(
        self,
        python_cmd: list[str],
        params: Dict[str, Any],
    ) -> ProbeResult:
        imports = GUI_SCRIPT_BASE_IMPORTS
        script = (
            "import importlib, json, sys\n"
            f"mods = {imports!r}\n"
            "missing = []\n"
            "for name in mods:\n"
            "    try:\n"
            "        importlib.import_module(name)\n"
            "    except Exception as exc:\n"
            "        missing.append({'name': name, 'error': str(exc)})\n"
            "payload = {'executable': sys.executable, "
            "'version': sys.version.split()[0], 'missing': missing}\n"
            "print(json.dumps(payload, ensure_ascii=False))\n"
            "raise SystemExit(1 if missing else 0)\n"
        )
        try:
            completed = subprocess.run(
                [*python_cmd, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                cwd=str(ROOT_DIR),
                env=self._preflight_environment(params),
                creationflags=self._process_creation_flags(),
            )
        except FileNotFoundError:
            return ProbeResult(status="missing", path=" ".join(python_cmd))
        except subprocess.TimeoutExpired as exc:
            return ProbeResult(
                status="broken",
                path=" ".join(python_cmd),
                error=f"GUI script runtime probe timed out: {exc}",
            )
        except Exception as exc:
            return ProbeResult(
                status="broken",
                path=" ".join(python_cmd),
                error=str(exc),
            )

        stdout = (completed.stdout or "").strip()
        payload: Dict[str, Any] = {}
        if stdout:
            try:
                candidate = json.loads(stdout.splitlines()[-1])
                if isinstance(candidate, dict):
                    payload = candidate
            except json.JSONDecodeError:
                payload = {}
        executable = str(payload.get("executable") or " ".join(python_cmd))
        version = str(payload.get("version") or "")
        if completed.returncode == 0:
            return ProbeResult(
                status="valid",
                path=executable,
                version=version,
            )
        missing = payload.get("missing")
        error = (
            f"Missing imports: {missing!r}"
            if missing
            else (completed.stderr or stdout or "runtime probe failed")[-800:]
        )
        return ProbeResult(
            status="broken",
            path=executable,
            version=version,
            error=error,
        )

    def _inspect_ocr_in_runtime(
        self,
        python_cmd: list[str],
        *,
        language: str,
        required: bool,
        params: Dict[str, Any],
    ) -> GuiOcrReadiness:
        repair_hint = (
            "Install or repair ocr.runtime and ensure pytesseract is available "
            "in the selected script.runtime."
        )
        try:
            executable = self._resolve_ocr_executable()
        except RuntimeDependencyServiceError as exc:
            return GuiOcrReadiness(
                ready=False,
                required=required,
                language=language,
                detail=f"ocr.runtime is unavailable: {exc}",
                repair_hint=repair_hint,
            )

        script = (
            "import json, os\n"
            "payload = {'ready': False, 'version': '', 'languages': [], "
            "'detail': ''}\n"
            "try:\n"
            "    import pytesseract\n"
            "    pytesseract.pytesseract.tesseract_cmd = os.environ['TESSERACT_CMD']\n"
            "    payload['version'] = str(pytesseract.get_tesseract_version())\n"
            "    payload['languages'] = sorted(set(pytesseract.get_languages()))\n"
            "    requested = [item for item in "
            "os.environ.get('AM_OCR_LANG', 'eng').split('+') if item]\n"
            "    missing = [item for item in requested "
            "if item != 'auto' and item not in payload['languages']]\n"
            "    payload['ready'] = not missing\n"
            "    payload['detail'] = ('OCR runtime is ready' if not missing else "
            "'OCR language data is missing: ' + ', '.join(missing))\n"
            "except Exception as exc:\n"
            "    payload['detail'] = str(exc)\n"
            "print(json.dumps(payload, ensure_ascii=False))\n"
            "raise SystemExit(0 if payload['ready'] else 2)\n"
        )
        env = self._preflight_environment(params)
        env["TESSERACT_CMD"] = executable
        env["AM_OCR_LANG"] = language
        try:
            completed = subprocess.run(
                [*python_cmd, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                cwd=str(ROOT_DIR),
                env=env,
                creationflags=self._process_creation_flags(),
            )
            payload = self._parse_json_object_output(completed.stdout or "")
            ready = bool(payload.get("ready")) and completed.returncode == 0
            languages = tuple(
                str(item).strip()
                for item in payload.get("languages", [])
                if str(item).strip()
            )
            detail = str(payload.get("detail") or "OCR runtime probe failed").strip()
            version = str(payload.get("version") or "").strip()
        except subprocess.TimeoutExpired:
            ready = False
            languages = ()
            detail = "OCR runtime inspection timed out"
            version = ""
        except Exception as exc:
            ready = False
            languages = ()
            detail = f"OCR runtime inspection failed: {exc}"
            version = ""
        return GuiOcrReadiness(
            ready=ready,
            required=required,
            language=language,
            executable=executable,
            version=version,
            available_languages=languages,
            detail=detail,
            repair_hint="" if ready else repair_hint,
        )

    def _resolve_ocr_executable(self) -> str:
        for env_key in (
            "TESSERACT_CMD",
            "TESSERACT_PATH",
            "OCR_TESSERACT_PATH",
        ):
            raw_path = str(os.getenv(env_key) or "").strip()
            if raw_path and Path(raw_path).expanduser().is_file():
                return str(Path(raw_path).expanduser().resolve(strict=False))
        return self._dependency_service.executable_path_for_component("ocr.runtime")

    @staticmethod
    def _parse_json_object_output(output: str) -> Dict[str, Any]:
        for line in reversed((output or "").splitlines()):
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                return candidate
        raise RuntimeError("process returned no structured JSON result")

    @staticmethod
    def _parse_bool(value: Any) -> bool:
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _inspect_recording_source(
        raw_path: Any,
        *,
        required: bool = False,
    ) -> tuple[str, str, Optional[GuiLaunchReadinessIssue]]:
        value = str(raw_path or "").strip()
        if not value:
            if required:
                return (
                    "",
                    "invalid",
                    GuiLaunchReadinessIssue(
                        code="recorded_source_required",
                        component="recorded_source",
                        detail="recorded replay is enabled but no source is selected",
                        repair_hint="Select a frame folder or video file.",
                    ),
                )
            return "", "live", None
        source_path = Path(value).expanduser().resolve(strict=False)
        kind = (
            "folder"
            if source_path.is_dir()
            else "video" if source_path.is_file() else "invalid"
        )
        if kind == "invalid":
            return (
                str(source_path),
                kind,
                GuiLaunchReadinessIssue(
                    code="recorded_source_missing",
                    component="recorded_source",
                    detail=f"recorded source does not exist: {source_path}",
                    repair_hint="Select an existing frame folder or video file.",
                ),
            )
        capture = None
        try:
            capture = RecordedScreenCapture(str(source_path), loop=False)
            frame = capture.capture_screen_numpy()
            if frame is None or getattr(frame, "size", 0) == 0:
                status = capture.status
                detail = status.detail or "recorded source contains no readable frame"
                raise RuntimeError(f"{status.state.value}: {detail}")
        except Exception as exc:
            return (
                str(source_path),
                kind,
                GuiLaunchReadinessIssue(
                    code="recorded_source_unreadable",
                    component="recorded_source",
                    detail=f"cannot read recorded source: {exc}",
                    repair_hint=(
                        "Select a supported video or a folder containing readable "
                        "PNG/JPEG/BMP frames."
                    ),
                ),
            )
        finally:
            if capture is not None:
                capture.close()
        return str(source_path), kind, None

    def _inspect_actuation_in_runtime(
        self,
        python_cmd: list[str],
        params: Dict[str, Any],
    ) -> GuiActuationPreflight:
        env = self._preflight_environment(params)
        env["AM_PREFLIGHT_INSPECTION_ONLY"] = "1"
        command = [*python_cmd, "-u", "-m", ACTUATION_PREFLIGHT_MODULE]
        try:
            completed = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                cwd=str(ROOT_DIR),
                env=env,
                creationflags=self._process_creation_flags(),
            )
            report = self._parse_actuation_preflight_output(completed.stdout or "")
            readiness = self._actuation_preflight_from_mapping(report)
            if completed.returncode != 0 and readiness.ready:
                raise RuntimeError(
                    "GUI actuation readiness process reported ready but exited "
                    f"with {completed.returncode}"
                )
        except subprocess.TimeoutExpired:
            return GuiActuationPreflight(
                mode=ActuationMode.LIVE,
                ready=False,
                backend=None,
                detail="GUI actuation readiness inspection timed out",
                repair_hint="Review the selected input backend and device connection.",
            )
        except Exception as exc:
            return GuiActuationPreflight(
                mode=ActuationMode.LIVE,
                ready=False,
                backend=None,
                detail=f"GUI actuation readiness inspection failed: {exc}",
                repair_hint="Review Input Emulation settings and backend diagnostics.",
            )
        return readiness

    @staticmethod
    def _actuation_preflight_from_mapping(
        report: Dict[str, Any],
    ) -> GuiActuationPreflight:
        try:
            mode = ActuationMode(str(report["mode"]).strip().lower())
            ready = report["ready"]
            if not isinstance(ready, bool):
                raise TypeError("ready must be a boolean")
            backend_value = report.get("backend")
            backend = None if backend_value is None else str(backend_value).strip()
            detail = str(report["detail"]).strip()
            if not detail:
                raise ValueError("detail must not be empty")
            repair_value = report.get("repair_hint")
            repair_hint = (
                None if repair_value is None else str(repair_value).strip() or None
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"invalid GUI actuation preflight report: {exc}"
            ) from exc
        return GuiActuationPreflight(
            mode=mode,
            ready=ready,
            backend=backend,
            detail=detail,
            repair_hint=repair_hint,
        )

    @staticmethod
    def _parse_actuation_preflight_output(output: str) -> Dict[str, Any]:
        for line in reversed((output or "").splitlines()):
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and "ready" in candidate:
                return candidate
        raise RuntimeError(
            "GUI actuation preflight returned no structured result: "
            + (output or "").strip()
        )

    @staticmethod
    def _preflight_environment(params: Dict[str, Any]) -> Dict[str, str]:
        env = os.environ.copy()
        for key, value in params.items():
            env[f"AM_{key.upper()}"] = str(value)
        env.pop("AM_CONTROL_FILE", None)
        env.pop("AM_ACTUATION_PREFLIGHT_PASSED", None)
        root_str = str(ROOT_DIR)
        pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = (
            root_str + os.pathsep + pythonpath if pythonpath else root_str
        )
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONUTF8", "1")
        return env

    def _configure_ocr_runtime_environment(
        self,
        python_cmd: list[str],
        params: Dict[str, Any],
        env: Dict[str, str],
    ) -> None:
        """Bind the selected optional OCR executable to the child environment."""

        env.pop("TESSERACT_CMD", None)
        env.pop("TESSERACT_PATH", None)
        env.pop("OCR_TESSERACT_PATH", None)
        required = self._parse_bool(params.get("ocr_required"))
        try:
            executable = self._resolve_ocr_executable()
        except RuntimeDependencyServiceError:
            if required:
                raise
            logger.info("Optional ocr.runtime is unavailable for this GUI launch")
            return

        env["TESSERACT_CMD"] = executable
        env["OCR_TESSERACT_PATH"] = executable
        if not required:
            return
        readiness = self._inspect_ocr_in_runtime(
            python_cmd,
            language=str(params.get("ocr_lang") or "eng").strip() or "eng",
            required=True,
            params=params,
        )
        if not readiness.ready:
            raise RuntimeDependencyServiceError(
                f"Required OCR runtime is not ready: {readiness.detail}"
            )

    @Slot(dict)
    def start(self, params: Dict[str, Any]):
        params = dict(params)
        run_id = self._runtime_id(
            params.get("gui_run_id"),
            prefix="gui-run",
        )
        session_id = self._runtime_id(
            params.get("gui_session_id"),
            prefix="gui-session",
        )
        params["gui_run_id"] = run_id
        params["gui_session_id"] = session_id
        requested_speed = params.get("speed_factor", self._speed_factor)
        try:
            parsed_speed = float(requested_speed)
        except (TypeError, ValueError):
            parsed_speed = self._speed_factor
        with self._lock:
            worker = self._worker_thread
            if self._is_running or (
                worker is not None and (worker.ident is None or worker.is_alive())
            ):
                logger.warning("start() called, but the runner is already running")
                return
            if self._process is not None and self._process.poll() is None:
                logger.error("start() rejected: the previous child process is still running")
                return
            if math.isfinite(parsed_speed) and parsed_speed > 0:
                self._speed_factor = max(0.01, parsed_speed)
            self._is_running = True
            self._run_output = None
            self._active_run_id = run_id
            self._active_gui_session_id = session_id
            self._gui_event_sequence = 0
            self._accepted_gui_events = 0
            self._stop_requested = False
            self._stop_mode = None
            self._control_revision = 0
            thread = threading.Thread(
                target=self._run_process,
                args=(dict(params),),
                daemon=True,
            )
            self._worker_thread = thread

        self.state_changed.emit("starting")
        self.log_message.emit(QCoreApplication.translate("AutomationMessages", "Runner стартует"))
        logger.info("Runner.start: script=%s params=%s", self._script_path, params)
        try:
            thread.start()
        except Exception:
            with self._lock:
                self._is_running = False
                self._worker_thread = None
            raise

    @Slot()
    def stop(self) -> bool:
        with self._lock:
            if not self._is_running and (
                self._process is None or self._process.poll() is not None
            ):
                logger.info("Runner.stop: ignored, already stopped")
                return True
            if self._stop_requested and self._stop_mode != "failed":
                logger.info("Runner.stop: cooperative stop has already been requested")
                return True
            self._stop_requested = True
            process = self._process

        self.state_changed.emit("stopping")
        logger.info("Runner.stop: cooperative stop requested")
        cooperative_available = (
            process is not None
            and process.poll() is None
            and self._control_path is not None
            and self._write_control_state()
        )
        if cooperative_available and process is not None:
            with self._lock:
                self._stop_mode = "cooperative"
            if self._wait_for_cooperative_exit(
                process,
                timeout=COOPERATIVE_STOP_GRACE_SECONDS,
            ):
                with self._lock:
                    self._stop_mode = "cooperative"
                self.log_message.emit(self.tr("Скрипт подтвердил запрос остановки"))
                return True
            self.log_message.emit(
                QCoreApplication.translate(
                    "AutomationMessages",
                    "Runner: cooperative stop не подтверждён, завершаю process tree",
                )
            )
            if process.poll() is not None:
                with self._lock:
                    self._is_running = False
                    self._stop_mode = "failed"
                self.log_message.emit(
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "Runner: процесс завершился, но cleanup descendants не подтверждён",
                    )
                )
                return False

        with self._lock:
            self._is_running = False
            self._stop_mode = "forced_process_tree"
        if process is None:
            with self._lock:
                self._stop_mode = "cancelled_before_spawn"
            logger.warning("Runner.stop: process is None (not started yet?)")
            return True
        stopped = self._terminate_process(timeout=5.0)
        with self._lock:
            if not stopped:
                self._stop_mode = "failed"
        return stopped

    @staticmethod
    def _descendant_pids(
        process: subprocess.Popen[str],
    ) -> Optional[set[int]]:
        try:
            import psutil
        except ImportError:
            return None
        try:
            parent = psutil.Process(process.pid)
            return {child.pid for child in parent.children(recursive=True)}
        except psutil.NoSuchProcess:
            return set()
        except Exception:
            logger.exception("Failed to snapshot GUI runner descendants")
            return None

    @staticmethod
    def _terminate_known_descendants(
        process_ids: set[int],
        *,
        timeout: float,
    ) -> bool:
        if not process_ids:
            return True
        try:
            import psutil
        except ImportError:
            return False
        processes = []
        for process_id in sorted(process_ids, reverse=True):
            try:
                processes.append(psutil.Process(process_id))
            except psutil.NoSuchProcess:
                continue
        for child in processes:
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                continue
        _, alive = psutil.wait_procs(processes, timeout=max(0.0, timeout))
        for child in alive:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                continue
        _, alive = psutil.wait_procs(alive, timeout=max(0.0, timeout))
        if alive:
            logger.error(
                "Cooperative stop left live descendants: %s",
                [child.pid for child in alive],
            )
            return False
        return True

    def _wait_for_cooperative_exit(
        self,
        process: subprocess.Popen[str],
        *,
        timeout: float,
    ) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        known_descendants: set[int] = set()
        initial_descendants = self._descendant_pids(process)
        process_tree_known = initial_descendants is not None
        if initial_descendants is not None:
            known_descendants.update(initial_descendants)
        while process.poll() is None:
            descendants = self._descendant_pids(process)
            if descendants is None:
                process_tree_known = False
            else:
                known_descendants.update(descendants)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                process.wait(timeout=min(remaining, COOPERATIVE_STOP_POLL_SECONDS))
            except subprocess.TimeoutExpired:
                continue

        if not process_tree_known:
            logger.error("Cannot prove cooperative process-tree cleanup without psutil")
            return False
        return self._terminate_known_descendants(
            known_descendants,
            timeout=2.0,
        )

    def _terminate_process(self, *, timeout: float) -> bool:
        with self._termination_lock:
            return self._terminate_process_locked(timeout=timeout)

    def _terminate_process_locked(self, *, timeout: float) -> bool:
        process = self._process
        if process is None or process.poll() is not None:
            return True
        try:
            import psutil

            parent = psutil.Process(process.pid)
            descendants = parent.children(recursive=True)
            process_tree = [*reversed(descendants), parent]
            for tree_process in process_tree:
                try:
                    tree_process.terminate()
                except psutil.NoSuchProcess:
                    continue
            _, alive = psutil.wait_procs(process_tree, timeout=timeout)
            for tree_process in alive:
                try:
                    tree_process.kill()
                except psutil.NoSuchProcess:
                    continue
            _, alive = psutil.wait_procs(alive, timeout=timeout)
            process.wait(timeout=timeout)
            if alive:
                logger.error(
                    "Runner process tree still has live descendants: %s",
                    [item.pid for item in alive],
                )
                return False
            return True
        except ImportError:
            logger.warning(
                "psutil is unavailable; falling back to direct child termination"
            )
        except Exception as tree_exc:
            logger.warning("Runner process-tree termination failed: %s", tree_exc)
        try:
            process.terminate()
            process.wait(timeout=timeout)
            return False
        except Exception as terminate_exc:
            logger.warning("Runner terminate failed: %s", terminate_exc)
        try:
            process.kill()
            process.wait(timeout=timeout)
            return False
        except Exception:
            logger.exception("Runner process could not be stopped")
            return False

    def wait_for_finished(self, timeout: float = 5.0) -> bool:
        thread = self._worker_thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(timeout=max(0.0, float(timeout)))
        return not thread.is_alive()

    def is_running(self) -> bool:
        with self._lock:
            return self._is_running

    @property
    def script_path(self) -> Path:
        return self._script_path

    @property
    def current_run_id(self) -> Optional[str]:
        with self._lock:
            return self._active_run_id

    @property
    def current_stop_mode(self) -> Optional[str]:
        with self._lock:
            return self._stop_mode

    @property
    def current_output_dir(self) -> Optional[Path]:
        with self._lock:
            output = self._run_output
        return None if output is None else output.run_dir

    @property
    def current_manifest_path(self) -> Optional[Path]:
        with self._lock:
            output = self._run_output
        return None if output is None else output.manifest_path

    @staticmethod
    def _runtime_id(value: Any, *, prefix: str) -> str:
        candidate = str(value or "").strip()
        if not candidate:
            candidate = f"{prefix}-{uuid.uuid4().hex}"
        if not _RUNTIME_ID_RE.fullmatch(candidate):
            raise ValueError(f"invalid GUI runtime id: {candidate!r}")
        return candidate

    def _prepare_run_output(
        self,
        params: Dict[str, Any],
    ) -> GuiRunOutput:
        output = GuiRunOutput(
            run_id=str(params["gui_run_id"]),
            session_id=str(params["gui_session_id"]),
            script_path=self._script_path,
            launch_params=params,
            root=self._run_output_root,
        )
        with self._lock:
            self._run_output = output
        return output

    def _finalize_run_output(
        self,
        *,
        status: str,
        exit_code: Optional[int],
    ) -> bool:
        with self._lock:
            output = self._run_output
        if output is None:
            return False
        try:
            output.finalize(
                status=status,
                exit_code=exit_code,
                termination_mode=(
                    self.current_stop_mode if status == "stopped" else None
                ),
            )
            return True
        except Exception:
            logger.exception("Failed to finalize GUI run output manifest")
            return False

    @staticmethod
    def _process_creation_flags() -> int:
        if sys.platform != "win32":
            return 0
        return getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )

    def _spawn_managed_process(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: Dict[str, str],
    ) -> Optional[subprocess.Popen[str]]:
        """Atomically honor cancellation while assigning the owned child."""

        with self._lock:
            if not self._is_running:
                return None
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=str(cwd),
                env=env,
                creationflags=self._process_creation_flags(),
                start_new_session=(sys.platform != "win32"),
                encoding="utf-8",
                errors="replace",
            )
            self._process = process
            return process

    def _clear_managed_process(
        self,
        process: subprocess.Popen[str],
    ) -> None:
        with self._lock:
            if self._process is process:
                self._process = None

    def _run_actuation_preflight(
        self,
        python_cmd: list[str],
        params: Dict[str, Any],
        env: Dict[str, str],
    ) -> bool:
        mode = str(params.get("actuation_mode") or "disabled").strip().lower()
        if mode != "live":
            return True

        self.log_message.emit(QCoreApplication.translate(
            "AutomationMessages",
            "Runner: проверка backend реального ввода",
        ))
        command = [
            *python_cmd,
            "-u",
            "-m",
            ACTUATION_PREFLIGHT_MODULE,
        ]
        process = self._spawn_managed_process(
            command,
            cwd=ROOT_DIR,
            env=env,
        )
        if process is None:
            return False
        try:
            try:
                output, _ = process.communicate(timeout=15.0)
            except subprocess.TimeoutExpired as exc:
                self._terminate_process(timeout=2.0)
                raise RuntimeError("GUI actuation preflight timed out") from exc
        finally:
            self._clear_managed_process(process)

        if not self.is_running():
            return False

        report = self._parse_actuation_preflight_output(output or "")
        if process.returncode != 0 or not bool(report.get("ready")):
            detail = str(report.get("detail") or "input backend is not ready")
            repair_hint = str(report.get("repair_hint") or "").strip()
            if repair_hint:
                detail = f"{detail}. {repair_hint}"
            raise RuntimeError(f"GUI actuation preflight failed: {detail}")

        backend = str(report.get("backend") or "configured backend")
        self.log_message.emit(QCoreApplication.translate(
            "AutomationMessages",
            "Runner: backend реального ввода готов: {backend}",
        ).format(backend=backend))
        env["AM_ACTUATION_PREFLIGHT_PASSED"] = "1"
        return True

    def _resolve_python_command(self) -> list[str]:
        override = os.environ.get("AM_PYTHON_EXECUTABLE", "").strip()
        if override:
            override_path = Path(override)
            if not override_path.exists():
                raise RuntimeDependencyServiceError(
                    f"AM_PYTHON_EXECUTABLE points to a missing file: {override_path}"
                )
            if not override_path.is_file():
                raise RuntimeDependencyServiceError(
                    f"AM_PYTHON_EXECUTABLE is not a file: {override_path}"
                )
            return [str(override_path)]

        return self._dependency_service.python_command_for_component("script.runtime")

    def _main_cli_command(self, *args: str) -> str:
        dev_python = ROOT_DIR / ".venv" / "Scripts" / "python.exe"
        python_exe = dev_python if dev_python.exists() else Path(sys.executable)
        return subprocess.list2cmdline(
            [str(python_exe), str(ROOT_DIR / "main.py"), *args]
        )

    def _python_path_candidate_payloads(self) -> list[dict[str, str]]:
        executable_names = ("python.exe", "python3.exe", "python3.12.exe")
        candidates: list[Path] = []
        seen: set[Path] = set()
        for raw_part in os.environ.get("PATH", "").split(os.pathsep):
            part = raw_part.strip().strip('"')
            if not part:
                continue
            directory = Path(part).expanduser()
            for executable_name in executable_names:
                candidate = directory / executable_name
                try:
                    resolved = candidate.resolve(strict=False)
                except Exception:
                    resolved = candidate
                if resolved in seen or not candidate.is_file():
                    continue
                seen.add(resolved)
                candidates.append(candidate)
                if len(candidates) >= 8:
                    break
            if len(candidates) >= 8:
                break

        payloads: list[dict[str, str]] = []
        for candidate in candidates:
            probe = probe_python_environment(
                (str(candidate),),
                required_imports=("numpy", "PIL", "cv2", "pyautogui"),
                timeout_sec=8,
            )
            payloads.append(
                {
                    "path": str(candidate),
                    "status": probe.status,
                    "version": probe.version,
                    "error": probe.error,
                }
            )
        return payloads

    def _runtime_dependency_error_payload(
        self,
        exc: RuntimeDependencyServiceError,
    ) -> dict[str, object]:
        error = str(exc)
        path_candidates = self._python_path_candidate_payloads()
        payload: dict[str, object] = {
            "title": self.tr("Среда Python для скрипта не готова"),
            "summary": error,
            "details": error,
            "component_id": "script.runtime",
            "detected_global_path": "",
            "path_python_candidates": path_candidates,
        }
        lines = [
            self.tr(
                "Automation Manager не может запустить скрипт, потому что компонент "
                "script.runtime не готов."
            ),
            "",
            QCoreApplication.translate("AutomationMessages", "Ошибка: {error}").format(error=error),
        ]

        component_state = None
        try:
            snapshot = self._dependency_service.refresh_status(save=True)
            component_state = next(
                (
                    component
                    for component in snapshot.components
                    if component.id == "script.runtime"
                ),
                None,
            )
        except Exception as status_exc:
            logger.error(
                "Failed to refresh runtime dependency status after launch error",
                exc_info=True,
            )
            lines.extend(
                [
                    "",
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "Не удалось обновить статус runtime-зависимостей:",
                    ),
                    str(status_exc),
                ]
            )

        if component_state is not None:
            detected_global_path = str(
                getattr(component_state, "detected_global_path", "") or ""
            )
            payload["detected_global_path"] = detected_global_path
            lines.extend(
                [
                    "",
                    QCoreApplication.translate("AutomationMessages", "Текущий статус:"),
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "- выбранный источник: {selected_source}",
                    ).format(selected_source=component_state.selected_source),
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "- статус выбранного runtime: {status}",
                    ).format(status=component_state.status),
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "- локальный runtime: {local_path}",
                    ).format(local_path=component_state.local_path or component_state.path),
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "- найденный global Python: {detected_global_path}",
                    ).format(
                        detected_global_path=detected_global_path or QCoreApplication.translate(
                        "AutomationMessages",
                        "не найден",
                    ),
                    ),
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "- статус global Python: {global_status}",
                    ).format(global_status=component_state.global_status),
                ]
            )
            if component_state.last_error:
                lines.append(QCoreApplication.translate(
                    "AutomationMessages",
                    "- ошибка проверки: {last_error}",
                ).format(last_error=component_state.last_error))

            if detected_global_path and component_state.global_status == "valid":
                lines.extend(
                    [
                        "",
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Можно явно переключить script.runtime на найденный global "
                            "Python:",
                        ),
                        self._main_cli_command(
                            "--runtime-dependencies",
                            "configure",
                            "--runtime-dependency-component",
                            "script.runtime",
                            "--runtime-dependency-source",
                            "global",
                        ),
                    ]
                )
            elif detected_global_path:
                lines.extend(
                    [
                        "",
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Global Python найден, но он не проходит проверку нужных "
                            "импортов.",
                        ),
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Выберите другой python.exe или установите в этот environment "
                            "numpy, pillow, opencv-python и pyautogui.",
                        ),
                    ]
                )

        if path_candidates:
            lines.extend(["", QCoreApplication.translate("AutomationMessages", "Python из PATH:")])
            for candidate in path_candidates:
                version = candidate.get("version") or "version unknown"
                status = candidate.get("status") or "unknown"
                path = candidate.get("path") or ""
                line = f"- {path}: {status}; {version}"
                if candidate.get("error"):
                    line += f"; {candidate['error']}"
                lines.append(line)
            if any(candidate.get("status") == "valid" for candidate in path_candidates):
                lines.extend(
                    [
                        "",
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Готовые Python из PATH доступны кнопками в этом диалоге.",
                        ),
                    ]
                )

        lines.extend(
            [
                "",
                QCoreApplication.translate("AutomationMessages", "Варианты решения:"),
                QCoreApplication.translate(
                    "AutomationMessages",
                    "1. Нажмите «Указать Python...» и выберите готовый python.exe, в "
                    "котором есть numpy, pillow, opencv-python и pyautogui.",
                ),
                QCoreApplication.translate(
                    "AutomationMessages",
                    "2. Перед запуском Screph задайте AM_PYTHON_EXECUTABLE с путем к "
                    "готовому python.exe.",
                ),
                QCoreApplication.translate(
                    "AutomationMessages",
                    "3. Установите или почините локальный managed runtime:",
                ),
                self._main_cli_command(
                    "--runtime-dependencies",
                    "install",
                    "--runtime-dependency-component",
                    "script.runtime",
                    "--runtime-dependency-repair",
                ),
                QCoreApplication.translate(
                    "AutomationMessages",
                    "4. Либо сохраните custom runtime через CLI:",
                ),
                self._main_cli_command(
                    "--runtime-dependencies",
                    "configure",
                    "--runtime-dependency-component",
                    "script.runtime",
                    "--runtime-dependency-source",
                    "custom",
                    "--runtime-dependency-custom-path",
                    r"C:\Path\To\python.exe",
                ),
            ]
        )
        payload["details"] = "\n".join(lines)
        return payload

    def _run_process(self, params: Dict[str, Any]):
        terminal_status = "failed"
        terminal_exit_code: Optional[int] = None
        try:
            logger.info("Runner._run_process: begin")
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Runner: подготовка запуска процесса",
            ))
            run_output = self._prepare_run_output(params)
            if not self._script_path.exists():
                self.log_message.emit(QCoreApplication.translate(
                    "AutomationMessages",
                    "Файл не найден: {script_path}",
                ).format(script_path=self._script_path))
                logger.error("Script not found: %s", self._script_path)
                return

            python_cmd = self._resolve_python_command()
            cmd = [*python_cmd, "-u", str(self._script_path)]
            logger.info("Resolved cmd: %s", cmd)
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Runner: интерпретатор: {value}",
            ).format(value=python_cmd[0]))
            env = os.environ.copy()
            for key, value in params.items():
                env_key = f"AM_{key.upper()}"
                env[env_key] = str(value)
            logger.info(
                "Env params set: %s",
                {k: env.get(f"AM_{k.upper()}") for k in params.keys()},
            )
            env.pop("AM_CONTROL_FILE", None)
            env.pop("AM_ACTUATION_PREFLIGHT_PASSED", None)
            env["AM_GUI_OUTPUT_DIR"] = str(run_output.artifacts_dir)
            env["AM_PAUSED"] = "1" if self._paused else "0"
            env["AM_SPEED_FACTOR"] = str(self._speed_factor)
            root_str = str(ROOT_DIR)
            pythonpath = env.get("PYTHONPATH")
            if pythonpath:
                env["PYTHONPATH"] = root_str + os.pathsep + pythonpath
            else:
                env["PYTHONPATH"] = root_str
            env.setdefault("PYTHONIOENCODING", "utf-8")
            env.setdefault("PYTHONUNBUFFERED", "1")
            env.setdefault("PYTHONUTF8", "1")
            self._configure_ocr_runtime_environment(
                python_cmd,
                params,
                env,
            )
            logger.info("PYTHONPATH=%s", env.get("PYTHONPATH"))

            if not self._run_actuation_preflight(python_cmd, params, env):
                terminal_status = "stopped"
                self.log_message.emit(self.tr("Скрипт остановлен до запуска"))
                return

            if not self.is_running():
                terminal_status = "stopped"
                self.log_message.emit(self.tr("Скрипт остановлен до запуска"))
                return

            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Runner: создание control-файла",
            ))
            self._init_control_file()
            logger.info("Control file initialized: %s", self._control_path)
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Runner: control-файл: {control_path}",
            ).format(control_path=self._control_path))
            if self._control_path:
                env["AM_CONTROL_FILE"] = str(self._control_path)

            self.log_message.emit(
                QCoreApplication.translate("AutomationMessages", "Запуск: ") + " ".join(cmd) + f" (cwd={self._script_path.parent})"
            )
            logger.info("Popen cwd=%s", self._script_path.parent)

            process = self._spawn_managed_process(
                cmd,
                cwd=self._script_path.parent,
                env=env,
            )
            if process is None:
                terminal_status = "stopped"
                self.log_message.emit(self.tr("Скрипт остановлен до запуска"))
                return
            logger.info("Popen started pid=%s", process.pid)
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Runner: процесс запущен (pid={pid})",
            ).format(pid=process.pid))

            run_output.mark_running()
            self.state_changed.emit("running")

            while self._is_running and process.poll() is None:
                if process.stdout is None:
                    logger.error("Process stdout is None")
                    break
                line = process.stdout.readline()
                if not line:
                    continue
                self._handle_line(line.strip())

            if not self._is_running and process.poll() is None:
                self._terminate_process(timeout=5.0)

            remaining_output = ""
            if process.stdout:
                remaining_output = process.stdout.read() or ""
            if remaining_output:
                for raw_line in remaining_output.splitlines():
                    self._handle_line(raw_line.strip())

            if self._stop_requested or not self._is_running:
                terminal_status = "stopped"
                terminal_exit_code = process.returncode
                mode = self._stop_mode or "requested"
                self.log_message.emit(self.tr("Скрипт остановлен пользователем ({mode})").format(mode=mode))
                return

            exit_code = process.returncode
            terminal_exit_code = exit_code
            logger.info("Process exited code=%s", exit_code)
            if exit_code == 0:
                terminal_status = "succeeded"
                self.log_message.emit(self.tr("Скрипт завершён успешно"))
            else:
                terminal_status = "failed"
                self.log_message.emit(self.tr("Скрипт завершён с кодом {exit_code}").format(exit_code=exit_code))

        except RuntimeDependencyServiceError as e:
            payload = self._runtime_dependency_error_payload(e)
            self.runtime_dependency_error.emit(payload)
            self.log_message.emit(
                self.tr("Ошибка подготовки среды Python для скрипта: {error}").format(
                    error=payload["summary"]
                )
            )
            logger.error(
                "Runtime dependency launch error: %s\n%s",
                payload["summary"],
                payload["details"],
            )
        except Exception as e:
            self.log_message.emit(self.tr("Ошибка запуска скрипта: {error}").format(error=e))
            logger.exception("Runner exception")
        finally:
            process = self._process
            if process is not None and process.poll() is None:
                if not self._terminate_process(timeout=2.0):
                    terminal_status = "failed"
                    self.log_message.emit(QCoreApplication.translate(
                        "AutomationMessages",
                        "Не удалось завершить дочерние процессы",
                    ))
            output_finalized = self._finalize_run_output(
                status=terminal_status,
                exit_code=terminal_exit_code,
            )
            if not output_finalized:
                terminal_status = "failed"
                self.log_message.emit(QCoreApplication.translate(
                    "AutomationMessages",
                    "Не удалось финализировать диагностику запуска",
                ))
            self._set_not_running()
            terminal_state = {
                "succeeded": "finished",
                "stopped": "stopped",
            }.get(terminal_status, "error")
            self.state_changed.emit(terminal_state)
            self.finished.emit(terminal_status == "succeeded")
            logger.info("Runner._run_process: end")

    def _normalize_gui_event(
        self,
        data: Dict[str, Any],
    ) -> tuple[GuiRuntimeEventEnvelope, bool]:
        run_id = self.current_run_id
        with self._lock:
            session_id = self._active_gui_session_id
        if not run_id or not session_id:
            raise GuiRuntimeEventError("runner has no active GUI run identity")

        typed = all(
            key in data
            for key in (
                "version",
                "session_id",
                "run_id",
                "seq",
                "type",
                "payload",
            )
        )
        if typed:
            event = GuiRuntimeEventEnvelope.from_mapping(data)
            if event.session_id != session_id or event.run_id != run_id:
                raise GuiRuntimeEventError(
                    "event belongs to a stale GUI session or run"
                )
            if event.seq <= self._gui_event_sequence:
                raise GuiRuntimeEventError(
                    f"event seq {event.seq} is not newer than "
                    f"{self._gui_event_sequence}"
                )
            if event.seq != self._gui_event_sequence + 1:
                logger.warning(
                    "GUI event gap: expected=%s actual=%s run_id=%s",
                    self._gui_event_sequence + 1,
                    event.seq,
                    run_id,
                )
        else:
            event = GuiRuntimeEventEnvelope.from_legacy(
                data,
                session_id=session_id,
                run_id=run_id,
                seq=self._gui_event_sequence + 1,
            )
        self._gui_event_sequence = event.seq
        if self._accepted_gui_events >= MAX_ACCEPTED_GUI_EVENTS:
            raise GuiRuntimeEventError(
                f"GUI event limit {MAX_ACCEPTED_GUI_EVENTS} exceeded"
            )
        self._accepted_gui_events += 1
        return event, typed

    @staticmethod
    def _path_within(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
        except ValueError:
            return False
        return True

    def _resolve_event_image_path(
        self,
        value: Any,
        *,
        event_type: str,
        typed: bool,
    ) -> Optional[Path]:
        if not isinstance(value, str) or not value.strip():
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "GUI event не содержит путь к изображению",
            ))
            return None
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = self._script_path.parent / candidate
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Изображение недоступно: {candidate}: {exc}",
            ).format(candidate=candidate, exc=exc))
            return None
        if not typed:
            return resolved

        allowed_roots: list[Path] = []
        with self._lock:
            output = self._run_output
        if output is not None:
            allowed_roots.append(output.run_dir.resolve(strict=True))
        if event_type == "template":
            allowed_roots.append(self._script_path.parent.resolve(strict=True))
        if not any(self._path_within(resolved, root) for root in allowed_roots):
            self.log_message.emit(
                "GUI event image reference is outside allowed run/script roots: "
                f"{resolved}"
            )
            return None
        return resolved

    def _manifest_event_payload(
        self,
        payload: Dict[str, Any],
        *,
        resolved_path: Optional[Path] = None,
        artifact_kind: Optional[str] = None,
    ) -> Dict[str, Any]:
        manifest_payload = dict(payload)
        if resolved_path is None:
            return manifest_payload
        with self._lock:
            output = self._run_output
        try:
            output_root = (
                None if output is None else output.run_dir.resolve(strict=True)
            )
        except (OSError, RuntimeError):
            output_root = None
        if (
            output is not None
            and output_root is not None
            and self._path_within(
                resolved_path,
                output_root,
            )
        ):
            try:
                output.register_artifact(
                    resolved_path,
                    kind=artifact_kind or "gui_file",
                )
            except Exception:
                logger.exception("Failed to register GUI run artifact")
            manifest_payload.pop("path", None)
            manifest_payload["artifact_ref"] = resolved_path.relative_to(
                output_root
            ).as_posix()
            return manifest_payload
        try:
            script_root = self._script_path.parent.resolve(strict=True)
        except (OSError, RuntimeError):
            return manifest_payload
        if self._path_within(resolved_path, script_root):
            manifest_payload.pop("path", None)
            manifest_payload["script_file_ref"] = resolved_path.relative_to(
                script_root
            ).as_posix()
        return manifest_payload

    def _record_gui_event(
        self,
        event: GuiRuntimeEventEnvelope,
        payload: Dict[str, Any],
    ) -> None:
        with self._lock:
            output = self._run_output
        if output is None:
            return
        normalized = event.to_dict()
        normalized["payload"] = payload
        try:
            output.record_event(normalized)
        except Exception:
            logger.exception("Failed to record GUI runtime event")

    def _handle_line(self, line: str):
        if not line:
            return
        logger.debug("stdout: %s", line)
        with self._lock:
            output = self._run_output
        if output is not None:
            try:
                output.record_log(line)
            except Exception:
                logger.exception("Failed to append GUI run log")
        if line.startswith("EVT "):
            payload = line[4:].strip()
            try:
                data = json.loads(payload)
                if not isinstance(data, dict):
                    raise GuiRuntimeEventError("GUI event JSON must contain an object")
                event, typed = self._normalize_gui_event(data)
            except (json.JSONDecodeError, GuiRuntimeEventError) as exc:
                logger.warning("Bad EVT json: %s", payload)
                self.log_message.emit(QCoreApplication.translate(
                    "AutomationMessages",
                    "Отклонено GUI event: {exc}",
                ).format(exc=exc))
                return
            event_type = event.legacy_type
            data = dict(event.payload)
            if event_type == "screen":
                try:
                    left, top = data.get("origin") or (0, 0)
                    origin = (int(left), int(top))
                except (TypeError, ValueError) as exc:
                    self.log_message.emit(QCoreApplication.translate(
                        "AutomationMessages",
                        "Некорректный screen event: {exc}",
                    ).format(exc=exc))
                    return
                resolved = self._resolve_event_image_path(
                    data.get("path"),
                    event_type=event_type,
                    typed=typed,
                )
                if resolved is None:
                    return
                description = str(data.get("description", QCoreApplication.translate(
                    "AutomationMessages",
                    "Экран",
                )))
                image = self._load_image(str(resolved))
                if image is not None:
                    self._record_gui_event(
                        event,
                        self._manifest_event_payload(
                            data,
                            resolved_path=resolved,
                            artifact_kind="debug_screen",
                        ),
                    )
                    self.screen_updated.emit(image, description, origin)
            elif event_type == "template":
                resolved = self._resolve_event_image_path(
                    data.get("path"),
                    event_type=event_type,
                    typed=typed,
                )
                if resolved is None:
                    return
                description = str(data.get("description", QCoreApplication.translate(
                    "AutomationMessages",
                    "Шаблон",
                )))
                image = self._load_image(str(resolved))
                if image is not None:
                    self._record_gui_event(
                        event,
                        self._manifest_event_payload(
                            data,
                            resolved_path=resolved,
                            artifact_kind="template_preview",
                        ),
                    )
                    self.template_updated.emit(image, description)
            elif event_type == "match":
                try:
                    raw_confidence = data.get("confidence")
                    confidence = (
                        None if raw_confidence is None else float(raw_confidence)
                    )
                    x = int(data.get("x", 0))
                    y = int(data.get("y", 0))
                    w = int(data.get("w", 0))
                    h = int(data.get("h", 0))
                except (TypeError, ValueError) as exc:
                    self.log_message.emit(QCoreApplication.translate(
                        "AutomationMessages",
                        "Некорректный match event: {exc}",
                    ).format(exc=exc))
                    return
                if confidence is not None and (
                    not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0
                ):
                    self.log_message.emit(
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Некорректный match event: confidence вне [0, 1]",
                        )
                    )
                    return
                if w <= 0 or h <= 0:
                    self.log_message.emit(
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Некорректный match event: width/height должны быть "
                            "положительными",
                        )
                    )
                    return
                self._record_gui_event(event, data)
                self.match_detected.emit(confidence, x, y, w, h)
            elif event_type == "progress":
                try:
                    current = int(data.get("current", 0))
                    total = int(data.get("total", 0))
                except (TypeError, ValueError) as exc:
                    self.log_message.emit(QCoreApplication.translate(
                        "AutomationMessages",
                        "Некорректный progress event: {exc}",
                    ).format(exc=exc))
                    return
                if current < 0 or total < 0 or current > total:
                    self.log_message.emit(
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Некорректный progress event: invalid current/total",
                        )
                    )
                    return
                label = str(data.get("label", ""))
                self._record_gui_event(event, data)
                self.progress_changed.emit(current, total, label)
            elif event_type == "step":
                message = str(data.get("message", ""))
                self._record_gui_event(event, data)
                if message:
                    self.action_event.emit(message)
            elif event_type == "text_search":
                text = str(data.get("text", ""))
                description = str(data.get("description", QCoreApplication.translate(
                    "AutomationMessages",
                    "Поиск текста",
                )))
                self._record_gui_event(event, data)
                self.text_search_updated.emit(text, description)
            elif event_type == "source_status":
                state = str(data.get("state") or "").strip().lower()
                if state not in {"eof", "failed"}:
                    self.log_message.emit(
                        QCoreApplication.translate(
                            "AutomationMessages",
                            "Некорректный source_status event: state={state!r}",
                        ).format(state=state)
                    )
                    return
                self._record_gui_event(event, data)
                source_kind = str(data.get("source_kind") or "recorded")
                detail = str(data.get("detail") or state)
                self.log_message.emit(
                    f"Recorded source {source_kind}: {state}: {detail}"
                )
        else:
            self.log_message.emit(line)

    def _load_image(self, path: str | None) -> Optional[np.ndarray]:
        if not path:
            return None
        full_path = Path(path)
        if not full_path.is_absolute():
            full_path = self._script_path.parent / full_path
        if not full_path.exists():
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Изображение не найдено: {full_path}",
            ).format(full_path=full_path))
            logger.warning("Image not found: %s", full_path)
            return None
        try:
            data = np.fromfile(str(full_path), dtype=np.uint8)
            if data.size == 0:
                self.log_message.emit(QCoreApplication.translate(
                    "AutomationMessages",
                    "Пустой файл изображения: {full_path}",
                ).format(full_path=full_path))
                logger.error("Empty image file: %s", full_path)
                return None
            image = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if image is None or getattr(image, "size", 0) == 0:
                self.log_message.emit(
                    QCoreApplication.translate(
                        "AutomationMessages",
                        "Не удалось декодировать изображение: {full_path}",
                    ).format(full_path=full_path)
                )
                logger.error("Failed to decode image: %s", full_path)
                return None
            return image
        except Exception as e:
            self.log_message.emit(QCoreApplication.translate(
                "AutomationMessages",
                "Ошибка чтения изображения {full_path}: {e}",
            ).format(full_path=full_path, e=e))
            logger.exception("Failed to load image: %s", full_path)
            return None

    def _set_not_running(self):
        with self._lock:
            self._is_running = False
            if self._process is None or self._process.poll() is not None:
                self._process = None
        self._cleanup_control_file()
        logger.info("Runner set not running")

    def _init_control_file(self):
        with self._control_lock:
            with self._lock:
                output = self._run_output
            if output is None:
                raise RuntimeError("GUI run output is not initialized")
            self._control_path = output.run_dir / "control.json"
            self._control_revision = 0
            if not self._write_control_state():
                raise RuntimeError("cannot initialize GUI cooperative control file")

    def _write_control_state(self) -> bool:
        with self._control_lock:
            if not self._control_path:
                return False
            with self._lock:
                run_id = self._active_run_id
                session_id = self._active_gui_session_id
                stop_requested = self._stop_requested
            if not run_id or not session_id:
                return False
            self._control_revision += 1
            state = GuiInputControlState(
                run_id=run_id,
                session_id=session_id,
                revision=self._control_revision,
                stop_requested=bool(stop_requested),
                paused=bool(self._paused),
                speed_factor=float(self._speed_factor),
                updated_at_ns=time.monotonic_ns(),
            )
            tmp_path = Path(str(self._control_path) + ".tmp")
            try:
                tmp_path.write_text(
                    json.dumps(
                        state.to_dict(),
                        ensure_ascii=False,
                        allow_nan=False,
                    ),
                    encoding="utf-8",
                )
                tmp_path.replace(self._control_path)
                return True
            except Exception:
                logger.exception("Failed to write GUI cooperative control state")
                return False

    def _cleanup_control_file(self):
        with self._control_lock:
            if not self._control_path:
                return
            try:
                if self._control_path.exists():
                    self._control_path.unlink()
                temporary_path = Path(str(self._control_path) + ".tmp")
                if temporary_path.exists():
                    temporary_path.unlink()
            except Exception:
                logger.exception("Failed to clean up GUI cooperative control file")
            self._control_path = None
