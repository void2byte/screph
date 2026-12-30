"""Agent orchestration over authoritative Sequence/Capture/CV command ports."""

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
import hashlib
import json
import math
import secrets
from jsonschema.exceptions import ValidationError

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus
from .cv_payloads import canonical_json
from .cv_sequence_images import (MAX_SEQUENCE_IMAGES, MAX_SEQUENCE_IMAGE_EDGE, MAX_SEQUENCE_IMAGE_PIXELS,
                                prepare_sequence_images, require_current_sequence_image, source_identity)
from .cv_sequence_schemas import SEQUENCE_MUTATIONS, SEQUENCE_PREFIX, sequence_specs


@dataclass
class _SequenceRun:
    owner: object
    run_id: str
    request: object
    source_identity: dict
    cancelled: bool = False


class CVSequenceActions:
    def __init__(self, panel, previews, workflow):
        self.panel, self.previews, self.workflow = panel, previews, workflow
        self._runs = OrderedDict()
        self._prepared_runs = OrderedDict()
        self._images = OrderedDict()
        from .cv_sequence_replay import CVSequenceReplayActions
        self.replay = CVSequenceReplayActions(self)
        from .cv_sequence_source_verification import CVSequenceSourceVerification
        self.source_verification = CVSequenceSourceVerification(self)

    def _owners(self):
        window = getattr(self.panel, "mw", None)
        workspace = getattr(window, "sequence_workspace", None)
        video = getattr(self.panel, "video_cv_workspace", None)
        source = getattr(window, "capture_temporal_source_service", None)
        if workspace is None or video is None or source is None:
            raise ValueError("agent.sequence.owner_unavailable")
        return workspace, video, source

    def snapshot(self):
        workspace, video, _source = self._owners()
        snapshot = workspace.command_snapshot()
        state = video.sequence_authoring_state
        identity = {"context": snapshot.context.to_dict(), "profile": snapshot.selected_profile_id,
                    "provider": snapshot.selected_provider_id, "run": snapshot.selected_run_id,
                    "selection_revision": snapshot.selection.revision if snapshot.selection else 0,
                    "configuration": video.sequence_configuration(),
                    "recipe_digest": state.recipe_digest if state else "",
                    "baseline": _plain(snapshot.baseline_ref),
                    "library_digest": snapshot.experiment_library.content_hash if snapshot.experiment_library else "",
                    "comparison": _plain(snapshot.comparison),
                    "sample_comparison": _plain(snapshot.sample_comparison)}
        assets = self.source_verification.inspect(snapshot.context)
        identity.update(assets)
        revision = hashlib.sha256(canonical_json(_plain(identity)).encode()).hexdigest()
        context_port = getattr(getattr(self.panel, "mw", None), "sequence_agent_context_adapter", None)
        sequence_context = context_port.build_snapshot().to_dict() if context_port is not None else {}
        return snapshot, {
            "revision": revision, "source_identity": source_identity(snapshot.context),
            "scope": snapshot.context.scope.to_dict() if snapshot.context.scope else None,
            "source_frame_count": snapshot.context.source_frame_count,
            **assets,
            "provider_id": snapshot.selected_provider_id, "profile_id": snapshot.selected_profile_id,
            "configuration": video.sequence_configuration(),
            "recipe_digest": state.recipe_digest if state else "",
            "capability_plan": dict(state.capability_plan) if state else {},
            "sequence_context": sequence_context,
            "runs": [{"run_id": row.run_id, "status": row.status, "stale": row.stale,
                      "requested_count": row.requested_count, "visited_count": row.visited_count}
                     for row in snapshot.runs[:16]],
            "runs_truncated": len(snapshot.runs) > 16,
            "selected_run_id": snapshot.selected_run_id,
            "baseline": _plain(snapshot.baseline_ref),
            "experiment_library_digest": snapshot.experiment_library.content_hash if snapshot.experiment_library else "",
            "attached_frames": [image.reference() for image in self._images.values()
                                if all(image.source.get(key) == value for key, value in source_identity(snapshot.context).items())],
            "image_rule": "Only image IDs explicitly attached and consented in this turn may be inspected or used as a seed. "
                          "preview_size may differ; all seed boxes use source_size coordinates.",
        }

    def prepare_images(self):
        snapshot, _state = self.snapshot()
        _workspace, _video, source = self._owners()
        return prepare_sequence_images(snapshot.context, source)

    def accept_images(self, images):
        images = tuple(images)
        if (not 1 <= len(images) <= MAX_SEQUENCE_IMAGES or len({image.image_id for image in images}) != len(images)
                or any(max(image.width, image.height) > MAX_SEQUENCE_IMAGE_EDGE for image in images)
                or sum(image.width * image.height for image in images) > MAX_SEQUENCE_IMAGE_PIXELS):
            raise ValueError("agent.sequence.image_budget_exceeded")
        for image in images:
            self.require_current_image(image)
        for image in images:
            self._images[image.image_id] = image
        while len(self._images) > 9:
            self._images.popitem(last=False)
        return images

    def require_current_image(self, image):
        workspace, _video, source = self._owners()
        snapshot = workspace.command_snapshot()
        require_current_sequence_image(image, snapshot.context, source)

    def inspect_image(self, image_id):
        image = self._images.get(image_id)
        if image is None:
            raise ValueError("agent.sequence.image_unavailable")
        self.require_current_image(image)
        return image

    def graph_seed_metadata(self, arguments, *, patch=False):
        """Provenance comes from the approved image owner, never model metadata."""
        metadata = {}
        for index, node in enumerate(arguments.get("operations" if patch else "nodes", ())):
            if not isinstance(node, dict):
                continue
            params = dict(node.get("params") or {})
            if "seed_bbox" not in params:
                if "seed_image_id" in node:
                    raise ValueError("agent.sequence.graph_seed_bbox_required")
                continue
            # A patch can use a batch alias. Its resolved target is checked by the graph owner.
            if not patch and (arguments.get("execution_family") != "temporal" or node.get("node_type") != "temporal_tracker"):
                raise ValueError("agent.sequence.temporal_graph_seed_required")
            image = self.inspect_image(node.get("seed_image_id", ""))
            box = params["seed_bbox"]
            width, height = image.source["source_size"]
            if (not isinstance(box, (list, tuple)) or len(box) != 4
                    or any(type(value) not in {int, float} or not math.isfinite(value) for value in box)
                    or min(box[:2]) < 0 or min(box[2:]) <= 1
                    or box[0] + box[2] > width or box[1] + box[3] > height):
                raise ValueError("agent.sequence.seed_bbox_outside_source")
            metadata[index] = {"sequence_seed": {
                "image_id": image.image_id, "source_frame_ref": dict(image.source["source_frame_ref"]),
                "source_size": list(image.source["source_size"]), "seed_bbox": list(box),
                "source_identity": {key: image.source[key] for key in source_identity(self.snapshot()[0].context)}}}
        return metadata

    def dispatch(self, request, spec, status):
        try:
            snapshot, current = self.snapshot()
            name = spec.kind.removeprefix(SEQUENCE_PREFIX)
            inputs = dict(request.input_payload)
            if name == "inspect":
                return self._read(spec, current)
            if name == "list_methods":
                return self._read(spec, self._catalog(snapshot, current))
            if name == "inspect_frame":
                image = self.inspect_image(inputs["image_id"])
                return self._read(spec, {"frame": image.reference(), "revision": current["revision"]})
            if name == "run_status":
                return self._read(spec, self._status(inputs["job_id"], current))
            if name == "replay_status":
                return self._read(spec, self.replay.status(inputs["job_id"], current))
            if name == "source_verification_status":
                return self._read(spec, self.source_verification.status(inputs["job_id"], snapshot.context))
            if name == "read_observations":
                return self._read(spec, self._observations(inputs, snapshot, current))
            if name == "read_comparison":
                comparison, sample = snapshot.comparison, snapshot.sample_comparison
                issues = list(comparison.issue_codes) if comparison else ["sequence_comparison_unavailable"]
                issues.extend(sample.issue_codes if sample else ["sequence_exact_sample_not_ready"])
                return self._read(spec, {"revision": current["revision"],
                    "classification": "exploratory", "baseline": _plain(snapshot.baseline_ref),
                    "status": sample.status.value if sample else comparison.status.value if comparison else "unavailable",
                    "issue_codes": list(dict.fromkeys(issues))[:32],
                    "comparison": _plain(comparison),
                    "selected_input": _plain(snapshot.selection.input_ref) if snapshot.selection else None,
                    "sample_comparison": _plain(sample),
                    "save_ready": self._owners()[0].experiment_save_eligible})
            if name in {"read_experiments", "read_qualification"}:
                return self._read(spec, self._experiments(name, inputs, snapshot, current))
            if spec.kind not in SEQUENCE_MUTATIONS:
                raise ValueError("agent.sequence.unknown_action")
            prepared, error, token = self.previews.resolve(
                request, spec, status, lambda: self._prepare(request, snapshot, current),
                owner=self._owners()[0])
            if error is not None:
                return error
            if status == ActionStatus.PREVIEW:
                return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                    message=spec.title, preview_payload=prepared, preview_token=token,
                                    requires_confirmation=True)
            if prepared["before_revision"] != current["revision"]:
                raise ValueError("agent.sequence.context_stale")
            return self._apply(request, spec, prepared)
        except (ValueError, RuntimeError, LookupError, TypeError, ValidationError) as error:
            return self._blocked(spec, str(error)[:384])

    def _experiments(self, name, inputs, snapshot, current):
        library = snapshot.experiment_library
        if library is None:
            raise ValueError("agent.sequence.experiment_library_unavailable")
        base = {"revision": current["revision"], "status": library.status.value,
                "library_digest": library.content_hash, "issue_codes": list(library.issue_codes),
                "classification": "exploratory"}
        if name == "read_qualification":
            experiment_id = inputs["experiment_id"]
            manifest = next((item for item in library.experiments if item.experiment_id == experiment_id), None)
            if manifest is None:
                raise ValueError("agent.sequence.experiment_not_visible")
            projection = next((item for item in snapshot.qualification_records
                               if item.experiment_id == experiment_id), None)
            return {**base, "experiment_id": experiment_id,
                    "qualification_status": manifest.qualification_status,
                    "qualification": _plain(projection),
                    "evaluation_rule": "Only existing owner records are projected; this tool performs no evaluation."}
        limit = inputs.get("limit", 8)
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("agent.sequence.experiment_read_budget")
        return {**base, "experiments": [{
            "experiment_id": item.experiment_id, "classification": item.classification,
            "qualification_status": item.qualification_status,
            "baseline_run_id": item.baseline.run_id, "candidate_run_id": item.candidate.run_id,
            "selected_input": item.selected_input.to_dict(),
        } for item in library.experiments[-limit:]], "truncated": len(library.experiments) > limit}

    def _catalog(self, snapshot, current):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_authoring_catalog
        _workspace, video, _source = self._owners()
        descriptors = video.controller.provider_registry.descriptors()
        methods = []
        for descriptor in descriptors[:32]:
            methods.append({"provider_id": descriptor.provider_id, "method_id": descriptor.method_id,
                            "display_name": descriptor.display_name, "available": descriptor.available,
                            "unavailable_reason": descriptor.unavailable_reason,
                            "requires_seed_bbox": descriptor.requires_seed_bbox,
                            "defaults": {param.name: param.default for param in descriptor.params},
                            "parameters": [{"name": p.name, "kind": p.kind, "minimum": p.min_value,
                                            "maximum": p.max_value, "value_rule": p.value_rule} for p in descriptor.params],
                            "capability": descriptor.capability.to_dict(),
                            "provenance": descriptor.provenance()})
        graph_nodes = get_graph_node_authoring_catalog(execution_family="temporal")
        return {"revision": current["revision"], "methods": methods,
                "methods_truncated": len(descriptors) > 32,
                "temporal_graph_nodes": [{"node_type": node.node_type, "defaults": dict(node.default_params),
                                          "inputs": [{"key": port.key, "kind": port.kind} for port in node.inputs],
                                          "outputs": [{"key": port.key, "kind": port.kind} for port in node.outputs]}
                                         for node in graph_nodes.values()],
                "supported_graph_boundary": "The temporal_graph_from_method_flow owner currently executes source_frame_stream "
                    "and provider nodes temporal_motion_detector, temporal_stabilizer and temporal_tracker, with frame_stream edges only. "
                    "The visual catalog also contains window/association/event/reduce nodes that this execution path rejects; "
                    "catalog presence and its frame-runtime flag do not qualify temporal execution. Owner compile/readiness is authoritative. "
                    "Mixed per-frame processing/stateful graphs and arbitrary output chaining are not supported by this path.",
                "graph_seed_rule": "A seeded temporal_tracker node requires seed_bbox in source_image_px and seed_image_id from an approved attachment. "
                                   "Use source_frame_stream feeding temporal_tracker. The graph retains editable parameters and immutable seed provenance.",
                "authored_recipes": [{"provider_id": method.provider_id, "method_id": method.method_id,
                                     "available": method.available, "compiled_plan_digest": method.compiled_plan_digest}
                                    for method in self._owners()[0].method_catalog() if method.authored_artifact_ref][:32]}

    def _prepare(self, request, snapshot, current):
        inputs = dict(request.input_payload)
        name = request.kind.removeprefix(SEQUENCE_PREFIX)
        if name not in {"cancel", "cancel_replay", "cancel_source_verification"} and inputs.get("expected_revision") != current["revision"]:
            raise ValueError("agent.sequence.context_stale")
        workspace, video, _source = self._owners()
        before = {"provider_id": current["provider_id"], "scope": current["scope"],
                  "configuration": current["configuration"], "run_id": snapshot.selected_run_id,
                  "baseline_run_id": snapshot.baseline_ref.run_id if snapshot.baseline_ref else ""}
        payload = {"before_revision": current["revision"], "before": before, "arguments": inputs}
        if name in {"select_run", "pin_baseline", "clear_baseline", "save_experiment"}:
            workspace.validate_experiment_command(name, inputs.get("runtime_run_id", ""))
        elif name == "select_method":
            matches = [method for method in workspace.method_catalog() if method.provider_id == inputs["provider_id"]]
            # The general profile contains every declared temporal and named method.
            if not matches or not matches[0].available:
                raise ValueError("agent.sequence.method_unavailable")
        elif name == "select_range":
            start, end, anchor = (inputs[key] for key in ("start_frame", "end_frame", "anchor_frame"))
            if not 0 <= start <= anchor <= end < snapshot.context.source_frame_count:
                raise ValueError("agent.sequence.range_invalid")
        elif name == "select_frame":
            scope = snapshot.context.scope
            if scope is None or not scope.start_frame <= inputs["frame_index"] <= scope.end_frame:
                raise ValueError("agent.sequence.frame_outside_scope")
        elif name == "configure":
            if ("seed_bbox" in inputs) != ("seed_image_id" in inputs):
                raise ValueError("agent.sequence.seed_image_required")
            if inputs.get("seed_image_id"):
                image = self.inspect_image(inputs["seed_image_id"])
                payload["seed_frame_ref"] = dict(image.source["source_frame_ref"])
                payload["seed_source_size"] = list(image.source["source_size"])
            video.validate_sequence_configuration(patch=inputs.get("patch", {}), seed_bbox=inputs.get("seed_bbox"),
                seed_frame_ref=payload.get("seed_frame_ref"), seed_source_size=payload.get("seed_source_size"),
                direction=inputs.get("direction"), stride=inputs.get("stride"))
        elif name == "publish_recipe":
            workflow = self.workflow._snapshot()
            if workflow["revision"] != inputs["expected_workflow_revision"]:
                raise ValueError("agent.sequence.authored_recipe_stale")
            payload["workflow_revision"] = workflow["revision"]
        elif name == "run":
            if snapshot.context.scope is None or snapshot.context.scope.frame_count > 2000:
                raise ValueError("agent.sequence.execution_range_budget")
            owner_request = workspace.prepare_execution()
            self._prepared_runs[request.request_id] = owner_request
            while len(self._prepared_runs) > 16:
                self._prepared_runs.popitem(last=False)
            payload.update(request_id=request.request_id, recipe_digest=owner_request.recipe_digest,
                           compiled_plan_digest=owner_request.compiled_plan_digest,
                           input_frame_count=len(owner_request.input_snapshot.entries))
        elif name == "cancel":
            if inputs["job_id"] not in self._runs:
                raise ValueError("agent.sequence.run_not_owned")
        elif name == "prepare_replay_program":
            self.replay.validate(inputs, current)
        elif name == "cancel_replay":
            self.replay.status(inputs["job_id"], current)
        elif name == "verify_source":
            _controller, source = self.source_verification.validate(inputs["asset_id"], snapshot.context)
            payload["asset_revision_id"] = source.asset_revision_id
        elif name == "cancel_source_verification":
            self.source_verification.require_current(inputs["job_id"], snapshot.context)
        return payload, None

    def _apply(self, request, spec, payload):
        workspace, video, _source = self._owners()
        inputs = payload["arguments"]
        name = spec.kind.removeprefix(SEQUENCE_PREFIX)
        output = {}
        if name == "select_run":
            workspace.select_run(inputs["runtime_run_id"])
        elif name == "pin_baseline":
            workspace.pin_baseline()
        elif name == "clear_baseline":
            workspace.clear_baseline()
        elif name == "save_experiment":
            before_ids = {item.experiment_id for item in workspace.snapshot.experiment_library.experiments}
            saved = workspace.save_experiment()
            library = saved.experiment_library
            library_status = library.status.value
            if library_status in {"failed", "unavailable"}:
                return ActionResult(status=ActionStatus.BLOCKED, kind=spec.kind, competence=spec.competence,
                    error_code="agent.sequence.experiment_save_failed",
                    message=QCoreApplication.translate("AgentSequence", "Не удалось сохранить эксперимент."),
                    output_payload={"library_status": library_status, "issue_codes": list(library.issue_codes)[:16],
                                    "artifact_written": False})
            output.update(classification="exploratory", qualification_status="not_evaluated",
                library_status=library_status, issue_codes=list(library.issue_codes)[:16],
                artifact_written=bool(library.artifact_ref and library.content_hash),
                content_hash=library.content_hash, autosave_pending=library_status == "partial",
                experiment_ids=[item.experiment_id for item in library.experiments
                                if item.experiment_id not in before_ids][:16])
        elif name == "select_method":
            workspace.select_method(inputs["provider_id"])
        elif name == "configure":
            video.configure_sequence(patch=inputs.get("patch", {}),
                                     seed_bbox=inputs.get("seed_bbox"), seed_frame_ref=payload.get("seed_frame_ref"),
                                     seed_source_size=payload.get("seed_source_size"),
                                     stride=inputs.get("stride"), direction=inputs.get("direction"))
        elif name == "select_frame":
            workspace.navigate_frame(inputs["frame_index"])
        elif name == "select_range":
            workspace.select_timeline_range(inputs["start_frame"], inputs["end_frame"], inputs["anchor_frame"])
        elif name == "publish_recipe":
            if self.workflow._snapshot()["revision"] != payload["workflow_revision"]:
                raise ValueError("agent.sequence.authored_recipe_stale")
            output["artifact"] = self._publish_recipe(inputs).to_dict()
            workspace.command_snapshot()
        elif name == "run":
            owner_request = self._prepared_runs.pop(payload["request_id"], None)
            if owner_request is None:
                raise ValueError("agent.sequence.prepared_run_expired")
            run_id = workspace.start_prepared_execution(owner_request)
            job_id = secrets.token_hex(16)
            self._runs[job_id] = _SequenceRun(workspace, run_id, owner_request, source_identity(workspace.snapshot.context))
            while len(self._runs) > 16:
                self._runs.popitem(last=False)
            output.update(job_id=job_id, runtime_run_id=run_id, state="running",
                          recipe_digest=owner_request.recipe_digest,
                          compiled_plan_digest=owner_request.compiled_plan_digest)
        elif name == "cancel":
            output.update(job_id=inputs["job_id"], cancellation_requested=self.cancel_owned_run(inputs["job_id"]))
        elif name == "prepare_replay_program":
            output.update(self.replay.start(inputs, self.snapshot()[1]))
        elif name == "cancel_replay":
            output.update(job_id=inputs["job_id"], cancellation_requested=self.replay.cancel(inputs["job_id"]))
        elif name == "verify_source":
            context = workspace.command_snapshot().context
            _controller, source = self.source_verification.validate(inputs["asset_id"], context)
            if source.asset_revision_id != payload["asset_revision_id"]:
                raise ValueError("agent.sequence.source_stale")
            output.update(self.source_verification.start(inputs["asset_id"], context))
        elif name == "cancel_source_verification":
            self.source_verification.require_current(inputs["job_id"], workspace.command_snapshot().context)
            output.update(job_id=inputs["job_id"],
                          cancellation_requested=self.source_verification.cancel_owned(inputs["job_id"]))
        _snapshot, after = self.snapshot()
        output.update(revision=after["revision"], source_identity=after["source_identity"], scope=after["scope"],
                      provider_id=after["provider_id"], selected_run_id=after["selected_run_id"],
                      baseline=after["baseline"], experiment_library_digest=after["experiment_library_digest"])
        output.setdefault("recipe_digest", after["recipe_digest"])
        if name in {"configure", "select_frame", "select_range", "select_run", "pin_baseline", "clear_baseline"}:
            output["revert_token"] = {"kind": spec.kind, "adapter_key": "cv", "competence": "cv",
                                      "before": payload["before"], "after_revision": after["revision"]}
        return self._read(spec, output)

    def _publish_recipe(self, inputs):
        port = self.panel.context_ports.recipe
        name = inputs["name"]
        if name.casefold() in {item.artifact_name.casefold() for item in port.list_compiled_artifacts(panel=self.panel)}:
            raise ValueError("agent.sequence.artifact_name_exists")
        if inputs["recipe_kind"] == "temporal_graph":
            graph = self.panel.pipeline_editor.get_graph_spec()
            if graph.execution_family != "temporal":
                raise ValueError("agent.sequence.temporal_graph_required")
            from screen_selector.cv.panel.sequence_parameters import validate_graph_seed_bindings
            workspace, video, source = self._owners()
            context = workspace.command_snapshot().context
            validate_graph_seed_bindings(graph, source.freeze_range(context.scope.start_frame, context.scope.end_frame),
                                         source_identity(context), video.sequence_settings_direction(), require_provenance=True)
            return port.publish_graph_artifact(panel=self.panel, artifact_name=name, overwrite=False)
        return port.publish_linear_artifact(panel=self.panel, artifact_name=name, overwrite=False)

    def _status(self, job_id, current):
        run = self._runs.get(job_id)
        if run is None:
            raise ValueError("agent.sequence.run_not_owned")
        workspace, video, _source = self._owners()
        if workspace is not run.owner or current["source_identity"] != run.source_identity:
            return {"job_id": job_id, "runtime_run_id": run.run_id, "state": "stale"}
        if video.controller.is_running and video.controller.active_run_id == run.run_id:
            return {"job_id": job_id, "runtime_run_id": run.run_id, "state": "running"}
        record = self.panel.temporal_run_query_service.get_run(run.run_id)
        state = str(getattr(record.status, "value", record.status))
        if record.stale:
            state = "stale"
        return {"job_id": job_id, "runtime_run_id": run.run_id, "state": state,
                "recipe_digest": run.request.recipe_digest,
                "compiled_plan_digest": run.request.compiled_plan_digest,
                "requested_count": record.coverage.requested_count, "visited_count": record.coverage.visited_count,
                "issue_codes": [str(item.get("code", "")) for item in record.issues][:16]}

    def _observations(self, inputs, snapshot, current):
        status = self._status(inputs["job_id"], current)
        if status["state"] not in {"completed", "partial", "cancelled"}:
            raise ValueError("agent.sequence.result_not_published")
        start, end = inputs["start_frame"], inputs["end_frame"]
        if end < start or end - start + 1 > 64:
            raise ValueError("agent.sequence.observation_window_budget")
        run = self._runs[inputs["job_id"]]
        if not run.request.scope.start_frame <= start <= end <= run.request.scope.end_frame:
            raise ValueError("agent.sequence.observation_window_outside_run")
        workspace, _video, _source = self._owners()
        samples = workspace.read_observation_window(run.run_id, start_frame=start, end_frame=end,
                                                   output_kind=inputs.get("output_kind", ""))
        rows = []
        truncated = False
        base = {**status, "window": [start, end], "truncated": False,
                "coordinate_rule": "Geometry carries its exact source-image coordinate space and size; no semantic class is inferred.",
                "value_rule": "Only declared typed scalar fields are returned with units, roles, alignment and clock. Missing or invalid values are explicit; proxy measurements are not ground-truth accuracy."}
        # Leave room for envelope metadata while retaining whole exact rows.
        byte_count = len(canonical_json(_plain({**base, "observations": []})).encode())
        for sample in samples:
            for observation in sample.observations:
                if len(rows) == 128:
                    truncated = True
                    break
                row = {"frame_index": sample.timeline_frame_index, "sequence_number": sample.sequence_number,
                             "source_frame_ref": observation.source_frame_ref.to_dict(),
                             "observation_ref": observation.observation_ref, "output_kind": observation.output_kind,
                             "entity_ref": observation.entity_ref, "state": observation.state,
                             "confidence": observation.confidence, "empty": observation.empty,
                             "geometry": _plain(observation.spatial_geometry),
                             "typed_values": _plain(observation.typed_values),
                             "issue_codes": list(sample.issue_codes)[:16]}
                row_bytes = len(canonical_json(_plain(row)).encode()) + 1
                if byte_count + row_bytes > 130048:
                    truncated = True
                    break
                rows.append(row)
                byte_count += row_bytes
            if truncated:
                break
        return {**base, "observations": rows, "truncated": truncated}

    def cancel_owned_run(self, job_id):
        run = self._runs.get(job_id)
        if run is None:
            return False
        requested = run.owner.cancel_owned_execution(run.run_id)
        run.cancelled = bool(requested)
        return bool(requested)

    def revert(self, token):
        spec = next(spec for spec in sequence_specs() if spec.kind == token["kind"])
        try:
            _snapshot, current = self.snapshot()
            if current["revision"] != token["after_revision"]:
                raise ValueError("agent.sequence.undo_stale")
            workspace, video, _source = self._owners()
            before = token["before"]
            if token["kind"] == SEQUENCE_PREFIX + "configure":
                config = before["configuration"]
                patch = {key: value for key, value in config["params"].items()
                         if key in video.sequence_parameter_contract()["properties"]}
                video.configure_sequence(patch=patch, seed_bbox=config["params"].get("seed_bbox"),
                                         seed_frame_ref=config.get("seed_frame_ref"),
                                         seed_source_size=config.get("seed_source_size"), clear_seed=True,
                                         direction=config["direction"], stride=config["stride"])
            elif token["kind"] == SEQUENCE_PREFIX + "select_run":
                workspace.select_run(before["run_id"])
            elif token["kind"] in {SEQUENCE_PREFIX + "pin_baseline", SEQUENCE_PREFIX + "clear_baseline"}:
                if before["baseline_run_id"]:
                    workspace.set_baseline_run(before["baseline_run_id"])
                else:
                    workspace.clear_baseline()
            else:
                scope = before["scope"]
                workspace.select_timeline_range(scope["start_frame"], scope["end_frame"], scope["anchor_frame"])
            _snapshot, after = self.snapshot()
            return self._read(spec, {"revision": after["revision"], "reverted": True,
                                     "revert_token": {"kind": spec.kind, "adapter_key": "cv", "competence": "cv",
                                                      "before": {"provider_id": current["provider_id"], "scope": current["scope"],
                                                                 "configuration": current["configuration"],
                                                                 "run_id": current["selected_run_id"],
                                                                 "baseline_run_id": (current["baseline"] or {}).get("run_id", "")},
                                                      "after_revision": after["revision"]}})
        except (ValueError, RuntimeError, TypeError, LookupError) as error:
            return self._blocked(spec, str(error))

    @staticmethod
    def _read(spec, payload):
        payload = _plain(payload)
        if len(canonical_json(payload).encode()) > 131072:
            raise ValueError("agent.sequence.evidence_byte_budget")
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                            message=spec.title, output_payload=payload)

    @staticmethod
    def _blocked(spec, code):
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                    code=code if code.startswith("agent.") else "agent.sequence.owner_rejected",
                                    message=QCoreApplication.translate("AgentSequence", "Команда последовательности недоступна: {0}").format(code))


def _plain(value):
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value
