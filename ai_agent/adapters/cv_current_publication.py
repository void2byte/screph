"""Read/adopt a final UI CV publication without executing or republishing CV."""
from __future__ import annotations

import hashlib
import secrets

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionRiskLevel, ActionSpec
from .cv_workflow import _Run, _frame_evidence
from screen_selector.cv.panel.current_publication import CVCurrentPublicationPort


CURRENT_PUBLICATION_KINDS = frozenset({
    "cv.inspect_current_publication", "cv.adopt_current_publication",
})


def cv_current_publication_specs():
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    adopt = {"type": "object", "additionalProperties": False,
             "required": ["publication_id"], "properties": {
                 "publication_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}}
    return tuple(ActionSpec(
        kind=kind, competence="cv", adapter_key="cv", title=title,
        summary=QCoreApplication.translate("AgentCVPublication",
            "Read a successful current CV owner publication, including results started manually in the UI. "
            "Inspect before adopting the returned publication_id. Adoption creates a transient read handle, "
            "not a CV run, saved result, image consent, markup approval or cancellation grant. "
            "Use the adopted job_id with cv.read_run_result and, with approved source pixels, "
            "cv.inspect_run_image. Canvas apply retains its separate preview and source guards."),
        input_schema=schema, risk_level=ActionRiskLevel.READ_ONLY, permission_required=False,
    ) for kind, title, schema in (
        ("cv.inspect_current_publication", QCoreApplication.translate(
            "AgentCVPublication", "Inspect the current final CV publication"), empty),
        ("cv.adopt_current_publication", QCoreApplication.translate(
            "AgentCVPublication", "Adopt an inspected CV publication for reading"), adopt),
    ))


class CVCurrentPublicationActions:
    def __init__(self, panel, workflow):
        self.panel = panel
        self.workflow = workflow
        self._port = None

    @property
    def port(self):
        if self._port is None:
            self._port = CVCurrentPublicationPort(self.panel)
        return self._port

    def dispatch(self, request, spec, status):
        try:
            if spec.kind == "cv.inspect_current_publication":
                handle = self.port.inspect()
                payload = self._describe(handle)
            else:
                handle = self.port.require_current(str(request.input_payload.get("publication_id") or ""))
                payload = self._describe(handle)
                # Capture the ordinary workflow revision too: existing apply/image
                # paths must retain all source, recipe and Canvas guards.
                snapshot = self.workflow._snapshot()
                if snapshot["input_token"] != handle.worker.request.roi_input_token():
                    raise ValueError("cv_publication_input_differs_from_current_workflow")
                self.port.require_current(handle.publication_id)
                # Idempotent adoption never evicts live Agent-owned work.
                job_id = next((key for key, run in self.workflow._runs.items()
                               if getattr(run, "adopted_publication_id", None) == handle.publication_id), None)
                if job_id is None:
                    if len(self.workflow._runs) >= 24:
                        retired = next((key for key, run in self.workflow._runs.items()
                                        if run.state != "running"), None)
                        if retired is None:
                            raise ValueError("cv_publication_read_handle_limit")
                        self.workflow._runs.pop(retired)
                    job_id = secrets.token_hex(16)
                    run = _Run(handle.worker.request, dict(snapshot["input_token"]), snapshot["revision"],
                               state="completed", runtime_job_id=handle.publication.run_id,
                               frame_owner=handle.worker.frame, result=payload["result"])
                    # No worker/listener is created, and completed handles cannot
                    # cancel the UI execution that produced this publication.
                    run.adopted_publication_id = handle.publication_id
                    run.publication_guard = lambda: self.port.require_current(handle.publication_id)
                    self.workflow._runs[job_id] = run
                payload = {**payload, "job_id": job_id, "state": "completed", "adopted": True,
                           "execution_started": False, "cancellation_authority": False}
            return self.workflow._read(spec, payload)
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return self.workflow._blocked(spec, "agent.cv.current_publication_unavailable", str(exc))

    def _describe(self, handle):
        request, frame = handle.worker.request, handle.worker.frame
        publication = handle.publication
        lineage = request.execution_recipe().lineage
        result = _frame_evidence(frame, request)
        payload = {
            "publication_id": handle.publication_id, "runtime_job_id": publication.run_id,
            "publication_kind": publication.run_kind, "runtime": publication.runtime,
            "project_id": publication.project_id, "project_generation": publication.project_generation,
            "recipe_hash": publication.recipe_digest, "context_digest": publication.context_digest,
            "owner_id": request.owner_id, "method_id": request.mode, "ui_mode": request.ui_mode,
            "parameter_revision": handle.observation.parameter_revision,
            "source_revision": lineage.source_revision,
            "source_identity_sha256": hashlib.sha256(lineage.canonical_source_ref.encode("utf-8")).hexdigest(),
            "result": result, "pixels_included": False, "human_review": "not_inferred",
        }
        # Fail closed if publication/source/editor changes while evidence is read.
        self.port.require_current(handle.publication_id)
        return payload
