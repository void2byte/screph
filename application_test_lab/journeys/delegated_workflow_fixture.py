"""Read-only two-image fixture and independent semantic markup evaluator.

Reference rectangles are test data. They are never included in the Agent task
or in its image attachment. Validation pixels are withheld from the Agent
until its first-image result has been frozen.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil

from PySide6.QtGui import QImage


FORMAT = "screph.agent-ui-transfer.v1"
REGIONS = ("navigation", "address", "search", "file_area", "column_headers")
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_777_216
MAX_MANIFEST_BYTES = 64 * 1024
MAX_PROJECT_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class FixtureImage:
    role: str
    path: Path
    sha256: str
    width: int
    height: int
    references: dict[str, tuple[float, float, float, float]]


def materialize_delegated_fixture(source_directory: str, output: Path) -> dict[str, FixtureImage]:
    """Validate an explicit source fixture, then copy only its PNGs to the Lab run."""
    if not source_directory.strip():
        raise ValueError("An explicit fixture_directory is required")
    source = Path(source_directory).resolve(strict=True)
    if not source.is_dir():
        raise ValueError("fixture_directory must be a directory")
    manifest_path = source / "manifest.json"
    if not manifest_path.is_file() or manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("A bounded fixture manifest.json is required")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT or not isinstance(manifest.get("images"), list):
        raise ValueError("Unsupported delegated UI fixture manifest")
    rows = manifest["images"]
    if len(rows) != 2 or {row.get("role") for row in rows if isinstance(row, dict)} != {"construction", "validation"}:
        raise ValueError("Fixture needs one construction and one validation image")
    target = output / "fixtures"
    target.mkdir(parents=True, exist_ok=False)
    images: dict[str, FixtureImage] = {}
    for row in rows:
        role = row["role"]
        name = row.get("file")
        if not isinstance(name, str) or Path(name).name != name or not name.lower().endswith(".png"):
            raise ValueError("Fixture images must be simple PNG filenames")
        path = (source / name).resolve(strict=True)
        if not path.is_relative_to(source) or path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("Fixture image escapes its source or exceeds the size limit")
        digest = sha256(path.read_bytes()).hexdigest()
        if digest != row.get("sha256"):
            raise ValueError(f"Fixture image digest changed: {role}")
        image = QImage(str(path))
        width, height = row.get("width"), row.get("height")
        if (image.isNull() or type(width) is not int or type(height) is not int
                or width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS
                or (image.width(), image.height()) != (width, height)):
            raise ValueError(f"Fixture image dimensions changed: {role}")
        references = _references(row.get("references"), width, height)
        if role == "construction":
            copied = target / name
            shutil.copy2(path, copied)
            if sha256(copied.read_bytes()).hexdigest() != digest:
                raise ValueError("Construction image changed while being copied")
            path = copied
        images[role] = FixtureImage(role, path, digest, width, height, references)
    return images


def release_validation_fixture(image: FixtureImage, output: Path) -> FixtureImage:
    """Make held-out pixels available only after the model artifact is frozen."""
    if image.role != "validation":
        raise ValueError("Only the held-out validation image may be released")
    target = output / "fixtures" / image.path.name
    if target.exists():
        raise ValueError("Validation image was released more than once")
    if sha256(image.path.read_bytes()).hexdigest() != image.sha256:
        raise ValueError("Validation image changed before release")
    shutil.copy2(image.path, target)
    if sha256(target.read_bytes()).hexdigest() != image.sha256:
        raise ValueError("Validation image changed while being copied")
    return FixtureImage(image.role, target, image.sha256, image.width, image.height, image.references)


def verify_fixture_image(image: FixtureImage) -> None:
    """Keep the original PNG identity authoritative throughout execution."""
    if (not image.path.is_file() or image.path.stat().st_size > MAX_IMAGE_BYTES
            or sha256(image.path.read_bytes()).hexdigest() != image.sha256):
        raise ValueError(f"Fixture image changed during qualification: {image.role}")


def freeze_saved_cv_bindings(project_path: str, output: Path | None = None) -> dict:
    """Snapshot only genuine persisted bindings; this creates no CV recipe."""
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path

    path = safe_project_path(project_path)
    if not path.is_file() or path.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("Saved CV project is missing or too large")
    payload, project_digest = read_project_document(path)
    if payload.get("json_role") != "canonical_project" or not isinstance(payload.get("gui_elements"), list):
        raise ValueError("Saved CV project is not canonical")
    bound = []
    for row in payload["gui_elements"]:
        if not isinstance(row, dict):
            raise ValueError("Saved CV project has an invalid element")
        properties = row.get("properties") or {}
        if not isinstance(properties, dict):
            raise ValueError("Saved CV project has invalid element properties")
        raw = properties.get(PROPERTY_KEY)
        if raw is None:
            continue
        binding = validate_binding(raw)
        digest = sha256(json.dumps(binding, sort_keys=True, separators=(",", ":"),
                                   ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
        identity = str(row.get("id") or "")
        if not identity:
            raise ValueError("Saved CV binding has no stable subject ID")
        bound.append({"subject_id": identity, "subject_uuid": str(row.get("uuid_val") or ""),
                      "name": str(row.get("name") or "").strip().casefold(),
                      "binding_sha256": digest, "mode": binding["mode"],
                      "ui_mode": binding["ui_mode"], "full_image": binding["full_image"]})
    if not bound or len(bound) > 20 or len({row["subject_id"] for row in bound}) != len(bound):
        raise ValueError("Saved CV project has no bounded set of stable bindings")
    frozen_path = path
    if output is not None:
        destination = output / "frozen-cv"
        destination.mkdir(exist_ok=False)
        frozen_path = destination / path.name
        shutil.copy2(path, frozen_path)
        if read_project_document(frozen_path)[1] != project_digest:
            raise ValueError("Saved CV project changed while freezing")
    return {"project_path": str(frozen_path), "saved_project_path": str(path),
            "project_sha256": project_digest,
            "project_id": str((payload.get("project_info") or {}).get("project_id") or ""),
            "bindings": bound}


def runtime_semantic_regions(observations: list[dict], frozen: dict,
                             *, width: int, height: int, frame_sha256: str) -> dict:
    """Accept owner boundaries with exact lineage, without consulting the oracle.

    Semantic labels belong to method output or a named bound subject with one
    boundary. Choosing an output by nearest reference rectangle would leak the
    evaluator's answer into the program, so ambiguous outputs remain failures.
    """
    bindings = {row["subject_id"]: row for row in frozen["bindings"]}
    candidates, issues, accepted, unmapped = {}, [], [], []
    for observation in observations:
        subject = bindings.get(observation.get("subject_id"))
        if (subject is None or observation.get("status") != "ok"
                or observation.get("project_sha256") != frozen["project_sha256"]
                or observation.get("project_id") != frozen["project_id"]
                or observation.get("binding_sha256") != subject["binding_sha256"]
                or observation.get("frame_sha256") != frame_sha256
                or observation.get("frame_size_px") != {"w": width, "h": height}
                or observation.get("coordinate_mapping") != "identity"
                or observation.get("input_scope") != "full_frame"
                or observation.get("input_roi_xyxy") != [0, 0, width, height]):
            issues.append({"subject_id": observation.get("subject_id", ""), "code": "runtime_provenance_or_scope_invalid"})
            continue
        eligible = []
        for row in observation.get("source_regions", ()):
            if not isinstance(row, dict) or row.get("origin") not in {"detection", "contour", "element"}:
                continue
            # OCR-only extent and a whole-frame mask are not a boundary detector.
            if row.get("label") == "text_anchor_region":
                continue
            provenance = row.get("provenance") or {}
            box = row.get("bbox_xyxy")
            if (row.get("coordinate_space") != "screenshot_raw_px"
                    or provenance.get("runtime_frame_sha256") != frame_sha256
                    or provenance.get("project_id") != frozen["project_id"]
                    or provenance.get("subject_id") != subject["subject_id"]
                    or provenance.get("input_roi_xyxy") != [0, 0, width, height]
                    or not isinstance(box, (list, tuple)) or len(box) != 4
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in box)):
                issues.append({"subject_id": subject["subject_id"], "code": "candidate_provenance_or_geometry_invalid"})
                continue
            left, top, right, bottom = box
            if not (0 <= left < right <= width and 0 <= top < bottom <= height) or list(box) == [0, 0, width, height]:
                continue
            eligible.append(row)
        for row in eligible:
            labels = {str(row.get(key) or "").strip().casefold()
                      for key in ("name", "label", "role")} & set(REGIONS)
            if len(labels) == 1:
                name = labels.pop()
            elif not labels and len(eligible) == 1 and subject["name"] in REGIONS:
                name = subject["name"]
            else:
                unmapped.append({"subject_id": subject["subject_id"], "origin": row["origin"],
                                 "candidate_count": len(eligible),
                                 "labels": {key: str(row.get(key) or "")[:80] for key in ("name", "label", "role")}})
                continue
            box = tuple(row["bbox_xyxy"])
            if name in candidates and candidates[name] != box:
                issues.append({"subject_id": subject["subject_id"], "code": "ambiguous_semantic_boundary", "name": name})
                continue
            candidates[name] = box
            accepted.append({"name": name, "subject_id": subject["subject_id"],
                             "binding_sha256": subject["binding_sha256"],
                             "origin": row["origin"], "box": box})
    return {"regions": candidates, "accepted": accepted, "issues": issues,
            "missing": sorted(set(REGIONS) - set(candidates)), "unmapped_outputs": unmapped[:32],
            "passed": set(candidates) == set(REGIONS) and not issues}


def run_frozen_cv_bindings(frozen: dict, image: FixtureImage, *, checkpoint=None) -> dict:
    """Execute persisted model intent through the public runtime, read-only."""
    from automation_runtime.project_cv import evaluate_project_cv
    from screen_selector.selector.persistence.project_location import read_project_document

    verify_fixture_image(image)
    observations, errors = [], []
    frame_digest = runtime_frame_digest(image.path)
    for binding in frozen["bindings"]:
        if checkpoint is not None:
            checkpoint()
        if read_project_document(Path(frozen["project_path"]))[1] != frozen["project_sha256"]:
            raise ValueError("Frozen CV project changed before execution")
        try:
            observation = evaluate_project_cv(frozen["project_path"], binding["subject_id"], image.path,
                                              checkpoint=checkpoint).to_dict()
        except Exception as error:
            if checkpoint is not None:
                checkpoint()
            errors.append({"subject_id": binding["subject_id"], "code": type(error).__name__,
                           "message": str(error)[:500]})
            continue
        observations.append(observation)
    if read_project_document(Path(frozen["project_path"]))[1] != frozen["project_sha256"]:
        raise ValueError("Frozen CV project changed during execution")
    verify_fixture_image(image)
    parsed = runtime_semantic_regions(observations, frozen, width=image.width,
                                      height=image.height, frame_sha256=frame_digest)
    evaluation = evaluate_semantic_regions(parsed["regions"], image, strict_boundaries=True)
    return {"role": image.role, "frame_sha256": frame_digest, "observations": observations,
            "errors": errors, "candidate_evaluation": parsed, "semantic_evaluation": evaluation,
            "passed": parsed["passed"] and evaluation["passed"] and not errors
                      and len(observations) == len(frozen["bindings"])}


def runtime_frame_digest(path: Path) -> str:
    """Hash decoded BGR/gray bytes, distinct from the fixture's PNG file hash."""
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        if image.mode in {"1", "L"}:
            pixels = np.array(image.convert("L"), dtype=np.uint8)
        else:
            pixels = np.array(image.convert("RGB"), dtype=np.uint8)[:, :, ::-1].copy()
    return sha256(memoryview(pixels)).hexdigest()


