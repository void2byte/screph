"""Opaque Agent verification jobs over the single Capture fingerprint owner."""

from collections import OrderedDict

from .cv_sequence_images import source_identity


class CVSequenceSourceVerification:
    def __init__(self, sequence):
        self.sequence = sequence
        self._jobs = OrderedDict()

    def _controller(self):
        window = getattr(self.sequence.panel, "mw", None)
        capture = getattr(window, "screen_capture_widget", None)
        controller = getattr(getattr(capture, "controller", None), "source_controller", None)
        if controller is None:
            raise ValueError("agent.sequence.source_verification_owner_unavailable")
        return controller

    def _scoped_sources(self, context, controller):
        if not context.source_ready or context.scope is None:
            return ()
        _workspace, _video, source = self.sequence._owners()
        manager = controller.frame_manager
        specs = {spec.asset_id: spec for spec in manager.get_timeline_media_source_specs()}
        found = OrderedDict()
        for clip in manager.get_timeline_media_clips():
            index = max(context.scope.start_frame, int(clip["start_frame"]))
            if index > min(context.scope.end_frame, int(clip["end_frame"])):
                continue
            asset_id = clip["asset_id"]
            if asset_id in found or asset_id not in specs:
                continue
            frozen = source.freeze_range(index, index)
            spec = specs[asset_id]
            if ((frozen.timeline_id, frozen.timeline_revision) != (context.timeline_id, context.timeline_revision)
                    or len(frozen.entries) != 1
                    or (frozen.entries[0].source_frame_ref.asset_id,
                        frozen.entries[0].source_frame_ref.asset_revision_id) != (asset_id, spec.asset_revision_id)):
                raise ValueError("agent.sequence.source_stale")
            found[asset_id] = spec
            if len(found) == 17:
                break
        return tuple(found.values())

    def inspect(self, context):
        try:
            controller = self._controller()
        except ValueError:
            return {"source_assets": [], "source_assets_truncated": False}
        sources = self._scoped_sources(context, controller)
        return {"source_assets": [{
            "asset_id": spec.asset_id, "kind": spec.kind,
            "member_count": len(spec.resolved_frame_paths) if spec.kind == "image_folder" else 1,
            "verification_level": spec.fingerprint_verification_level or "revision_identity_only",
            "locally_supported": spec.kind == "image_file" or (
                spec.kind == "image_folder" and bool(spec.resolved_frame_paths)),
        } for spec in sources[:16]], "source_assets_truncated": len(sources) > 16}

    def validate(self, asset_id, context):
        controller = self._controller()
        specs = self._scoped_sources(context, controller)[:16]
        spec = next((item for item in specs if item.asset_id == asset_id), None)
        if spec is None:
            raise ValueError("agent.sequence.source_asset_not_in_scope")
        if spec.kind not in {"image_file", "image_folder"}:
            raise ValueError("agent.sequence.source_verification_unsupported")
        if spec.kind == "image_folder" and not spec.resolved_frame_paths:
            raise ValueError("agent.sequence.source_members_unverified")
        if controller.source_fingerprint_busy:
            raise ValueError("agent.sequence.source_verification_busy")
        return controller, spec

    def start(self, asset_id, context):
        controller, spec = self.validate(asset_id, context)
        job_id = controller.start_source_fingerprint(spec)
        self._jobs[job_id] = {
            "controller": controller, "source_identity": source_identity(context), "source": spec,
        }
        while len(self._jobs) > 16:
            self._jobs.popitem(last=False)
        return {"job_id": job_id, "state": "running", "asset_id": asset_id}

    def status(self, job_id, context):
        job = self._jobs.get(job_id)
        if job is None:
            raise ValueError("agent.sequence.source_verification_job_not_owned")
        expected = job["source"]
        try:
            controller = self._controller()
            current = next((spec for spec in controller.frame_manager.get_timeline_media_source_specs()
                            if spec.asset_id == expected.asset_id), None)
        except ValueError:
            controller, current = None, None
        if (controller is not job["controller"] or source_identity(context) != job["source_identity"]
                or current is None
                or (current.asset_revision_id, current.path, current.resolved_frame_paths) != (
                    expected.asset_revision_id, expected.path, expected.resolved_frame_paths)):
            return {"job_id": job_id, "state": "stale", "asset_id": expected.asset_id}
        result = controller.source_fingerprint_status(job_id)
        # Capture returns only scalar receipts, never host paths or member bytes.
        return {key: value for key, value in result.items() if key in {
            "job_id", "state", "asset_id", "asset_revision_id", "done_bytes", "total_bytes",
            "cancellation_requested", "error_code", "verification",
        }}

    def require_current(self, job_id, context):
        result = self.status(job_id, context)
        if result["state"] == "stale":
            raise ValueError("agent.sequence.source_verification_stale")
        return result

    def cancel_owned(self, job_id):
        job = self._jobs.get(job_id)
        if job is None:
            return False
        return job["controller"].cancel_source_fingerprint(job_id)
