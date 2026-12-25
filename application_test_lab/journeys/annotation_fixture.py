"""Small attributed image fixture, copied into the disposable Lab workspace."""

from hashlib import sha256
import json
from pathlib import Path
import shutil

from PySide6.QtGui import QImage
from utils.app_paths import get_resource_file


def materialize_fixture(workspace, output, selected=""):
    workspace = Path(workspace).resolve()
    source = Path(selected).resolve() if selected else get_resource_file(
        "application_test_lab", "fixtures", "agent_annotation"
    ).resolve()
    if selected and not source.is_relative_to(workspace):
        raise ValueError("Annotation fixture must be inside the disposable workspace")
    manifest_path = source / "manifest.json"
    if manifest_path.stat().st_size > 64000:
        raise ValueError("Annotation fixture manifest is too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != "screph.agent-annotation-demo.v1" or len(manifest["images"]) != 2:
        raise ValueError("Choose the two-image annotation fixture")
    classes = manifest["classes"]
    if not 1 <= len(classes) <= 8 or len(set(classes)) != len(classes) or any(
        not isinstance(name, str) or not 1 <= len(name) <= 160 for name in classes
    ):
        raise ValueError("Invalid annotation fixture classes")
    target = Path(output) / "images"
    target.mkdir()
    for row in manifest["images"]:
        name = row["file"]
        image_path = (source / name).resolve(strict=True)
        if Path(name).name != name or not image_path.is_relative_to(source) or image_path.stat().st_size > 8_000_000:
            raise ValueError("Invalid annotation fixture image path")
        if sha256(image_path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Annotation fixture image integrity check failed")
        image = QImage(str(image_path))
        if image.isNull() or (image.width(), image.height()) != (row["width"], row["height"]):
            raise ValueError("Annotation fixture image dimensions changed")
        expected = row["expected_objects"]
        if not 1 <= len(expected) <= 20:
            raise ValueError("Invalid reference object count")
        for obj in expected:
            x1, y1, x2, y2 = obj["bounds"]
            if obj["class"] not in classes or not (0 <= x1 < x2 <= image.width() and 0 <= y1 < y2 <= image.height()):
                raise ValueError("Invalid reference object")
        shutil.copy2(image_path, target / name)
    shutil.copy2(manifest_path, target / "manifest.json")
    shutil.copy2(source / "NOTICE.md", target / "NOTICE.md")
    return target, manifest


def region_matches(regions, names, expected):
    """Coarse independent localization check; references never enter a prompt."""
    unmatched = list(regions)
    scores = []
    for reference in expected:
        ax, ay, bx, by = reference["bounds"]
        choices = []
        for region in unmatched:
            if names[region.class_id] != reference["class"]:
                continue
            b = region.bounds
            intersection = max(0, min(bx, b.right)-max(ax, b.left)) * max(0, min(by, b.bottom)-max(ay, b.top))
            union = (bx-ax)*(by-ay) + b.width*b.height - intersection
            choices.append((intersection/union if union else 0, region))
        if not choices:
            scores.append(0)
            continue
        score, best = max(choices, key=lambda item: item[0])
        scores.append(round(score, 4))
        unmatched.remove(best)
    return len(regions) == len(expected) and all(score >= .35 for score in scores), scores


def proposals_by_frame(owner, artifacts, *, frame_count):
    """Use Capture's immutable source evidence, independent of completion order."""
    from learning_data.source_evidence import parse_source_evidence_link

    ordered = {}
    for sample in owner._plan.samples:
        evidence = parse_source_evidence_link(sample.source_ref)
        if evidence is None or artifacts.current_digest(evidence.artifact_ref) != evidence.content_sha256:
            raise ValueError("Annotation source evidence is missing or changed")
        manifest = artifacts.load_json(evidence.artifact_ref)
        frame = next(row for row in manifest["frames"] if row["entry_id"] == evidence.entry_id)
        index = frame["timeline_placement"]["timeline_frame_index"]
        if type(index) is not int or index not in range(frame_count) or index in ordered:
            raise ValueError("Unexpected annotation timeline source")
        ordered[index] = owner._results[sample.sample_id]
    if len(ordered) != frame_count or len(owner._results) != frame_count:
        raise ValueError("Annotation results do not cover the selected timeline")
    return tuple(ordered[index] for index in range(frame_count))