def evaluate_cv_transfer(construction: dict, validation: dict,
                         construction_size: tuple[int, int], validation_size: tuple[int, int]) -> dict:
    """Reject a static rectangle set and simple scaling as transfer evidence."""
    first = construction["candidate_evaluation"]["regions"]
    second = validation["candidate_evaluation"]["regions"]
    complete = set(first) == set(second) == set(REGIONS)
    static = complete and all(first[name] == second[name] for name in REGIONS)
    scaled = complete and all(
        all(abs(first[name][index] / construction_size[index % 2]
                - second[name][index] / validation_size[index % 2]) <= .002
            for index in range(4)) for name in REGIONS)
    return {"construction_passed": construction["passed"], "validation_passed": validation["passed"],
            "static_rectangles": static, "scaled_rectangles": scaled,
            "passed": construction["passed"] and validation["passed"] and not static and not scaled}


def _references(value, width: int, height: int) -> dict[str, tuple[float, float, float, float]]:
    if not isinstance(value, dict) or set(value) != set(REGIONS):
        raise ValueError("Fixture must define five independent semantic references")
    result = {}
    for name in REGIONS:
        box = value[name]
        if not isinstance(box, list) or len(box) != 4 or any(type(v) not in (int, float) for v in box):
            raise ValueError(f"Invalid reference rectangle: {name}")
        left, top, right, bottom = map(float, box)
        if not (0 <= left < right <= width and 0 <= top < bottom <= height):
            raise ValueError(f"Reference rectangle is outside its image: {name}")
        result[name] = (left, top, right, bottom)
    return result


