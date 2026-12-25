"""Opaque Agent jobs over the Sequence replay publication owner."""

from collections import OrderedDict
import secrets


class CVSequenceReplayActions:
    def __init__(self, sequence):
        self.sequence = sequence
        self._controller = None
        self._jobs = OrderedDict()

    def validate(self, inputs, current):
        status = self.sequence._status(inputs["job_id"], current)
        if status["state"] != "completed":
            raise ValueError("agent.sequence.replay_run_not_completed")
        query = self.sequence.panel.temporal_run_query_service
        config = query.get_run_config(status["runtime_run_id"])
        if not config.get("execution_recipe", {}).get("source", {}).get("source_catalog"):
            raise ValueError("agent.sequence.replay_source_catalog_missing")
        return status

    def start(self, inputs, current):
        status = self.validate(inputs, current)
        workspace, video, _source = self.sequence._owners()
        if self._controller is None:
            from screen_selector.cv.sequences.application.replay_program import SequenceReplayProgramController
            self._controller = SequenceReplayProgramController(video,
                current_revision=self._current_revision)
            video.shutdown_requested.connect(self._controller.shutdown)
            self._controller.published.connect(self._present_program)
        owner_job = self._controller.start(status["runtime_run_id"],
            store_root=video.controller.run_service.store_root, revision=current["revision"])
        opaque_id = secrets.token_hex(16)
        self._jobs[opaque_id] = {"owner_job": owner_job, "workspace": workspace,
                                "revision": current["revision"], "source_identity": current["source_identity"]}
        while len(self._jobs) > 16:
            self._jobs.popitem(last=False)
        return {"job_id": opaque_id, "state": "running", "original_run_id": status["runtime_run_id"]}

    def status(self, job_id, current):
        job = self._jobs.get(job_id)
        if job is None:
            raise ValueError("agent.sequence.replay_job_not_owned")
        workspace, _video, _source = self.sequence._owners()
        if workspace is not job["workspace"] or current["revision"] != job["revision"]:
            self.cancel(job_id)
            return {"job_id": job_id, "state": "stale"}
        result = self._controller.status(job["owner_job"])
        output = {"job_id": job_id, "state": result["state"], "original_run_id": result["original_run_id"]}
        if "error_code" in result:
            output["error_code"] = result["error_code"]
        if result["state"] == "completed":
            # Host paths are retained by the owner, never accepted from the model.
            receipt = {key: value for key, value in result["receipt"].items()
                       if key not in {"manifest_path", "program_path"}}
            output["artifact"] = receipt
            output["working_copy_ready"] = True
            output["execution_rule"] = "The program calls automation_runtime.replay_project_cv_sequence with the exact frozen recipe and source objects. Preparation is not execution or Code-agent completion."
        return output

    def cancel(self, job_id):
        job = self._jobs.get(job_id)
        return bool(job and self._controller and self._controller.cancel(job["owner_job"]))

    def _current_revision(self):
        try:
            return self.sequence.snapshot()[1]["revision"]
        except (ValueError, RuntimeError, LookupError):
            return ""

    def _present_program(self, owner_job):
        try:
            opaque = next(key for key, job in self._jobs.items() if job["owner_job"] == owner_job)
            workspace, _video, _source = self.sequence._owners()
            def require_current():
                if self.status(opaque, self.sequence.snapshot()[1])["state"] != "completed":
                    raise ValueError("agent.sequence.replay_program_stale")
                return True
            require_current()
            workspace.present_replay_program_action(
                open_program=lambda: self._controller.open_working_program(owner_job,
                    settings_manager=getattr(self.sequence.panel.mw, "settings_manager", None)),
                require_current=require_current)
        except (ValueError, RuntimeError, LookupError, StopIteration):
            return
