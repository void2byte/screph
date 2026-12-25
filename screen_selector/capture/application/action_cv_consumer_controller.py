"""Background launch point for Action CV consumer processing."""

from __future__ import annotations

import logging
import time
import uuid
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal, Qt
from shiboken6 import isValid
from ui_common.shutdown_thread import ShutdownThread

from screen_selector.cv.action_consumer import (
    ActionCvConsumerRunConfig,
    run_action_cv_consumer_session,
)

logger = logging.getLogger(__name__)


class ActionCvConsumerWorker(QThread):
    progress = Signal(object)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        session_dir: str,
        config: ActionCvConsumerRunConfig,
        settings_manager=None,
        frame_provider=None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session_dir = session_dir
        self._config = config
        self._settings_manager = settings_manager
        self._frame_provider = frame_provider
        self._cancel_requested = False
        self._started_mono = 0.0
        self._last_progress_event = ""
        self.outcome: dict = {}

    def cancel(self) -> None:
        self._cancel_requested = True
        self.requestInterruption()

    def _is_cancel_requested(self) -> bool:
        return bool(self._cancel_requested or self.isInterruptionRequested())

    def run(self) -> None:
        self._started_mono = time.monotonic()
        logger.info(
            "Action CV consumer worker run entered: session_dir=%s config=%s frame_provider=%s",
            self._session_dir,
            _config_log_payload(self._config),
            type(self._frame_provider).__name__ if self._frame_provider is not None else "",
        )
        try:
            result = run_action_cv_consumer_session(
                self._session_dir,
                config=self._config,
                settings_manager=self._settings_manager,
                frame_provider=self._frame_provider,
                cancel_requested=self._is_cancel_requested,
                progress_callback=self.progress.emit,
            )
            logger.info(
                "Action CV consumer worker run completed: session_dir=%s elapsed_ms=%s stats=%s",
                self._session_dir,
                int((time.monotonic() - self._started_mono) * 1000),
                result.stats,
            )
            payload = result.to_dict()
            self.outcome = {"state": "completed", "result": payload, "error_code": "", "message": ""}
            if self._is_cancel_requested():
                self.outcome = {"state": "cancelled", "result": {},
                                "error_code": "capture.action_cv_cancelled", "message": ""}
            else:
                self.completed.emit(payload)
        except Exception as exc:
            logger.exception("Action CV consumer run failed")
            self.outcome = {"state": "cancelled" if self._is_cancel_requested() else "failed",
                            "result": {}, "error_code": "capture.action_cv_cancelled" if self._is_cancel_requested()
                            else "capture.action_cv_failed", "message": str(exc)}
            if not self._is_cancel_requested():
                self.failed.emit(str(exc))

    def active_summary(self) -> dict:
        return {
            "session_dir": self._session_dir,
            "is_running": self.isRunning(),
            "elapsed_ms": (
                int((time.monotonic() - self._started_mono) * 1000)
                if self._started_mono
                else 0
            ),
            "last_progress_event": self._last_progress_event,
            "cancel_requested": self._cancel_requested,
            "config": _config_log_payload(self._config),
        }

    def note_progress(self, payload: object) -> None:
        if isinstance(payload, dict):
            self._last_progress_event = str(payload.get("event") or "")


