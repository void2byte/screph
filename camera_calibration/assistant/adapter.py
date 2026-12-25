"""Camera tools delegate every effect to the currently attached owner."""
from __future__ import annotations

from copy import deepcopy
import re
from uuid import uuid4

from ai_agent.adapters.action_previews import ActionPreviews
from ai_agent.contracts import ActionResult, ActionStatus, ActionRiskLevel
from .research_jobs import CameraPublicResearchService

from .guidance import calibration_guidance
from .port import CameraCalibrationAgentPort, CameraAssistantError
from .specs import camera_action_specs, OPERATIONS


class CameraCalibrationAgentAdapter:
    key = competence = "camera_calibration"

    def __init__(self, port: CameraCalibrationAgentPort, *, parent=None, transport=None):
        self.port = port
        self.previews = ActionPreviews()
        self.research = CameraPublicResearchService(revision_provider=port.revision, transport=transport, parent=parent)
        self.facts, self._images, self._owned_jobs = [], {}, {}
        self._collections = set()
        self._sources = {}
        revision = port.revision()
        self._equipment_context = (revision[0], revision[2])

    def refresh_equipment_context(self):
        revision = self.port.revision()
        self.research.cancel_stale_context()
        context = (revision[0], revision[2])
        if context != self._equipment_context:
            self.facts.clear()
            self._images.clear()
            self._sources.clear()
            self._equipment_context = context
            return True
        return False

    def capture_turn_revision(self):
        self.refresh_equipment_context()
        return self.port.revision()

    def require_turn_revision(self, revision):
        try:
            self.port.require_revision(revision)
        except CameraAssistantError:
            # The shared turn guard can reject a status read before it reaches
            # research.status. Rejection must also drain the pending worker.
            self.cancel_research()
            raise

    def action_is_available(self, spec):
        try:
            self.port.require_active()
        except CameraAssistantError:
            return False
        operation = spec.kind.removeprefix("camera.")
        return operation not in OPERATIONS or operation in self.port.callbacks

    def _require_request(self, request):
        self.port.require_active()
        self.refresh_equipment_context()
        if request.context is None or request.context.subject_id != self.port.revision()[0]:
            raise CameraAssistantError("camera.session_changed")
        if request.kind.removeprefix("camera.") in (*OPERATIONS, "record_fact"):
            args = request.input_payload
            self.port.require_revision((args.get("session_id"), args.get("expected_revision"), args.get("source_key", "")))
            parameters = dict(args.get("parameters") or {})
            locks = dict(self.port.capture_context().get("locks") or {})
            def entries(values, prefix=""):
                for field, value in values.items():
                    key = prefix + field
                    yield key, value
                    if isinstance(value, dict):
                        yield from entries(value, key + ".")
            for key, value in entries(parameters):
                if key in locks:
                    locked = locks[key]
                    current = locked.get("value") if isinstance(locked, dict) else locked
                    if value != current:
                        raise CameraAssistantError("camera.manual_lock_conflict")

    def preview(self, request, spec):
        try:
            self._require_request(request)
            if not self.action_is_available(spec):
                raise CameraAssistantError("camera.operation_unavailable")
            if spec.risk_level == ActionRiskLevel.READ_ONLY:
                return self.apply(request, spec)
            token = self.previews.prepare(request)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                message="Camera owner proposal prepared.", preview_token=token,
                preview_payload={"operation": spec.kind, "arguments": deepcopy(dict(request.input_payload)),
                                 "locks": self.port.capture_context().get("locks", {})})
        except (ValueError, RuntimeError) as exc:
            return self._blocked(spec, exc)

    def apply(self, request, spec):
        try:
            self._require_request(request)
            if not self.action_is_available(spec):
                raise CameraAssistantError("camera.operation_unavailable")
            if spec.risk_level != ActionRiskLevel.READ_ONLY:
                self.previews.consume(request)
            operation, args = spec.kind.removeprefix("camera."), dict(request.input_payload)
            if operation == "inspect":
                output = self.port.capture_context()
                output["equipment_facts"] = deepcopy(self.facts)
            elif operation == "guidance":
                output = calibration_guidance(self.port.capture_context())
            elif operation in {"research_search", "research_read"}:
                output = self.research.start("search" if operation.endswith("search") else "read",
                                             args.get("query") or args.get("document_ref"))
            elif operation == "research_status":
                output = self.research.status(args["job_id"])
                document = output.get("output", {})
                if output.get("state") == "completed" and document.get("sha256"):
                    self._sources[document["sha256"]] = deepcopy(document)
            elif operation == "record_fact":
                output = self._record_fact(args["fact"])
            elif operation == "job_status":
                self.require_owned_job(args["job_id"])
                output = self.port.dispatch(operation, args)
            elif operation == "cancel_job":
                if not self.research.owns(args["job_id"]) and args["job_id"] not in self._owned_jobs:
                    raise CameraAssistantError("camera.job_not_owned")
                self.cancel_owned_job(args["job_id"])
                output = {"job_id": args["job_id"], "state": "cancel_requested"}
            else:
                output = self.port.dispatch(operation, args)
                if output.get("job_id") and (output.get("state") == "pending" or output.get("collection") == "started"):
                    self._owned_jobs[str(output["job_id"])] = self.port.revision()
                    if output.get("collection") == "started":
                        self._collections.add(str(output["job_id"]))
            # The owner controls qualification and validation. The adapter never
            # derives a passed status from RMS, model confidence or job launch.
            self.port.require_active()
            return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                message="Camera owner response.", output_payload=output)
        except (ValueError, RuntimeError, KeyError) as exc:
            return self._blocked(spec, exc)

    def _record_fact(self, fact):
        fact = deepcopy(dict(fact))
        allowed = {"field", "value", "unit", "origin", "variant", "source_sha256", "url", "locator", "excerpt", "limitations"}
        if set(fact) - allowed or not isinstance(fact.get("field"), str) or len(str(fact)) > 6000 or len(self.facts) >= 64:
            raise CameraAssistantError("camera.invalid_equipment_fact")
        if fact.get("field") in {"K", "D", "qualification", "score", "validation"}:
            raise CameraAssistantError("camera.fact_is_not_calibration")
        origin = fact.get("origin")
        if origin not in {"manufacturer_document", "user_observation", "estimate", "unknown"}:
            raise CameraAssistantError("camera.fact_origin_invalid")
        if origin == "manufacturer_document":
            source = self._sources.get(fact.get("source_sha256"))
            excerpt = fact.get("excerpt", "")
            if (source is None or fact.get("url") != source["url"] or not isinstance(excerpt, str)
                    or not excerpt or excerpt not in source["text"] or not fact.get("locator")):
                raise CameraAssistantError("camera.fact_source_unverified")
            locator = fact["locator"]
            if source.get("media_type") == "application/pdf":
                page = re.fullmatch(r"pdf:page:([1-9]|1[0-2])", locator) if isinstance(locator, str) else None
                marker = "[page " + page[1] + "]\n" if page else ""
                if not marker or marker not in source["text"] or excerpt not in source["text"].split(marker, 1)[1].split("\n[page ", 1)[0]:
                    raise CameraAssistantError("camera.fact_source_unverified")
            elif locator != source.get("locator"):
                raise CameraAssistantError("camera.fact_source_unverified")
            fact["interpretation_status"] = "requires_review"
            fact["manufacturer_identity_status"] = "not_confirmed_by_transport"
        if origin == "unknown":
            fact["value"] = None
        # Unknown suffix/lens never inherits a body or another variant's value.
        fact.setdefault("variant", "unknown")
        fact["fact_id"] = uuid4().hex
        self.facts.append(fact)
        return {"fact": deepcopy(fact), "calibration_created": False}

    def register_image(self, image):
        self.refresh_equipment_context()
        self._images.clear()
        revision = self.port.revision()
        self._images[image.image_id] = (image.reference()["sha256"], (revision[0], revision[2]))
        return image

    def require_current_image(self, image):
        self.port.require_active()
        registered = self._images.get(image.image_id)
        revision = self.port.revision()
        if registered is None or registered != (image.reference()["sha256"], (revision[0], revision[2])):
            raise CameraAssistantError("camera.equipment_image_stale")

    def discard_preview_token(self, token):
        self.previews.discard(token)

    def cancel_owned_job(self, job_id):
        if self.research.owns(job_id):
            self.research.cancel(job_id)
        elif job_id in self._owned_jobs:
            self.port.dispatch("cancel_job", {"job_id": job_id})

    def require_owned_job(self, job_id):
        if job_id not in self._owned_jobs:
            raise CameraAssistantError("camera.job_not_owned")
        revision = self.port.revision()
        owned = self._owned_jobs[job_id]
        if (revision[0], revision[2]) != (owned[0], owned[2]):
            raise CameraAssistantError("camera.context_stale")

    def cancel_research(self):
        self.research.cancel()

    def cancel_owned_collections(self):
        for job_id in tuple(self._collections):
            self.cancel_owned_job(job_id)
        self._collections.clear()

    @staticmethod
    def _blocked(spec, exc):
        # The owner refuses with a stable code; other text can contain local paths.
        code = str(exc) if isinstance(exc, CameraAssistantError) or str(exc).startswith(("camera.", "research.")) else "camera.action_failed"
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code,
                                    message="Camera operation blocked; inspect current owner state.")


def install_camera_agent(runtime, port, *, parent=None, transport=None, adapter=None):
    adapter = adapter or CameraCalibrationAgentAdapter(port, parent=parent, transport=transport)
    for spec in camera_action_specs():
        if runtime.action_router.registry.get(spec.kind) is None:
            runtime.action_router.registry.register(spec)
    runtime.action_router.adapters[adapter.key] = adapter
    return adapter
