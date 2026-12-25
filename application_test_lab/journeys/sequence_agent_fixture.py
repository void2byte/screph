"""Private, independent evaluation of a model-authored temporal recipe."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil

from PIL import Image

MAX_QUALIFICATION_FRAMES = 10
_INPUT_FIELDS = frozenset({"format", "dataset", "sequence", "width", "height", "source_size",
                           "frame_paths", "frames", "frame_ids", "original_indices", "build_end",
                           "withheld_start", "license", "source_url", "archive_sha256"})
_FRAME_FIELDS = frozenset({"sequence_index", "source_frame", "path", "sha256"})


@dataclass(frozen=True)
class SequenceFixture:
    manifest: dict
    frame_paths: tuple[Path, ...]
    input_sha256: str
    source_size: tuple[int, int]
    build_end: int
    withheld_start: int


def materialize_sequence_fixture(manifest_path, output):
    """Copy verified input pixels only; the oracle is never a model artifact."""
    source = Path(manifest_path).resolve(strict=True)
    if source.stat().st_size > 128_000:
        raise ValueError("Sequence fixture manifest is too large")
    raw = source.read_bytes()
    payload = json.loads(raw)
    # The input manifest is copied into the model-accessible workspace. Never
    # transport arbitrary metadata (including evaluator boxes or oracle paths).
    if not isinstance(payload, dict) or set(payload) - _INPUT_FIELDS:
        raise ValueError("Sequence input manifest contains unsupported metadata")
    paths, rows = payload.get("frame_paths", ()), payload.get("frames", ())
    count = len(paths)
    if (payload.get("format") != "screph.agent-sequence-input.v1" or not 4 <= count <= MAX_QUALIFICATION_FRAMES
            or len(rows) != count or len(payload.get("frame_ids", ())) != count
            or len(payload.get("original_indices", ())) != count):
        raise ValueError("Choose a bounded sequence input fixture")
    if (any(not isinstance(value, str) or not value for value in paths)
            or len(set(paths)) != count
            or any(not isinstance(value, str) or not value for value in payload["frame_ids"])
            or len(set(payload["frame_ids"])) != count
            or any(type(value) is not int or value < 0 for value in payload["original_indices"])
            or len(set(payload["original_indices"])) != count):
        raise ValueError("Sequence frame identities must be unique and finite")
    size = tuple(payload.get("source_size", ()))
    if len(size) != 2 or any(type(value) is not int or not 1 <= value <= 4096 for value in size):
        raise ValueError("Invalid sequence source size")
    build, withheld = payload.get("build_end"), payload.get("withheld_start")
    if type(build) is not int or type(withheld) is not int or not 1 <= build < withheld == build + 1 < count:
        raise ValueError("The held-out interval must follow the construction interval")
    target = Path(output) / "sequence-input"
    target.mkdir()
    copied = []
    for index, (relative, row) in enumerate(zip(paths, rows)):
        if not isinstance(row, dict) or set(row) != _FRAME_FIELDS:
            raise ValueError("Sequence frame contains unsupported metadata")
        path = (source.parent / relative).resolve(strict=True)
        if (not path.is_relative_to(source.parent) or Path(relative).is_absolute()
                or path.suffix.lower() not in {".png", ".bmp", ".jpg", ".jpeg"}
                or path.stat().st_size > 8_000_000 or row.get("sequence_index") != index
                or row.get("path") != relative or row.get("source_frame") != payload["original_indices"][index]):
            raise ValueError("Invalid sequence fixture frame reference")
        if sha256(path.read_bytes()).hexdigest() != row.get("sha256"):
            raise ValueError("Sequence fixture frame hash changed")
        with Image.open(path) as image:
            if image.size != size:
                raise ValueError("Sequence fixture frame dimensions changed")
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        copied.append(destination)
    (target / "sequence.json").write_bytes(raw)
    return SequenceFixture(payload, tuple(copied), sha256(raw).hexdigest(), size, build, withheld)


def require_native_sequence_split(fixture):
    """Before inference, enforce the authorized three-sample construction split."""
    if len(fixture.frame_paths) != 10:
        raise ValueError("Native sequence qualification requires three construction and seven holdout frames")
    if fixture.build_end != 2 or fixture.withheld_start != 3:
        raise ValueError("Native sequence qualification requires exactly three construction frames")
    if len({path.parent for path in fixture.frame_paths}) != 1:
        raise ValueError("The native fixture must contain one finite image folder")


def flatten_observations(samples):
    """Preserve real observed/predicted/lost states and exact source identity."""
    return [{"frame_index": sample.timeline_frame_index, "sequence_number": sample.sequence_number,
             "source_frame_ref": observation.source_frame_ref.to_dict(), "entity_ref": observation.entity_ref,
             "output_kind": observation.output_kind, "state": observation.state, "empty": observation.empty,
             "geometry": _plain(observation.spatial_geometry)}
            for sample in samples for observation in sample.observations]


def evaluate_sequence_tracking(fixture, oracle_path, observations, frame_identities):
    """Score only held-out frames, after recipe freeze; never feed scores back."""
    path = Path(oracle_path).resolve(strict=True)
    if path.stat().st_size > 512_000:
        raise ValueError("Sequence oracle exceeds its evidence bound")
    raw = path.read_bytes()
    oracle = json.loads(raw)
    if (oracle.get("format") != "screph.agent-sequence-oracle.v1"
            or oracle.get("coordinate_space") != "source_image_px"
            or oracle.get("bbox_format") != "xywh_half_open"
            or oracle.get("evaluation_indices") != [fixture.withheld_start, len(fixture.frame_paths) - 1]):
        raise ValueError("Oracle protocol differs from the frozen fixture")
    expected, oracle_indices = {}, set()
    for row in oracle["observations"]:
        index = row["sequence_index"]
        if type(index) is not int or not 0 <= index < len(fixture.frame_paths) or index in oracle_indices:
            raise ValueError("Oracle frame index is invalid")
        oracle_indices.add(index)
        if row["source_frame"] != fixture.manifest["original_indices"][index] or row.get("object_id") != "1":
            raise ValueError("Oracle source/class identity is invalid")
        if _bbox({"bbox": row.get("visible_bbox")}) is None:
            raise ValueError("Oracle visible box is invalid")
        if index >= fixture.withheld_start:
            expected[index] = row
    if len(expected) != len(fixture.frame_paths) - fixture.withheld_start:
        raise ValueError("Oracle does not cover every withheld frame")
    grouped, identities_valid, coordinate_valid, predicted_count = {}, True, True, 0
    for row in observations:
        index = row.get("frame_index")
        if index not in expected or row.get("output_kind") not in {"track_observation", "track_mask_observation"}:
            continue
        identities_valid &= bool(frame_identities.get(index)) and row.get("source_frame_ref") == frame_identities[index]
        geometry = row.get("geometry") or {}
        box, size = _bbox(geometry), fixture.source_size
        # Empty/lost outputs may omit geometry. Every actual box must carry
        # the typed contract supplied by the temporal runner, at source size.
        if geometry or not row.get("empty"):
            coordinate_valid &= _source_box_contract(geometry, size)
        if box is not None:
            coordinate_valid &= 0 <= box[0] < box[0] + box[2] <= size[0] and 0 <= box[1] < box[1] + box[3] <= size[1]
        state = row.get("state", "")
        predicted_count += state in {"predicted", "prediction"}
        if row.get("empty") or state not in {"tracked", "observed", "keyframe"} or box is None:
            continue
        grouped.setdefault(index, []).append((row.get("entity_ref", ""), box))
    scores, tracks, centers = [], [], []
    ambiguous = 0
    for index, reference in sorted(expected.items()):
        candidates = grouped.get(index, ())
        if len(candidates) != 1 or not candidates[0][0]:
            scores.append(0.0)
            ambiguous += len(candidates) > 1
            continue
        identity, box = candidates[0]
        scores.append(_iou(box, reference["visible_bbox"]))
        tracks.append(identity)
        centers.append((box[0] + box[2] / 2, box[1] + box[3] / 2))
    mean_iou = sum(scores) / len(scores)
    coverage = sum(score >= .35 for score in scores) / len(scores)
    motion = math.dist(centers[0], centers[-1]) if len(centers) > 1 else 0.0
    consistent = bool(tracks) and len(set(tracks)) == 1
    passed = bool(identities_valid and coordinate_valid and consistent and not ambiguous
                  and mean_iou >= .40 and coverage >= .65 and motion >= 20)
    return {"passed": passed, "protocol": "lab.sequence-tracking.heldout.v1",
            "oracle_sha256": sha256(raw).hexdigest(), "frames": len(scores),
            "mean_visible_bbox_iou": round(mean_iou, 4), "iou_035_coverage": round(coverage, 4),
            "displacement_px": round(motion, 2), "single_track_identity": consistent,
            "source_identities_valid": identities_valid, "coordinate_contract_valid": coordinate_valid,
            "ambiguous_frames": ambiguous, "predicted_rows_excluded": predicted_count,
            "thresholds": {"mean_iou": .40, "iou_035_coverage": .65, "displacement_px": 20},
            "semantic_reference": "LASIESTA O_CL_01 object 1: moving car",
            "limitations": ["Visible-mask boxes evaluate partial occlusion; no disappearance/reacquisition assertion in this slice.",
                            "Predicted rows are excluded; tracker state labels alone cannot pass."]}


def _bbox(geometry):
    values = geometry.get("bbox")
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        return None
    if any(type(value) not in {int, float} or not math.isfinite(value) for value in values) or min(values[2:]) <= 0:
        return None
    return values


def _source_box_contract(geometry, size):
    contract = geometry.get("contract") or {}
    image_size = contract.get("image_size_px") or {}
    return bool(geometry.get("kind") == "bbox_xywh"
                and geometry.get("coordinate_space") == "source_image_px"
                and contract.get("space") == "source_image_px"
                and contract.get("units") == "px" and contract.get("origin") == "top_left"
                and image_size == {"width": size[0], "height": size[1]}
                and _bbox(geometry) is not None)


def _iou(a, b):
    if b is None:
        return 0.0
    overlap = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return overlap / (a[2] * a[3] + b[2] * b[3] - overlap)


def _plain(value):
    from collections.abc import Mapping
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value
