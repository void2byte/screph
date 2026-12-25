"""Actual sequence adapters; imported only inside the selected ML interpreter."""
from __future__ import annotations

from contextlib import nullcontext, redirect_stdout
import hashlib
from importlib import metadata
from pathlib import Path
import platform
import shutil
import sys
from types import SimpleNamespace

from .contracts import MAX_FRAME_BYTES, MAX_VIDEO_FRAMES, SequenceModelError, bounded_int, finite_number


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_versions(adapter_id):
    expected = {"torch": "2.6.0", "torchvision": "0.21.0"}
    if adapter_id.startswith("ultralytics."):
        expected["ultralytics"] = "8.3.181"
        # Check before tracker imports: their missing-dependency path invokes autoinstall.
        if metadata.version("lap") != "0.5.12":
            raise SequenceModelError("managed lap version is incompatible")
    versions = {}
    for distribution, required in expected.items():
        actual = metadata.version(distribution)
        if actual.split("+", 1)[0] != required:
            raise SequenceModelError(f"managed {distribution} version is incompatible")
        versions[distribution] = actual
    if adapter_id == "meta.sam2":
        from .sam2_source_identity import verify_sam2_source
        distribution = metadata.distribution("SAM-2")
        verify_sam2_source(distribution)
        versions["SAM-2"] = distribution.version
    return versions


def create_backend(config, private_root):
    from .assets import sequence_model_asset

    asset = sequence_model_asset(config.model_id)
    if config.adapter_id not in asset.adapter_ids or config.checkpoint_sha256 != asset.sha256:
        raise SequenceModelError("configuration does not select an approved model asset")
    source = Path(config.checkpoint_path)
    if source.is_symlink() or not source.is_file() or source.stat().st_size != asset.size_bytes:
        raise SequenceModelError("checkpoint identity or size is incompatible")
    root = Path(private_root)
    # Load a private verified snapshot, so replacing the selected cache file cannot
    # change the checkpoint between verification and upstream loading.
    snapshot = root / asset.filename
    shutil.copyfile(source, snapshot)
    if snapshot.stat().st_size != asset.size_bytes or file_sha256(snapshot) != asset.sha256:
        raise SequenceModelError("checkpoint SHA-256 verification failed")
    versions = require_versions(config.adapter_id)
    import torch

    if config.device == "cuda" and not torch.cuda.is_available():
        raise SequenceModelError("selected CUDA device is unavailable")
    with redirect_stdout(sys.stderr):
        if config.adapter_id.startswith("ultralytics."):
            backend = YoloTrackingBackend(config, snapshot, root)
        elif config.adapter_id.startswith("torchvision."):
            backend = RaftBackend(config, snapshot)
        else:
            backend = Sam2Backend(config, snapshot)
    backend.provenance = {"adapter_id": config.adapter_id, "model_id": config.model_id,
                          "device": config.device, "checkpoint_sha256": asset.sha256,
                          "checkpoint_size_bytes": asset.size_bytes, "package_versions": versions,
                          "parameters": dict(config.parameters), "runtime_id": "managed_sequence_worker",
                          "runtime_interpreter": {"version": sys.version,
                              "implementation": sys.implementation.name,
                              "cache_tag": sys.implementation.cache_tag,
                              "system": platform.system(), "machine": platform.machine()}}
    if config.adapter_id == "meta.sam2":
        from .sam2_source_identity import UPSTREAM_COMMIT, WHEEL_SHA256, SOURCE_SHA256
        backend.provenance["source_identity"] = {"upstream_commit": UPSTREAM_COMMIT,
            "wheel_sha256": WHEEL_SHA256, "verified_source_files": len(SOURCE_SHA256)}
    return backend


