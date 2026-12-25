"""Cancellable publication of exact offline replay programs off the GUI thread."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from project_core.storage import ArtifactStore
from screen_selector.capture.application.frozen_source_catalog import FrozenSourceError
from runtime.qt_jobs import JobErrorCode, JobStatus, QtJobController
from ui_common.application_shutdown import application_shutdown_barrier
from screen_selector.cv.result_store.temporal_store import TemporalRunQueryService
from screen_selector.cv.temporal.replay import WORKING_PROGRAM_BYTES, prepare_temporal_replay, read_temporal_replay_files


class SequenceReplayProgramController(QObject):
    published = Signal(str)
    def __init__(self, parent, *, current_revision):
        super().__init__(parent)
        self._jobs = QtJobController(self, current_context_revision=current_revision)
        self._jobs.finished.connect(self._finished)
        self._records = OrderedDict()
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        if self._jobs.is_running:
            return [self.tr("Подготовка программы повторного запуска CV будет отменена; готовая программа не будет опубликована.")]
        return []

    def start(self, run_id: str, *, store_root: Path, revision: str) -> str:
        root = Path(store_root)
        # Capture only immutable paths/identity; the worker never reads widgets.
        def execute(request, token):
            token.checkpoint()
            try:
                receipt = prepare_temporal_replay(TemporalRunQueryService(root), run_id,
                    source_store_root=root, artifact_store=ArtifactStore(root / "replay_programs"),
                    cancellation=token, deadline=request.deadline_monotonic)
                files = read_temporal_replay_files(receipt.manifest_path, expected_digest=receipt.artifact_digest,
                    cancellation=token, deadline=request.deadline_monotonic)
                from screen_selector.cv.code_export.materialization import materialize_code_files
                # A distinct root per owned job preserves all edited prior copies.
                working_root = root / "replay_working" / receipt.artifact_digest / request.job_id
                working_files = {"recipe/" + ref: data for ref, data in files.items()}
                working_files["program.py"] = WORKING_PROGRAM_BYTES
                working = materialize_code_files(working_files, working_root,
                    "sequence-replay:" + receipt.artifact_digest, publish_last=("recipe/manifest.json",))
            except FrozenSourceError:
                # Map the real owner cancellation/deadline to its Qt terminal
                # state without converting integrity failures into cancellation.
                token.checkpoint()
                raise
            token.checkpoint()
            return {"receipt": receipt.to_dict(), "working_copy": working}

        request = self._jobs.start("sequence.prepare_replay_program", execute,
                                   context_revision=revision, timeout_seconds=180)
        self._records[request.job_id] = {"state": "running", "original_run_id": run_id}
        while len(self._records) > 16:
            self._records.popitem(last=False)
        return request.job_id

    def status(self, job_id):
        if job_id not in self._records:
            raise LookupError("sequence_replay_job_not_owned")
        return dict(self._records[job_id])

    def cancel(self, job_id):
        request = self._jobs.active_request
        if request is None or request.job_id != job_id:
            return False
        return self._jobs.cancel("Sequence replay program preparation cancelled.")

    def shutdown(self):
        self._jobs.shutdown()
        # A stopped job no longer delivers its result, so its record ends here.
        for record in self._records.values():
            if record["state"] == "running":
                record.update(state=JobStatus.CANCELLED.value, error_code=JobErrorCode.CANCELLED.value)

    def open_working_program(self, job_id, *, settings_manager=None):
        record = self.status(job_id)
        if record["state"] != "completed":
            raise ValueError("sequence_replay_program_not_ready")
        working = record["working_copy"]
        from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
        return open_codegen_workspace_file(working["workspace_root"], working["paths"]["program.py"],
                                           settings_manager=settings_manager)

    def _finished(self, result):
        record = self._records.get(result.request.job_id)
        if record is None:
            return
        if result.status is JobStatus.SUCCEEDED:
            record.update(state="completed", receipt=dict(result.value["receipt"]),
                          working_copy=dict(result.value["working_copy"]))
            self.published.emit(result.request.job_id)
        else:
            record.update(state=result.status.value, error_code=(result.error.code.value if result.error else "unknown"))