class ActionCvConsumerController(QObject):
    started = Signal(str)
    running_changed = Signal(bool)
    progress = Signal(object)
    finished = Signal(object)
    error_occurred = Signal(str)

    def __init__(self, parent: QObject | None = None, *, source_revision_reader=None) -> None:
        super().__init__(parent)
        self._worker: Optional[ActionCvConsumerWorker] = None
        self._closed = False
        self._retained_worker: ShutdownThread | None = None
        self._operations = OrderedDict()
        self._active_operation_id = ""
        self._source_revision_reader = source_revision_reader

    @property
    def is_running(self) -> bool:
        return self._worker is not None

    def start(
        self,
        session_dir: str | Path,
        *,
        config: ActionCvConsumerRunConfig,
        settings_manager=None,
        frame_provider=None,
    ) -> bool:
        try:
            self.start_operation(session_dir, config=config, settings_manager=settings_manager,
                                 frame_provider=frame_provider)
        except (ValueError, RuntimeError):
            logger.exception("Action CV consumer start rejected")
            return False
        return True

    def start_operation(self, session_dir: str | Path, *, config: ActionCvConsumerRunConfig,
                        settings_manager=None, frame_provider=None) -> dict:
        if not isValid(self) or self._closed:
            raise RuntimeError("capture.action_cv_owner_unavailable")
        if self.is_running:
            logger.warning(
                "Action CV consumer start rejected because worker is already running: active=%s requested_session_dir=%s requested_config=%s",
                self._worker.active_summary() if self._worker is not None else {},
                str(Path(session_dir)),
                _config_log_payload(config),
            )
            self.error_occurred.emit(self.tr("CV-разметка действий уже выполняется"))
            raise RuntimeError("capture.action_cv_busy")

        source_revision = (deepcopy(self._source_revision_reader())
                           if self._source_revision_reader is not None else None)

        resolved_session_dir = str(Path(session_dir))
        logger.info(
            "Action CV consumer worker starting: session_dir=%s config=%s frame_provider=%s",
            resolved_session_dir,
            _config_log_payload(config),
            type(frame_provider).__name__ if frame_provider is not None else "",
        )
        worker = ActionCvConsumerWorker(
            resolved_session_dir,
            config,
            settings_manager=settings_manager,
            frame_provider=frame_provider,
        )
        identity = str(uuid.uuid4())
        self._operations[identity] = {
            "job_id": identity, "state": "pending", "recording_dir": resolved_session_dir,
            "request_accepted": True, "execution_verified": False, "terminal": False,
            "cleanup_complete": False, "source_current": True, "source_revision": source_revision,
            "partial_artifacts_possible": True,
            "result": {}, "error_code": "", "message": ""}
        while len(self._operations) > 64:
            self._operations.popitem(last=False)
        self._active_operation_id = identity
        worker.started.connect(lambda: self.started.emit(resolved_session_dir)
                               if self._may_publish(worker) else None, Qt.ConnectionType.QueuedConnection)
        worker.progress.connect(lambda payload: self._on_worker_progress(worker, payload), Qt.ConnectionType.QueuedConnection)
        self._worker = worker
        retained = ShutdownThread(worker, request_stop=worker.cancel, owner=self)
        retained.finished.connect(lambda: self._clear_worker(worker))
        self._retained_worker = retained
        self.running_changed.emit(True)
        try:
            worker.start()
        except Exception as exc:
            worker.cancel()
            if not worker.isRunning():
                worker.outcome = {"state": "failed", "result": {},
                                  "error_code": "capture.action_cv_start_failed", "message": str(exc)}
            retained.release()
        return self.operation_status(identity)

    def _require_operation(self, job_id):
        if not isValid(self):
            raise RuntimeError("capture.action_cv_owner_unavailable")
        if job_id not in self._operations:
            raise ValueError("capture.action_cv_operation_unknown")
        return self._operations[job_id]

    def _source_is_current(self, record):
        if self._source_revision_reader is None:
            return True
        try:
            return record["source_revision"] == self._source_revision_reader()
        except Exception:
            return False

    def operation_status(self, job_id: str) -> dict:
        record = self._require_operation(job_id)
        current = self._source_is_current(record)
        if not record["terminal"] and not current:
            record["source_current"] = False
            record["error_code"] = "capture.action_cv_source_changed"
            self.cancel_operation(job_id)
        observation = deepcopy(record)
        observation["source_current"] = current
        if not current:
            observation["context_error_code"] = "capture.action_cv_source_changed"
        return observation

    def cancel_operation(self, job_id: str) -> dict:
        record = self._require_operation(job_id)
        if not record["terminal"]:
            if self._active_operation_id != job_id or self._worker is None:
                raise RuntimeError("capture.action_cv_operation_not_active")
            record["state"] = "cancelling"
            self._worker.cancel()
        return deepcopy(record)

    def _may_publish(self, worker):
        if not isValid(self) or self._closed or self._worker is not worker:
            return False
        record = self.operation_status(self._active_operation_id)
        return record["source_current"] and record["state"] != "cancelling"

    def cancel(self) -> bool:
        worker = self._worker
        if worker is None:
            logger.info("Action CV consumer cancel skipped: no active worker")
            return False
        logger.info("Action CV consumer cancel requested: active=%s", worker.active_summary())
        self.cancel_operation(self._active_operation_id)
        return True

    def cleanup(self) -> None:
        self._closed = True
        if self._active_operation_id and self._worker is not None:
            self.cancel_operation(self._active_operation_id)
        retained = self._retained_worker
        if retained is not None and isValid(retained):
            retained.release()

    def _on_worker_progress(self, worker: ActionCvConsumerWorker, payload: object) -> None:
        if not self._may_publish(worker):
            return
        worker.note_progress(payload)
        logger.info("Action CV consumer worker progress: %s", _progress_log_payload(payload))
        self.progress.emit(payload)

    def _clear_worker(self, worker: ActionCvConsumerWorker) -> None:
        if not isValid(self):
            return
        if self._worker is worker:
            logger.info("Action CV consumer worker cleared: %s", worker.active_summary())
            record = self._operations[self._active_operation_id]
            current = self._source_is_current(record)
            cancelled = record["state"] == "cancelling" or not current or self._closed
            outcome = worker.outcome or {"state": "failed", "result": {},
                "error_code": "capture.action_cv_receipt_missing", "message": ""}
            record.update(outcome)
            if cancelled:
                record.update(state="cancelled", result={}, error_code=("capture.action_cv_source_changed"
                              if not current else "capture.action_cv_cancelled"))
            record.update(terminal=True, cleanup_complete=True, source_current=current,
                          execution_verified=record["state"] == "completed",
                          partial_artifacts_possible=record["state"] != "completed")
            self._worker = None
            self._retained_worker = None
            self._active_operation_id = ""
            if not self._closed:
                self.running_changed.emit(False)
                if self._worker is not None or not self._source_is_current(record):
                    return
                if record["state"] == "completed":
                    self.finished.emit(deepcopy(record["result"]))
                elif record["state"] == "failed":
                    self.error_occurred.emit(record["message"])