class YoloTrackingBackend:
    def __init__(self, config, checkpoint, private_root):
        from training_experiments.ultralytics_training import import_ultralytics, load_provider_model
        _, yolo, rtdetr = import_ultralytics(private_root)
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.trackers.bot_sort import BOTSORT

        self.config = config
        self.model = load_provider_model(yolo, rtdetr, checkpoint, architecture=config.model_id, task="detect")
        args = dict(config.parameters)
        args.update(fuse_score=True, gmc_method="sparseOptFlow", proximity_thresh=0.5,
                    appearance_thresh=0.25, with_reid=False, model="auto")
        self.tracker = (BOTSORT if config.adapter_id.endswith("botsort") else BYTETracker)(
            SimpleNamespace(**args), frame_rate=args["frame_rate"])

    def process(self, image):
        p = self.config.parameters
        result = self.model.predict(image, device="0" if self.config.device == "cuda" else "cpu",
                                    conf=p["confidence"], iou=p["iou"], imgsz=p["image_size"],
                                    max_det=p["max_detections"], verbose=False, save=False)[0]
        rows = self.tracker.update(result.boxes.cpu().numpy(), image)
        tracks = []
        for row in rows:
            x1, y1, x2, y2, identity, confidence, class_id, _ = row
            tracks.append({"track_id": str(int(identity)), "bbox_xywh": [float(x1), float(y1), float(x2-x1), float(y2-y1)],
                           "confidence": float(confidence), "class_id": int(class_id),
                           "class_name": str(result.names[int(class_id)]), "state": "tracked"})
        return {"kind": "tracks", "width": image.shape[1], "height": image.shape[0], "tracks": tracks,
                "with_reid": False}

    def reset(self, reason):
        self.tracker.reset()

    def close(self):
        self.tracker.reset()
        self.model = None


