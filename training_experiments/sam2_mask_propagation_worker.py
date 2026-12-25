"""One-shot isolated SAM 2.1 video-mask propagation worker."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import hashlib
import json
from pathlib import Path
import shutil
import sys

import numpy as np

from learning_data import BinaryInstanceMask

from .sam2_mask_propagation import (
    SAM2_CONFIG_FILE,
    SAM2_HIERA_TINY_ASSET,
    SAM2_MASK_PROPAGATION_PROVIDER_REF,
    SAM2_MASK_PROPAGATION_RESULT_FORMAT,
    SAM2_MASK_PROPAGATION_SPEC_FORMAT,
)
from .sam2_video_backend import Sam2VideoBackendSession
from .worker_protocol import write_worker_event

MAX_PROPAGATION_FRAMES = 201


class Sam2MaskPropagationWorkerError(RuntimeError):
    pass


def _await_owner_activation(token: str) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise Sam2MaskPropagationWorkerError(
            "SAM 2 worker was not activated by its exact owner"
        )


def _read_spec(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise Sam2MaskPropagationWorkerError(
            f"Cannot read SAM 2 propagation spec: {path}"
        ) from error
    required = {
        "format",
        "frames",
        "keyframe_index",
        "keyframe_mask_path",
        "model_path",
        "model_digest",
        "model_asset_id",
        "provider_ref",
        "config_file",
        "device",
        "forward_count",
        "reverse_count",
        "output_dir",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != required
        or payload.get("format") != SAM2_MASK_PROPAGATION_SPEC_FORMAT
        or payload.get("provider_ref") != SAM2_MASK_PROPAGATION_PROVIDER_REF
        or payload.get("model_asset_id") != SAM2_HIERA_TINY_ASSET.asset_id
        or payload.get("model_digest") != SAM2_HIERA_TINY_ASSET.digest
        or payload.get("config_file") != SAM2_CONFIG_FILE
        or payload.get("device") not in {"cpu", "cuda"}
    ):
        raise Sam2MaskPropagationWorkerError("Unsupported SAM 2 propagation spec")
    frames = payload.get("frames")
    if (
        not isinstance(frames, list)
        or not 2 <= len(frames) <= MAX_PROPAGATION_FRAMES
        or not all(isinstance(item, Mapping) for item in frames)
    ):
        raise Sam2MaskPropagationWorkerError(
            "SAM 2 propagation requires 2..201 ordered frames"
        )
    sample_ids: set[str] = set()
    dimensions: set[tuple[int, int]] = set()
    for frame in frames:
        if set(frame) != {
            "sample_id",
            "image_path",
            "content_sha256",
            "width",
            "height",
        }:
            raise Sam2MaskPropagationWorkerError(
                "SAM 2 frame input has an unsupported shape"
            )
        sample_id = str(frame.get("sample_id") or "")
        width = frame.get("width")
        height = frame.get("height")
        if (
            not sample_id
            or sample_id in sample_ids
            or not isinstance(frame.get("image_path"), str)
            or not str(frame["image_path"]).strip()
            or not _is_sha256(frame.get("content_sha256"))
            or isinstance(width, bool)
            or not isinstance(width, int)
            or width < 1
            or isinstance(height, bool)
            or not isinstance(height, int)
            or height < 1
        ):
            raise Sam2MaskPropagationWorkerError("SAM 2 frame input is invalid")
        sample_ids.add(sample_id)
        dimensions.add((width, height))
    if len(dimensions) != 1:
        raise Sam2MaskPropagationWorkerError(
            "SAM 2 propagation frames must have equal pixel dimensions"
        )
    keyframe_index = payload.get("keyframe_index")
    forward_count = payload.get("forward_count")
    reverse_count = payload.get("reverse_count")
    if (
        isinstance(keyframe_index, bool)
        or not isinstance(keyframe_index, int)
        or not 0 <= keyframe_index < len(frames)
        or isinstance(forward_count, bool)
        or not isinstance(forward_count, int)
        or not 0 <= forward_count <= len(frames) - keyframe_index - 1
        or isinstance(reverse_count, bool)
        or not isinstance(reverse_count, int)
        or not 0 <= reverse_count <= keyframe_index
        or forward_count + reverse_count < 1
    ):
        raise Sam2MaskPropagationWorkerError("SAM 2 propagation range is invalid")
    return payload


def stage_numeric_frame_aliases(
    frames: Sequence[Mapping[str, object]],
    destination: str | Path,
) -> tuple[Path, ...]:
    """Copy exact encoded bytes under names accepted by the pinned SAM 2 loader."""

    target_dir = Path(destination).resolve(strict=False)
    target_dir.mkdir(parents=True, exist_ok=False)
    staged: list[Path] = []
    for index, frame in enumerate(frames):
        source = Path(str(frame["image_path"])).resolve(strict=True)
        expected_digest = str(frame["content_sha256"])
        if _sha256_digest(source) != expected_digest:
            raise Sam2MaskPropagationWorkerError(
                f"SAM 2 frame changed after the run was prepared: {source}"
            )
        target = target_dir / f"{index:06d}.jpg"
        shutil.copyfile(source, target)
        staged.append(target)
    return tuple(staged)


def run_sam2_mask_propagation(spec: Mapping[str, object]) -> dict[str, object]:
    frames = tuple(spec["frames"])
    model_path = Path(str(spec["model_path"])).resolve(strict=True)
    if _sha256_digest(model_path) != SAM2_HIERA_TINY_ASSET.digest:
        raise Sam2MaskPropagationWorkerError(
            "SAM 2 checkpoint differs from the pinned model asset"
        )
    keyframe_mask = BinaryInstanceMask.from_bytes(
        Path(str(spec["keyframe_mask_path"])).resolve(strict=True).read_bytes()
    )
    width = int(frames[0]["width"])
    height = int(frames[0]["height"])
    if (keyframe_mask.width, keyframe_mask.height) != (width, height):
        raise Sam2MaskPropagationWorkerError(
            "SAM 2 keyframe mask dimensions do not match the video frames"
        )
    mask_array = (
        np.unpackbits(
            np.frombuffer(keyframe_mask.packed_bits, dtype=np.uint8),
            bitorder="little",
        )[: width * height]
        .reshape(height, width)
        .astype(bool, copy=False)
    )

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    staged_dir = output_dir / "frames"
    stage_numeric_frame_aliases(frames, staged_dir)
    session = Sam2VideoBackendSession()
    reason = "failed"
    try:
        session.open(
            {
                "model_path": model_path,
                "config_file": spec["config_file"],
                "device": spec["device"],
            }
        )
        observations = session.propagate_mask(
            staged_dir,
            keyframe_index=int(spec["keyframe_index"]),
            keyframe_mask=mask_array,
            forward_count=int(spec["forward_count"]),
            reverse_count=int(spec["reverse_count"]),
        )
        records: list[dict[str, object]] = []
        keyframe_index = int(spec["keyframe_index"])
        for observation in observations:
            frame = frames[observation.frame_index]
            direction = (
                "previous" if observation.frame_index < keyframe_index else "next"
            )
            record: dict[str, object] = {
                "frame_index": observation.frame_index,
                "sample_id": str(frame["sample_id"]),
                "direction": direction,
                "step_index": abs(observation.frame_index - keyframe_index),
                "confidence": observation.confidence,
            }
            if observation.mask is None:
                record["status"] = "empty_mask"
            else:
                indices = np.flatnonzero(observation.mask.reshape(-1))
                mask = BinaryInstanceMask.from_foreground_indices(
                    width=width,
                    height=height,
                    indices=(int(value) for value in indices),
                )
                mask_path = output_dir / f"mask-{observation.frame_index:06d}.scmask"
                mask_path.write_bytes(mask.to_bytes())
                record.update(
                    {
                        "status": "mask",
                        "mask_path": str(mask_path),
                        "mask_digest": _sha256_digest(mask_path),
                        "mask_area": mask.area,
                    }
                )
            records.append(record)
        reason = "completed"
        return {
            "format": SAM2_MASK_PROPAGATION_RESULT_FORMAT,
            "provider_ref": SAM2_MASK_PROPAGATION_PROVIDER_REF,
            "model_asset_id": SAM2_HIERA_TINY_ASSET.asset_id,
            "model_digest": SAM2_HIERA_TINY_ASSET.digest,
            "keyframe_index": keyframe_index,
            "records": records,
            "execution_provenance": dict(session.execution_provenance),
            "frame_staging": "exact-bytes-numeric-jpg-aliases",
        }
    finally:
        session.close(reason)


def _is_sha256(value: object) -> bool:
    text = str(value or "")
    return (
        len(text) == 71
        and text.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in text[7:])
    )


def _sha256_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--activation-token", required=True)
    args = parser.parse_args(argv)
    try:
        _await_owner_activation(args.activation_token)
        spec = _read_spec(args.spec.resolve(strict=True))
        result = run_sam2_mask_propagation(spec)
    except Exception as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        return 1
    write_worker_event(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "MAX_PROPAGATION_FRAMES",
    "Sam2MaskPropagationWorkerError",
    "run_sam2_mask_propagation",
    "stage_numeric_frame_aliases",
]
