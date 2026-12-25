"""CV adapter for the isolated sequence-model contract.

The temporal service remains the run/artifact owner. SAM stages a bounded
offline range; its explicit staging receipts are separate from mask results.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import cv2
import numpy as np

from vision.sequence_models.assets import sequence_model_asset, sequence_model_assets
from vision.sequence_models.contracts import MAX_VIDEO_FRAMES, model_parameters
from ..contracts import TemporalExecutionCapability, TemporalObservation


class SequenceModelProcessor:
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self, contribution, environment):
        self.contribution = contribution
        self.processor_id = contribution.provider_id
        self.environment = environment
        self._config = None
        self._python_command = None
        self._session = None
        self._spool = None
        self._entries = []
        self._shape = None
        self._previous_ref = None
        self._segment = 0
        self._seen_tracks = set()
        self._artifact_writer = None
        self._stop = Event()
        self.execution_provenance = {}
        self.execution_receipt = {}

    def normalize_params(self, params):
        raw = dict(params or {})
        assets = tuple(a.model_id for a in sequence_model_assets(self.contribution.adapter_id))
        model_id = raw.pop("model_id", assets[0])
        if model_id not in assets:
            raise ValueError("sequence_model_incompatible_asset")
        device = raw.pop("device", "cpu")
        if device not in {"cpu", "cuda"}:
            raise ValueError("sequence_model_device_must_be_cpu_or_cuda")
        common = {}
        for key in ("seed_bbox", "track_id", "analysis_roi", "exclusion_masks"):
            if key in raw:
                common[key] = raw.pop(key)
        if common.get("analysis_roi") or common.get("exclusion_masks"):
            raise ValueError("sequence_model_requires_full_frame: clear analysis ROI and exclusion masks")
        # Method graph metadata belongs to the graph, not the ML adapter.
        for key in ("provider_id", "history_frames", "future_frames", "_processing_scale"):
            raw.pop(key, None)
        if "seed_bbox" in common:
            bbox = common["seed_bbox"]
            if (not isinstance(bbox, (list, tuple)) or len(bbox) != 4 or
                    any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in bbox) or
                    min(bbox[:2]) < 0 or min(bbox[2:]) <= 1):
                raise ValueError("sequence_model_seed_bbox_invalid")
            common["seed_bbox"] = [float(v) for v in bbox]
        if "track_id" in common:
            if not isinstance(common["track_id"], str) or not 1 <= len(common["track_id"]) <= 128:
                raise ValueError("sequence_model_track_id_invalid")
        return {"model_id": model_id, "device": device,
                **model_parameters(self.contribution.adapter_id, raw), **common}

    def prepare_execution(self, run_spec):
        params = self.normalize_params(dict(run_spec.params))
        if self.contribution.output_family == "mask":
            if run_spec.scope == "live" or run_spec.processing_scale != 1 or run_spec.gap_policy != "fail":
                raise ValueError("SAM2 requires an offline range, scale=1 and gap_policy=fail")
            if not 1 <= len(run_spec.input_snapshot.entries) <= MAX_VIDEO_FRAMES:
                raise ValueError(f"SAM2 supports 1..{MAX_VIDEO_FRAMES} selected frames per run")
            if "seed_bbox" not in params:
                raise ValueError("SAM2 requires a first-frame seed_bbox")
        config = self.environment.config(params["model_id"], self.contribution.adapter_id,
            params["device"], self._backend_params(params))
        path = Path(config.checkpoint_path)
        asset = sequence_model_asset(config.model_id)
        if not path.is_file() or path.stat().st_size != asset.size_bytes:
            raise ValueError(f"sequence_model_asset_missing_or_broken:{config.model_id}; install model in Sequence settings")
        self._python_command = self.environment.resolve_python(config.adapter_id)
        self._config = config
        dependencies = {"torch": "2.6.0", "torchvision": "0.21.0"}
        if config.adapter_id.startswith("ultralytics."):
            dependencies.update(ultralytics="8.3.181", lap="0.5.12")
        if config.adapter_id == "meta.sam2":
            dependencies["SAM-2"] = "1.0"
        self.execution_provenance = {
            **self.execution_provenance,
            "runtime_id": "ml.runtime", "runtime_version": "",
            "target": config.device, "dependency_versions": dependencies,
            "model_assets": [{"asset_id": asset.model_id, "filename": asset.filename,
                              "digest": asset.digest, "size_bytes": asset.size_bytes}],
            "worker_protocol": "screph.sequence-model-worker.v1",
            "model_parameters": dict(config.parameters),
        }
        if config.adapter_id == "meta.sam2":
            from vision.sequence_models.sam2_source_identity import UPSTREAM_COMMIT, WHEEL_SHA256
            self.execution_provenance.update(
                upstream_commit=UPSTREAM_COMMIT, source_wheel_sha256=WHEEL_SHA256,
                input_encoding="numeric JPEG, quality 100; BGR to RGB in predictor",
                seed_policy="bbox on first effective frame",
            )

    @staticmethod
    def _backend_params(params):
        return {k: v for k, v in params.items() if k not in {
            "model_id", "device", "seed_bbox", "track_id", "analysis_roi", "exclusion_masks"}}

    def bind_artifact_writer(self, writer):
        self._artifact_writer = writer

    def open(self, context):
        if self._config is None or self._python_command is None:
            raise RuntimeError("sequence_model_execution_not_prepared")
        self._params = self.normalize_params(dict(context.params))
        self._entries.clear()
        self._shape = None
        self._previous_ref = None
        self._segment = 0
        self._seen_tracks.clear()
        if self._stop.is_set():
            raise RuntimeError("sequence_model_cancelled_before_open")
        self._session = self.environment.create_session(self._config, python_command=self._python_command)
        try:
            if self._stop.is_set():
                self._session.request_stop("cancelled")
                raise RuntimeError("sequence_model_cancelled_before_open")
            self.execution_receipt = self._session.open()
            if self.contribution.output_family == "mask":
                if self._artifact_writer is None:
                    raise RuntimeError("sequence_mask_artifact_owner_missing")
                self._spool = TemporaryDirectory(prefix="screph-sequence-frames-")
        except BaseException:
            self.close("open_failed")
            raise

    def process(self, packet):
        if self._session is None or packet.image is None:
            raise RuntimeError("sequence model requires an open image packet")
        image = packet.image
        shape = image.shape[:2]
        if self._shape is not None and self._shape != shape:
            raise ValueError("sequence_model_frame_dimensions_changed")
        self._shape = shape
        if self.contribution.output_family == "mask":
            return self._stage(packet)
        output = self._session.process(image)
        if (output.get("width"), output.get("height")) != (shape[1], shape[0]):
            raise ValueError("sequence_model_output_geometry_mismatch")
        if self.contribution.output_family == "tracks":
            if output.get("kind") != "tracks":
                raise ValueError("sequence_model_output_kind_mismatch")
            return self._tracks(packet, output)
        if output.get("kind") != "flow":
            raise ValueError("sequence_model_output_kind_mismatch")
        return self._flow(packet, output)

    def _tracks(self, packet, output):
        observations = []
        rows = output.get("tracks")
        if not isinstance(rows, list) or len(rows) > int(self._params["max_detections"]):
            raise ValueError("sequence_model_track_count_invalid")
        for row in rows:
            track_id = f"segment_{self._segment}:{row['track_id']}"
            bbox = row["bbox_xywh"]
            if (len(bbox) != 4 or any(not math.isfinite(v) for v in bbox)
                    or min(bbox[2:]) < 0):
                raise ValueError("sequence_model_track_bbox_invalid")
            confidence = float(row["confidence"])
            if not math.isfinite(confidence) or not 0 <= confidence <= 1:
                raise ValueError("sequence_model_track_confidence_invalid")
            keyframe = track_id not in self._seen_tracks
            self._seen_tracks.add(track_id)
            observations.append(TemporalObservation(packet.sequence_number, packet.source_frame_ref,
                "track_observation", {**self._contract("screph.temporal.track_observation.bbox.v1"),
                    "track_id": track_id, "bbox": list(bbox), "confidence": confidence,
                    "state": "tracked", "keyframe": keyframe, "class_id": int(row["class_id"]),
                    "class_name": str(row["class_name"]), "entity_type": str(row["class_name"]),
                    "units": {"confidence": "ratio"}, "algorithm": self.contribution.adapter_id,
                    "with_reid": False}))
        if not observations:
            observations.append(TemporalObservation(packet.sequence_number, packet.source_frame_ref,
                "track_observation", {**self._contract("screph.temporal.track_observation.bbox.v1"),
                    "track_id": "", "bbox": [], "state": "empty", "confidence": 0.0,
                    "keyframe": False, "class_name": "", "units": {"confidence": "ratio"}}, empty=True))
        return tuple(observations)

    def _flow(self, packet, output):
        warmup = bool(output.get("empty"))
        payload = {**self._contract("screph.temporal.optical_flow_metric.v1"),
                   "warmup": warmup, "units": {"mean_magnitude": "px/frame", "max_magnitude": "px/frame",
                                                "mean_angle_radians": "rad"},
                   "vectors": output["vectors"],
                   "mean_magnitude": float(output.get("mean_magnitude", 0)),
                   "max_magnitude": float(output.get("max_magnitude", 0)),
                   "mean_angle_radians": float(output.get("mean_angle_radians", 0)),
                   "source_frame_ref": self._previous_ref,
                   "target_frame_ref": packet.source_frame_ref.to_dict(),
                   "displacement_interval": "previous_selected_frame_to_current_selected_frame"}
        self._previous_ref = packet.source_frame_ref.to_dict()
        return TemporalObservation(packet.sequence_number, packet.source_frame_ref,
                                   "optical_flow_metric", payload, empty=warmup)

    @staticmethod
    def _contract(schema):
        return {"schema_version": schema, "coordinate_space": "source_image_px", "clock_domain": "timeline_frame"}

    def _stage(self, packet):
        if len(self._entries) >= MAX_VIDEO_FRAMES:
            raise ValueError("sequence_mask_frame_limit_exceeded")
        if not self._entries:
            x, y, w, h = self._params["seed_bbox"]
            if x + w > self._shape[1] or y + h > self._shape[0]:
                raise ValueError("sequence_mask_seed_outside_frame")
        target = Path(self._spool.name) / f"{len(self._entries):06d}.jpg"
        if not cv2.imwrite(str(target), packet.image, [cv2.IMWRITE_JPEG_QUALITY, 100]):
            raise RuntimeError("sequence_mask_frame_staging_failed")
        self._entries.append((packet.sequence_number, packet.source_frame_ref))
        return TemporalObservation(packet.sequence_number, packet.source_frame_ref, "sequence_frame_staged",
            {**self._contract("screph.temporal.sequence_frame_staged.v1"), "state": "staged"}, empty=True)

    def flush(self):
        if self.contribution.output_family != "mask" or not self._entries:
            return
        iterator = self._session.segment_video(self._spool.name, self._params["seed_bbox"], len(self._entries))
        seen = set()
        try:
            for row in iterator:
                index = row["frame_index"]
                if type(index) is not int or not 0 <= index < len(self._entries) or index in seen:
                    raise ValueError("sequence_mask_frame_identity_invalid")
                seen.add(index)
                data = Path(row["mask_path"]).read_bytes()
                if len(data) != row["size_bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError("sequence_mask_output_integrity_failed")
                mask = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
                if mask is None or mask.shape != self._shape:
                    raise ValueError("sequence_mask_output_dimensions_invalid")
                h, w = mask.shape
                scale = min(1.0, 256 / max(h, w))
                thumbnail = cv2.resize(mask, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_NEAREST)
                ok, encoded = cv2.imencode(".png", thumbnail)
                if not ok:
                    raise RuntimeError("sequence_mask_thumbnail_failed")
                thumbnail_bytes = encoded.tobytes()
                artifact, thumb = self._artifact_writer((data, thumbnail_bytes))
                sequence_number, source_ref = self._entries[index]
                nonempty = bool(np.any(mask))
                yield TemporalObservation(sequence_number, source_ref, "track_mask_observation", {
                    **self._contract("screph.temporal.track_mask_observation.v1"),
                    "track_id": self._params.get("track_id", "track_1"), "state": "tracked" if nonempty else "lost",
                    "keyframe": index == 0, "artifact_ref": artifact["artifact_ref"],
                    "artifact_hash": artifact["digest"], "mask_byte_count": len(data),
                    "width": w, "height": h, "coverage_ratio": float(np.count_nonzero(mask) / mask.size),
                    "confidence": row["confidence"], "confidence_method": row["confidence_method"],
                    "thumbnail_artifact_ref": thumb["artifact_ref"], "thumbnail_artifact_hash": thumb["digest"],
                    "thumbnail_media_type": "image/png", "thumbnail_width": thumbnail.shape[1],
                    "thumbnail_height": thumbnail.shape[0], "thumbnail_byte_count": len(thumbnail_bytes),
                }, empty=not nonempty)
            if len(seen) != len(self._entries):
                raise ValueError("sequence_mask_output_coverage_incomplete")
        finally:
            iterator.close()

    def reset(self, reason):
        if self.contribution.output_family == "mask":
            raise RuntimeError("SAM2 cannot cross an input gap")
        self._session.reset("input_gap")
        self._previous_ref = None
        self._shape = None
        self._segment += 1
        self._seen_tracks.clear()

    def request_stop(self, reason="cancelled"):
        self._stop.set()
        session = self._session
        if session is not None:
            session.request_stop("cancelled")

    def close(self, reason):
        try:
            if self._session is not None:
                self._session.close("execution_finished")
        finally:
            if self._spool is not None:
                self._spool.cleanup()
                self._spool = None
            self._entries.clear()
            self._previous_ref = None
