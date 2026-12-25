"""Application service composing Capture readers, processors and CV run storage."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from pathlib import Path

from project_core.serialization import thaw_json_value
from screen_selector.capture.application.temporal_reader import (
    TemporalFrameReader,
    TemporalReadSpec,
)
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)

from .contracts import (TemporalRunOutcome, TemporalRunSpec, TemporalRunStatus,
                        TemporalRunBudgetExceeded, TemporalBudgetCode)
from .runner import (
    SequentialTemporalRunner,
    TemporalCancellationToken,
    TemporalProcessor,
)
from .execution_recipe import build_temporal_execution_recipe


sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


_STORED_STATUS = {
    TemporalRunStatus.COMPLETED: StoredRunStatus.COMPLETED,
    TemporalRunStatus.PARTIAL: StoredRunStatus.PARTIAL,
    TemporalRunStatus.CANCELLED: StoredRunStatus.CANCELLED,
    TemporalRunStatus.FAILED: StoredRunStatus.FAILED,
}


class TemporalRunService:
    def __init__(
        self,
        store: TemporalRunStoreService,
        *,
        runner: SequentialTemporalRunner | None = None,
    ) -> None:
        self._store = store
        self._runner = runner or SequentialTemporalRunner()

    @property
    def store_root(self) -> Path:
        """Exact owner store root used for durable evidence references."""

        return self._store.root

    def execute(
        self,
        *,
        run_spec: TemporalRunSpec,
        reader: TemporalFrameReader,
        read_spec: TemporalReadSpec,
        processor: TemporalProcessor,
        cancellation: TemporalCancellationToken | None = None,
        progress_callback=None,
        observation_callback=None,
    ) -> TemporalRunOutcome:
        if observation_callback is not None and not callable(
            observation_callback
        ):
            raise TypeError("observation_callback must be callable")
        normalizer = getattr(processor, "normalize_params", None)
        applied_params = (
            dict(normalizer(thaw_json_value(run_spec.params)))
            if callable(normalizer)
            else thaw_json_value(run_spec.params)
        )
        applied_run_spec = replace(run_spec, params=applied_params)
        prepare = getattr(processor, "prepare_execution", None)
        if callable(prepare):
            prepare(applied_run_spec)
        execution_provenance = dict(
            getattr(processor, "execution_provenance", {}) or {}
        )
        if applied_run_spec.source_catalog:
            from project_core.storage import ArtifactStore
            from screen_selector.capture.application.frozen_source_catalog import (
                FrozenImageSequenceTemporalFrameReader, verify_source_objects,
            )
            if (not isinstance(reader, FrozenImageSequenceTemporalFrameReader)
                    or reader.source_catalog != applied_run_spec.source_catalog):
                raise ValueError("replay_reader_catalog_mismatch")
            verify_source_objects(dict(applied_run_spec.source_catalog), ArtifactStore(self.store_root),
                                  cancellation=cancellation)
        input_hash = stable_input_snapshot_hash(applied_run_spec)
        execution_recipe = build_temporal_execution_recipe(
            applied_run_spec,
            input_snapshot_hash=input_hash,
            execution_provenance=execution_provenance,
        )
        config_hash = stable_config_hash(
            applied_run_spec,
            execution_provenance,
        )
        sequence_logger.info(
            "Temporal result persistence preparing: run_id=%s processor=%s "
            "requested=%s scope=%s parameter_revision=%s",
            applied_run_spec.run_id,
            applied_run_spec.processor_id,
            len(applied_run_spec.input_snapshot.entries),
            applied_run_spec.scope,
            applied_run_spec.parameter_revision,
        )
        try:
            writer = self._store.create_writer(
                run_id=applied_run_spec.run_id,
                processor_id=applied_run_spec.processor_id,
                input_snapshot_id=applied_run_spec.input_snapshot.snapshot_id,
                input_snapshot_hash=input_hash,
                config_hash=config_hash,
                parameter_revision=applied_run_spec.parameter_revision,
                requested_count=len(applied_run_spec.input_snapshot.entries),
                input_snapshot=_input_snapshot_payload(applied_run_spec),
                config_snapshot={
                "processor_id": applied_run_spec.processor_id,
                "project_binding": (
                    applied_run_spec.project_binding.to_dict()
                    if applied_run_spec.project_binding is not None
                    else None
                ),
                "params": thaw_json_value(applied_run_spec.params),
                "gap_policy": applied_run_spec.gap_policy,
                "scope": applied_run_spec.scope,
                "parameter_revision": applied_run_spec.parameter_revision,
                "direction": applied_run_spec.direction,
                "stride": applied_run_spec.stride,
                "processing_scale": applied_run_spec.processing_scale,
                "pre_roll_frames": applied_run_spec.pre_roll_frames,
                "post_roll_frames": applied_run_spec.post_roll_frames,
                "execution_definition": thaw_json_value(applied_run_spec.execution_definition),
                "authored_recipe_digest": (
                    applied_run_spec.authored_recipe_digest
                ),
                "compiled_plan_digest": (
                    applied_run_spec.compiled_plan_digest
                ),
                "capability_plan": thaw_json_value(
                    applied_run_spec.capability_plan
                ),
                "budget": applied_run_spec.budget.to_dict(),
                "execution_recipe": execution_recipe,
                "execution_recipe_hash": execution_recipe["recipe_hash"],
                },
                provenance={
                "runtime_id": "screph.cv.temporal.sequential.v1",
                "decoder_implementation_id": read_spec.decode_implementation_id,
                **execution_provenance,
                "source_verification": thaw_json_value(applied_run_spec.source_verification),
                },
            )
        except Exception as exc:
            sequence_logger.error(
                "Temporal result writer creation failed: run_id=%s processor=%s "
                "error_type=%s error=%s",
                applied_run_spec.run_id,
                applied_run_spec.processor_id,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:1024],
            )
            raise
        stage = "writer_start"
        try:
            writer.start()
            artifact_bytes = 0

            def publish_rasters(blobs):
                nonlocal artifact_bytes
                if not isinstance(blobs, tuple) or not blobs or any(type(data) is not bytes for data in blobs):
                    raise ValueError("Temporal raster publication requires a nonempty tuple of bytes")
                requested = sum(len(data) for data in blobs)
                if artifact_bytes + requested > applied_run_spec.budget.max_mask_bytes:
                    raise TemporalRunBudgetExceeded(TemporalBudgetCode.MASK_BYTES,
                        "Temporal mask and thumbnail byte budget exceeded before publication")
                if cancellation is not None and cancellation.is_cancelled:
                    raise RuntimeError("Temporal raster publication cancelled")
                artifact_bytes += requested
                return tuple(writer.write_observation_artifact(data, media_type="image/png", file_ext="png") for data in blobs)

            bind_artifacts = getattr(processor, "bind_artifact_writer", None)
            if callable(bind_artifacts):
                bind_artifacts(publish_rasters)
            sequence_logger.info(
                "Temporal result writer started: run_id=%s requested=%s",
                applied_run_spec.run_id,
                len(applied_run_spec.input_snapshot.entries),
            )
            pending = []
            observation_count = 0
            empty_observation_count = 0
            output_kind_counts: dict[str, int] = {}

            def sink(observation) -> None:
                nonlocal observation_count, empty_observation_count
                if observation_callback is not None:
                    observation_callback(observation)
                observation_count += 1
                if bool(getattr(observation, "empty", False)) and not observation.pending:
                    empty_observation_count += 1
                output_kind = str(
                    getattr(observation, "output_kind", "") or "unknown"
                )
                output_kind_counts[output_kind] = (
                    output_kind_counts.get(output_kind, 0) + 1
                )
                pending.append(observation)
                if len(pending) >= 64:
                    writer.append_observations(
                        tuple(pending),
                        visited_count=observation.sequence_number + 1,
                    )
                    pending.clear()

            stage = "processor_execution"
            outcome = self._runner.run(
                run_spec=applied_run_spec,
                reader=reader,
                read_spec=read_spec,
                processor=processor,
                cancellation=cancellation,
                observation_sink=sink,
                retain_observations=False,
                progress_callback=progress_callback,
            )
            gap_count = sum(
                issue.code
                in {
                    "source_member_missing",
                    "source_revision_mismatch",
                    "source_identity_changed",
                    "decode_failed",
                    "unsupported_timestamp_quality",
                    "non_monotonic_timestamp",
                    "live_backpressure_drop",
                    "runtime_source_gap",
                }
                for issue in outcome.issues
            )
            failed_count = sum(
                issue.code
                in {
                    "input_ended_early",
                    "input_snapshot_mismatch",
                    "method_execution_failed",
                    "run_execution_failed",
                    "flush_contract_failed",
                }
                for issue in outcome.issues
            )
            if pending:
                writer.append_observations(
                    tuple(pending),
                    visited_count=outcome.visited_count,
                )
                pending.clear()
            stage = "result_checkpoint"
            writer.checkpoint_counts(
                visited_count=outcome.visited_count,
                gap_count=gap_count,
                failed_count=failed_count,
                requested_count=outcome.requested_count,
            )
            stage = "result_finalize"
            runtime_receipt = getattr(processor, "execution_receipt", None)
            if runtime_receipt:
                writer.write_runtime_receipt(dict(runtime_receipt))
            writer.finish(
                _STORED_STATUS[outcome.status], outcome.issues,
                duration_ms=outcome.duration_ms,
            )
            issue_codes = tuple(
                dict.fromkeys(issue.code for issue in outcome.issues)
            )
            sequence_logger.info(
                "Temporal result persisted: run_id=%s status=%s visited=%s "
                "requested=%s observations=%s empty_observations=%s "
                "output_kinds=%s gaps=%s failed=%s issue_count=%s "
                "issue_codes=%s",
                outcome.run_id,
                outcome.status.value,
                outcome.visited_count,
                outcome.requested_count,
                observation_count,
                empty_observation_count,
                tuple(sorted(output_kind_counts.items()))[:8],
                gap_count,
                failed_count,
                len(outcome.issues),
                issue_codes[:8],
            )
            return outcome
        except Exception as exc:
            sequence_logger.error(
                "Temporal execution or persistence failed: run_id=%s "
                "processor=%s stage=%s error_type=%s error=%s",
                applied_run_spec.run_id,
                applied_run_spec.processor_id,
                stage,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:1024],
            )
            if writer.record.status is StoredRunStatus.RUNNING:
                writer.finish(StoredRunStatus.FAILED)
            raise
        finally:
            writer.close()


def stable_input_snapshot_hash(run_spec: TemporalRunSpec) -> str:
    return _stable_hash(_input_snapshot_payload(run_spec))


def _input_snapshot_payload(run_spec: TemporalRunSpec) -> dict[str, object]:
    return {
        "snapshot_id": run_spec.input_snapshot.snapshot_id,
        "project_ref": (
            run_spec.project_binding.project_ref
            if run_spec.project_binding is not None
            else ""
        ),
        "project_generation": (
            run_spec.project_binding.project_generation
            if run_spec.project_binding is not None
            else None
        ),
        "timeline_id": run_spec.input_snapshot.timeline_id,
        "timeline_revision": run_spec.input_snapshot.timeline_revision,
        "entries": [
            {
                "sequence_number": entry.sequence_number,
                "source_frame_ref": entry.source_frame_ref.to_dict(),
                "timeline_placement": (
                    entry.timeline_placement.to_dict()
                    if entry.timeline_placement is not None
                    else None
                ),
            }
            for entry in run_spec.input_snapshot.entries
        ],
        "source_verification": thaw_json_value(run_spec.source_verification),
        "source_catalog": thaw_json_value(run_spec.source_catalog),
    }


def stable_config_hash(
    run_spec: TemporalRunSpec,
    execution_provenance: dict[str, object] | None = None,
    *,
    execution_recipe_hash: str = "",
) -> str:
    payload = {
        "processor_id": run_spec.processor_id,
        "params": dict(run_spec.params),
        "gap_policy": run_spec.gap_policy,
        "scope": run_spec.scope,
        "parameter_revision": run_spec.parameter_revision,
        "direction": run_spec.direction,
        "stride": run_spec.stride,
        "processing_scale": run_spec.processing_scale,
        "pre_roll_frames": run_spec.pre_roll_frames,
        "post_roll_frames": run_spec.post_roll_frames,
        "execution_definition": dict(run_spec.execution_definition),
        "authored_recipe_digest": run_spec.authored_recipe_digest,
        "compiled_plan_digest": run_spec.compiled_plan_digest,
        "capability_plan": dict(run_spec.capability_plan),
        "budget": run_spec.budget.to_dict(),
        "execution_provenance": dict(execution_provenance or {}),
    }
    if execution_recipe_hash:
        payload["execution_recipe_hash"] = str(execution_recipe_hash)
    return _stable_hash(payload)


def _stable_hash(payload: object) -> str:
    encoded = json.dumps(
        thaw_json_value(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = ["TemporalRunService", "stable_config_hash", "stable_input_snapshot_hash"]