def evaluate_semantic_regions(
    candidates: dict[str, tuple[float, float, float, float]],
    image: FixtureImage,
    *,
    minimum_iou: float = 0.55,
    strict_boundaries: bool = False,
) -> dict:
    """Check location and cross-region relationships without image-specific code."""
    if not 0 < minimum_iou <= 1:
        raise ValueError("minimum_iou must be within (0, 1]")
    missing = sorted(set(REGIONS) - set(candidates))
    if strict_boundaries:
        minimum_iou = max(minimum_iou, .85)
    scores = {name: _iou(candidates[name], image.references[name])
              for name in REGIONS if name in candidates}
    boundaries = {}
    if strict_boundaries:
        for name in scores:
            reference = image.references[name]
            tolerances = [max(3.0, min(8.0, .03 * (reference[2] - reference[0]))),
                          max(3.0, min(8.0, .03 * (reference[3] - reference[1])))] * 2
            errors = [abs(actual - expected) for actual, expected in zip(candidates[name], reference)]
            boundaries[name] = {"errors_xyxy": errors, "tolerances_xyxy": tolerances,
                                "passed": all(error <= tolerance for error, tolerance in zip(errors, tolerances))}
    relationships = {}
    if not missing:
        nav, address, search, files, headers = (candidates[name] for name in REGIONS)
        relationships = {
            "navigation_left_of_files": nav[2] <= files[0] + image.width * .05,
            "address_left_of_search": address[2] <= search[0] + image.width * .05,
            "address_above_headers": address[3] <= headers[1] + image.height * .05,
            "headers_above_files": headers[3] <= files[1] + image.height * .05,
            "headers_span_files": headers[0] <= files[0] + image.width * .05 and headers[2] >= files[2] - image.width * .05,
        }
    return {"role": image.role, "source_sha256": image.sha256, "scores": scores,
            "minimum_iou": minimum_iou, "strict_boundaries": strict_boundaries, "boundaries": boundaries,
            "missing": missing, "relationships": relationships,
            "passed": not missing and all(score >= minimum_iou for score in scores.values())
                      and all(relationships.values()) and all(row["passed"] for row in boundaries.values())}


