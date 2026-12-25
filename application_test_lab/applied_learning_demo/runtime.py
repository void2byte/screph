"""Exact candidate Workbench source, inference receipts and asynchronous cleanup."""
from pathlib import Path

from project_core.validation import validate_sha256_digest
from runtime.sources.contracts import SourceKind, SourceSpec
from runtime.portable_values import portable_to_document
from ..runtime_cleanup import RuntimeWindowCleanup, register_runtime_cleanup


class CandidateRuntime:
    def __init__(self, ex, window, *, expected_path, expected_digest):
        self.ex, self.window = ex, window
        self.expected_path = Path(expected_path).resolve(strict=True)
        self.expected_digest = validate_sha256_digest(expected_digest)
        self.cleanup = RuntimeWindowCleanup(window)
        self.source = None
        self.error = ""
        window.source_selector.source_resolved.connect(self._source)
        window.source_selector.resolution_failed.connect(self._error)
        register_runtime_cleanup(ex, self)

    def _source(self, source):
        self.source = source

    def _error(self, error):
        self.error = str(error)

    def ready(self):
        if self.error:
            raise RuntimeError(self.error)
        return self.validate_source()

    def validate_source(self):
        if self.source is None:
            return False
        if (not isinstance(self.source, SourceSpec)
                or self.source.kind is not SourceKind.CURRENT_IMAGE
                or Path(self.source.source_ref).resolve() != self.expected_path
                or self.source.source_revision != self.expected_digest):
            raise RuntimeError("Candidate inference source differs from the selected photograph")
        return True

    def terminal(self):
        state = self.window.controller.refresh_state()
        snapshot = state.control_snapshot
        status = str(snapshot.state.get("state") or "") if snapshot is not None else ""
        if status == "error":
            raise RuntimeError(str(snapshot.state.get("error") or "Inference failed"))
        return status == "finished"

    def evidence(self, candidate):
        from runtime.ml.model_target import MODEL_CLASSIFICATION_CHANNEL
        state = self.window.controller.refresh_state()
        snapshot, inspection = state.control_snapshot, state.inspection_snapshot
        if snapshot is None or inspection is None:
            raise RuntimeError("Candidate inference did not publish its inspection")
        prediction = next((sample for sample in inspection.latest_samples
                           if sample.channel_id == MODEL_CLASSIFICATION_CHANNEL), None)
        if prediction is None:
            raise RuntimeError("Candidate inference published no classification channel")
        predictions = prediction.inline_payload.get("predictions")
        if not self.validate_source():
            raise RuntimeError("Candidate inference has no resolved photograph source")
        frame = prediction.frame_ref
        if (frame is None or frame.source_id != self.source.source_id
                or snapshot.state.get("source_id") != self.source.source_id
                or snapshot.state.get("source_revision") != self.source.source_revision
                or frame.coordinate_space_revision != self.source.coordinate_space.revision
                or frame.session_id != snapshot.session.session_id):
            raise RuntimeError("Candidate inference frame differs from the selected photograph or session")
        metadata = dict(state.active_descriptor.metadata)
        if (not isinstance(predictions, (list, tuple)) or not predictions
                or metadata.get("model_kind") != "candidate"
                or metadata.get("model_id") != candidate.run_id
                or metadata.get("model_manifest_digest") != candidate.candidate_manifest_digest
                or snapshot.state.get("frames_processed") != 1
                or not snapshot.state.get("terminal_receipt")):
            raise RuntimeError("Candidate inference identity or terminal evidence differs")
        return portable_to_document({"run_id": candidate.run_id, "checkpoint_digest": candidate.checkpoint_digest,
                "model_kind": metadata["model_kind"], "target_id": state.active_descriptor.target_id,
                "source_id": prediction.frame_ref.source_id, "frames_processed": 1,
                "source_revision": self.source.source_revision,
                "source_path": str(self.expected_path),
                "session_id": frame.session_id,
                "coordinate_space_revision": frame.coordinate_space_revision,
                "prediction_count": len(predictions), "predictions": list(predictions),
                "terminal_receipt": True}, "learning_runtime")

    def cleanup_ready(self):
        if not self.cleanup.settled():
            return False
        self.cleanup.require_complete()
        return True

    def cleanup_evidence(self):
        return self.cleanup.evidence()