class RaftBackend:
    def __init__(self, config, checkpoint):
        import torch
        from torchvision.models.optical_flow import raft_large, raft_small

        self.config = config
        builder = raft_small if config.model_id == "raft-small" else raft_large
        self.model = builder(weights=None, progress=False)
        self.model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True), strict=True)
        self.model.to(config.device).eval()
        self.previous = None
        self.previous_shape = None

    def process(self, image):
        import numpy as np
        import torch
        import torch.nn.functional as functional

        h, w = image.shape[:2]
        # RAFT correlation pyramid needs >=128 pixels and dimensions divisible by 8.
        padded_h, padded_w = max(128, (h+7)//8*8), max(128, (w+7)//8*8)
        if padded_h * padded_w * 3 > MAX_FRAME_BYTES:
            raise SequenceModelError("RAFT padded frame exceeds its pixel budget")
        tensor = torch.from_numpy(np.ascontiguousarray(image[:, :, ::-1])).permute(2, 0, 1).unsqueeze(0)
        tensor = tensor.to(device=self.config.device, dtype=torch.float32) / 127.5 - 1.0
        tensor = functional.pad(tensor, (0, padded_w-w, 0, padded_h-h), mode="replicate")
        previous = self.previous
        self.previous = tensor
        previous_shape = self.previous_shape
        self.previous_shape = (h,w)
        if previous is None or previous_shape != (h,w):
            return {"kind": "flow", "width": w, "height": h, "empty": True, "vectors": [],
                    "padded_width": padded_w, "padded_height": padded_h}
        with torch.inference_mode():
            flow = self.model(previous, tensor, num_flow_updates=self.config.parameters["num_flow_updates"])[-1]
        field = flow[0, :, :h, :w].detach().float().cpu().numpy()
        return flow_prediction(field, self.config.parameters, padded_width=padded_w, padded_height=padded_h)

    def reset(self, reason):
        self.previous = None
        self.previous_shape = None

    def close(self):
        self.previous = self.model = None


def flow_prediction(field, parameters, **dimensions):
    """Metrics remain in processed pixels; caller owns source-coordinate mapping."""
    import numpy as np

    if field.ndim != 3 or field.shape[0] != 2 or not np.isfinite(field).all():
        raise SequenceModelError("RAFT returned an invalid flow field")
    dx, dy = field
    magnitude = np.hypot(dx, dy)
    h, w = dx.shape
    mean_dx, mean_dy = float(dx.mean()), float(dy.mean())
    vectors = []
    step, limit = parameters["grid_step"], parameters["max_vectors"]
    if limit:
        for y in range(step//2, h, step):
            for x in range(step//2, w, step):
                vectors.append({"x": x, "y": y, "dx": float(dx[y,x]), "dy": float(dy[y,x])})
                if len(vectors) == limit:
                    break
            if len(vectors) == limit:
                break
    return {"kind": "flow", "width": w, "height": h, "empty": False,
            "mean_dx": mean_dx, "mean_dy": mean_dy, "mean_magnitude": float(magnitude.mean()),
            "max_magnitude": float(magnitude.max()), "mean_angle_radians": float(np.arctan2(mean_dy, mean_dx)),
            "vectors": vectors, "coordinate_space": "processed_pixels", **dimensions}


class Sam2Backend:
    def __init__(self, config, checkpoint):
        from sam2.build_sam import build_sam2_video_predictor
        self.config = config
        self.predictor = build_sam2_video_predictor("configs/sam2.1/sam2.1_hiera_t.yaml", str(checkpoint),
                                                   device=config.device, apply_postprocessing=True)
        self.state = None

    def process(self, image):
        raise SequenceModelError("SAM2 requires a frozen offline video and bbox prompt")

    def segment_video(self, video_dir, seed_bbox_xywh, frame_count, output_dir):
        import cv2
        import numpy as np
        import torch

        bounded_int(frame_count, "frame_count", 1, MAX_VIDEO_FRAMES)
        source = Path(video_dir)
        expected = [source / f"{index:06d}.jpg" for index in range(frame_count)]
        if set(source.iterdir()) != set(expected) or any(path.is_symlink() or not path.is_file() for path in expected):
            raise SequenceModelError("SAM2 expects only the frozen numeric JPEG frames")
        directory = Path(output_dir).parent / "frozen-video"
        directory.mkdir(exist_ok=False)
        shape = None
        total_bytes = total_pixels = 0
        frame_hashes = []
        for path in expected:
            total_bytes += path.stat().st_size
            if path.stat().st_size > MAX_FRAME_BYTES or total_bytes > 512*1024*1024:
                raise SequenceModelError("SAM2 encoded frame exceeds its byte budget")
            snapshot = directory / path.name
            shutil.copyfile(path, snapshot)
            image = cv2.imread(str(snapshot))
            if image is None or image.size > MAX_FRAME_BYTES or (shape is not None and image.shape != shape):
                raise SequenceModelError("SAM2 frames must have equal bounded decoded dimensions")
            total_pixels += image.size
            if total_pixels > 512*1024*1024:
                raise SequenceModelError("SAM2 video exceeds its total decoded pixel budget")
            frame_hashes.append(file_sha256(snapshot))
            shape = image.shape
        h, w = shape[:2]
        if type(seed_bbox_xywh) not in (list, tuple) or len(seed_bbox_xywh) != 4:
            raise ValueError("seed_bbox_xywh must contain four numbers")
        x, y, bw, bh = [finite_number(v, "seed_bbox_xywh", 0, max(w,h)) for v in seed_bbox_xywh]
        if bw <= 0 or bh <= 0 or x+bw > w or y+bh > h:
            raise ValueError("SAM2 seed bbox must lie inside the first frame")
        output = Path(output_dir)
        autocast = torch.autocast("cuda", dtype=torch.bfloat16) if self.config.device == "cuda" else nullcontext()
        with torch.inference_mode(), autocast:
            self.state = self.predictor.init_state(video_path=str(directory), offload_video_to_cpu=True,
                                                   offload_state_to_cpu=False, async_loading_frames=False)
            self.predictor.add_new_points_or_box(inference_state=self.state, frame_idx=0,
                                                  obj_id="screph-selected-instance", box=np.array([x,y,x+bw,y+bh],dtype=np.float32))
            count = 0
            for index, identities, logits in self.predictor.propagate_in_video(self.state, start_frame_idx=0,
                                                                            max_frame_num_to_track=frame_count-1, reverse=False):
                if int(index) != count or count >= frame_count:
                    raise SequenceModelError("SAM2 returned unexpected frame order")
                values = logits[list(identities).index("screph-selected-instance")].detach().float().cpu().numpy().squeeze(axis=0)
                if values.shape != (h,w) or not np.isfinite(values).all():
                    raise SequenceModelError("SAM2 returned incompatible mask logits")
                mask = values > 0
                confidence = float((1/(1+np.exp(-np.clip(values[mask],-30,30)))).mean()) if mask.any() else 0.0
                path = output / f"mask-{count:06d}.png"
                if not cv2.imwrite(str(path), mask.astype(np.uint8)*255):
                    raise SequenceModelError("SAM2 mask encoding failed")
                yield {"frame_index": count, "mask_path": str(path), "sha256": file_sha256(path),
                       "size_bytes": path.stat().st_size, "width": w, "height": h,
                       "coverage": float(mask.mean()), "confidence": confidence,
                       "input_sha256": frame_hashes[count],
                       "confidence_method": "mean_foreground_sigmoid_mask_logit_uncalibrated"}
                count += 1
            if count != frame_count:
                raise SequenceModelError("SAM2 did not return all frozen frames")
        self.reset("completed")

    def reset(self, reason):
        if self.state is not None:
            self.predictor.reset_state(self.state)
        self.state = None

    def close(self):
        self.reset("closed")
        self.predictor = None