def extract_semantic_canvas_regions(elements, *, ids_before: set) -> dict[str, tuple[float, float, float, float]]:
    """Read only newly created, source-bound Canvas rectangles by semantic name."""
    result = {}
    for identity, element in elements.items():
        if identity in ids_before or not isinstance(getattr(element, "properties", None), dict):
            continue
        if not isinstance(element.properties.get("agent_region"), dict):
            continue
        name = str(getattr(element, "name", "")).strip().casefold()
        if name not in REGIONS:
            continue
        if name in result:
            raise ValueError(f"Duplicate model-created semantic region: {name}")
        geometry = getattr(element, "geometry", None)
        if geometry is not None:
            bounds = geometry.bounds
            result[name] = (float(bounds.left), float(bounds.top), float(bounds.right), float(bounds.bottom))
        else:
            result[name] = (float(element.x1), float(element.y1), float(element.x2), float(element.y2))
    return result


def _iou(first, second) -> float:
    ax1, ay1, ax2, ay2 = first
    bx1, by1, bx2, by2 = second
    if ax2 <= ax1 or ay2 <= ay1:
        return 0.0
    intersection = max(0.0, min(ax2, bx2) - max(ax1, bx1)) * max(0.0, min(ay2, by2) - max(ay1, by1))
    area_a, area_b = (ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1)
    return intersection / (area_a + area_b - intersection) if area_a + area_b > intersection else 0.0
