"""Bounded real-frame dataset evidence; no model, oracle or GUI authority.

The visual proposals below are a local test seam. They must never be reported as
an embedded Agent's inference. Dataset mutations remain with the Learning owners.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from PIL import Image

from .sequence_agent_fixture import materialize_sequence_fixture


@dataclass(frozen=True)
class DatasetSequenceInput:
    frame_paths: tuple[Path, ...]
    sample_indices: tuple[int, ...]
    original_indices: tuple[int, ...]
    input_sha256: str
    source_size: tuple[int, int]
    manifest: dict


def materialize_dataset_sequence(manifest_path, output, *, sample_indices=tuple(range(8))):
    """Verify <=10 input frames and create lossless PNGs, without reading GT."""
    source = Path(manifest_path).resolve(strict=True)
    if source.stat().st_size > 128_000:
        raise ValueError("Dataset sequence manifest is too large")
    payload = json.loads(source.read_bytes())
    count = len(payload.get("frame_paths", ()))
    indices = tuple(sample_indices)
    if not 8 <= count <= 10:
        raise ValueError("Dataset qualification requires 8..10 real input frames")
    if (not 6 <= len(indices) <= 10 or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < count for index in indices)
            or indices != tuple(sorted(indices))):
        raise ValueError("Choose 6..10 ordered distinct source frames")
    fixture = materialize_sequence_fixture(source, output)
    target = Path(output) / "sequence-png"
    target.mkdir()
    paths = []
    for index, path in enumerate(fixture.frame_paths):
        destination = target / f"{payload['sequence']}-{payload['original_indices'][index]}.png"
        with Image.open(path) as original:
            original.convert("RGB").save(destination)
        with Image.open(path) as original, Image.open(destination) as copied:
            if original.convert("RGBA").tobytes() != copied.convert("RGBA").tobytes():
                raise ValueError("Converted PNG pixels differ from the real input")
        paths.append(destination)
    return DatasetSequenceInput(
        tuple(paths), indices, tuple(payload["original_indices"]),
        fixture.input_sha256, fixture.source_size, payload,
    )


def local_visual_proposals(fixture, *, seed_box, template_box, search_margin=40):
    """Track a visually chosen seed using pixels only, for a local transport seam.

    A human/test author supplies both seed and template; no oracle is opened.
    This checks data plumbing, not annotation-model quality or CV qualification.
    """
    import cv2

    if type(search_margin) is not int or not 1 <= search_margin <= 128:
        raise ValueError("Bound the local template search explicitly")
    width, height = fixture.source_size
    for box in (seed_box, template_box):
        if (len(box) != 4 or any(type(value) is not int for value in box)
                or not 0 <= box[0] < box[0] + box[2] <= width
                or not 0 <= box[1] < box[1] + box[3] <= height):
            raise ValueError("Choose source-pixel boxes inside the real image")
    first = cv2.imread(str(fixture.frame_paths[0]), cv2.IMREAD_GRAYSCALE)
    if first is None or first.shape != (height, width):
        raise ValueError("Local proposal seed image changed")
    tx, ty, tw, th = template_box
    template = first[ty:ty + th, tx:tx + tw]
    left, top = max(0, tx - search_margin), max(0, ty - search_margin)
    right, bottom = min(width, tx + tw + search_margin), min(height, ty + th + search_margin)
    proposals = {}
    for index in fixture.sample_indices:
        pixels = cv2.imread(str(fixture.frame_paths[index]), cv2.IMREAD_GRAYSCALE)
        if pixels is None or pixels.shape != (height, width):
            raise ValueError("Local proposal input changed")
        scores = cv2.matchTemplate(pixels[top:bottom, left:right], template, cv2.TM_CCOEFF_NORMED)
        _, _, _, location = cv2.minMaxLoc(scores)
        dx, dy = left + location[0] - tx, top + location[1] - ty
        x, y, w, h = seed_box
        x1, y1 = max(0, x + dx), max(0, y + dy)
        x2, y2 = min(width, x + dx + w), min(height, y + dy + h)
        if x1 >= x2 or y1 >= y2:
            raise ValueError("Local proposal left the source image")
        proposals[index] = (x1, y1, x2 - x1, y2 - y1)
    return proposals


def publish_dataset_evidence(store, artifacts, output, *, input_fixture,
                             acceptance_actor="test-human-review-seam"):
    """Publish exact portable owner snapshots and honest single-group blockers."""
    from learning_data import (
        DetectionVersionError, DetectionVersionRequest, export_detection_yolo,
        freeze_dataset_catalog, freeze_detection_version, write_detection_coco,
    )
    from project_core import ArtifactSnapshotCollector, export_frozen_project_snapshot

    root = Path(output)
    root.mkdir(parents=True, exist_ok=True)
    before = store.revision
    samples = store.list_samples(limit=100)
    groups = set()
    sample_rows = []
    from learning_data.source_evidence import parse_source_evidence_link
    for sample in samples:
        source = parse_source_evidence_link(sample.source_ref)
        groups.add(source.split_group_id)
        media = artifacts.resolve_ref(sample.artifact_ref)
        if "sha256:" + sha256(media.read_bytes()).hexdigest() != sample.content_sha256:
            raise ValueError("Managed dataset media changed before publication")
        sample_rows.append({
            "sample_id": sample.sample_id, "content_sha256": sample.content_sha256,
            "artifact_ref": sample.artifact_ref, "source_ref": sample.source_ref,
            "split_group_id": source.split_group_id,
            "review_state": sample.state.review_state.value,
            "objects": [{"object_id": item.object_id, "class_id": item.class_id,
                         "bbox": item.bounds.to_bbox_payload(), "source_ref": item.source_ref}
                        for item in store.list_objects(sample.sample_id)],
        })
    if len(groups) != 1 or len(samples) != len(input_fixture.sample_indices):
        raise ValueError("Expected reviewed samples from one exact real sequence")
    coco = write_detection_coco(store, root / "annotations.coco.json")
    yolo = export_detection_yolo(store, artifacts, root / "yolo")
    scope = artifacts.root_dir.parent
    def freeze(context):
        return freeze_dataset_catalog(scope, context,
                                      ArtifactSnapshotCollector(artifacts, context.artifacts))
    snapshot = export_frozen_project_snapshot(
        root / "frozen-project", project_id="00000000-0000-4000-8000-000000000930",
        module_freezers=(freeze,),
    )
    try:
        freeze_detection_version(DetectionVersionRequest(
            str(store.database_path), str(artifacts.root_dir),
            store.draft_id.split(":", 1)[1], before, 0.2, 0.1, 930,
        ))
    except DetectionVersionError as error:
        blocker = str(error)
        if "two independent source groups" not in blocker:
            raise
    else:
        raise AssertionError("A correlated single sequence must not become train-ready")
    if store.revision != before:
        raise ValueError("Read-only dataset publication mutated the draft")
    report = {
        "format": "screph.agent-sequence-dataset-qualification.v1",
        "route": "local_adapter_controller_qualification",
        "native_model_executed": False,
        "proposal_author": "local_pixel_template_matching_test_seam",
        "acceptance_actor": acceptance_actor,
        "human_approval_claimed": False,
        "input_sha256": input_fixture.input_sha256,
        "original_frame_indices": [input_fixture.original_indices[i] for i in input_fixture.sample_indices],
        "dataset_id": store.draft_id, "revision": before,
        "classes": [{"class_id": row.class_id, "name": row.name} for row in store.list_classes()],
        "sample_count": len(samples), "object_count": sum(len(row["objects"]) for row in sample_rows),
        "samples": sample_rows,
        "portable_export": {"coco": str(coco), "yolo_manifest": yolo.manifest_path},
        "frozen_project": {"path": snapshot.project_path, "digest": snapshot.project_digest,
                           "snapshot_manifest": snapshot.snapshot_manifest_path},
        "training_dataset_version": {"status": "blocked", "reason": blocker},
    }
    path = root / "qualification.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