def _config_log_payload(config: ActionCvConsumerRunConfig) -> dict:
    return {
        "overwrite_input": bool(config.overwrite_input),
        "build_llm_requests": bool(config.build_llm_requests),
        "run_llm_planning": bool(config.run_llm_planning),
        "execute_llm_plans": bool(config.execute_llm_plans),
        "cache_llm_responses_on_disk": bool(config.cache_llm_responses_on_disk),
        "method_catalog_profile": config.method_catalog_profile,
        "image_privacy_mode": config.image_privacy_mode,
        "max_images_per_action": config.max_images_per_action,
        "llm_response_contract": config.llm_response_contract,
        "descriptor_detail_level": config.descriptor_detail_level,
        "include_future_search_recommendation": (
            config.include_future_search_recommendation
        ),
        "include_alternative_methods": config.include_alternative_methods,
        "require_review_default": config.require_review_default,
        "roi_hint_size_px": config.roi_hint_size_px,
        "redaction_padding_px": config.redaction_padding_px,
        "llm_queue_retry_count": config.llm_queue_retry_count,
        "action_ids": list(config.action_ids),
    }


def _progress_log_payload(payload: object) -> dict:
    if not isinstance(payload, dict):
        return {"type": type(payload).__name__}
    keys = (
        "event",
        "session_dir",
        "action_id",
        "action_index",
        "actions_done",
        "actions_total",
        "source_actions_total",
        "requests_total",
        "plans_total",
        "runs_total",
        "candidates_total",
        "status",
        "response_path",
    )
    return {key: payload.get(key) for key in keys if key in payload}
