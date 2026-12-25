"""Fixed calibration operations in a bounded, independently stoppable process."""
from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

from dataclasses import asdict
import hashlib
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image

from .job_protocol import (
    MAX_IMAGE_BYTES, MAX_ITEMS, MAX_JOB_BYTES, MAX_PIXELS, REPORT_SCHEMA,
    read_request, workspace_path, workspace_bytes, write_json,
)


def _checked_image(image):
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim != 3 or image.shape[2] != 3
            or not 0 < image.shape[0] * image.shape[1] <= MAX_PIXELS):
        raise ValueError("Expected a uint8 BGR image of at most 32 megapixels")
    return np.ascontiguousarray(image)


def load_image(path: str | Path) -> np.ndarray:
    source = Path(path)
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_IMAGE_BYTES:
        raise ValueError("Image is missing or exceeds 100 MiB")
    if source.suffix.lower() == ".npy":
        # mmap validates shape before creating the owned decoded pixel buffer.
        return _checked_image(np.load(source, allow_pickle=False, mmap_mode="r")).copy()
    # Read dimensions before OpenCV allocates the full decoded raster.
    with Image.open(source) as header:
        if header.format == "PNG" and "screph.calibration.recipe" in header.info:
            raise ValueError("Calibration-corrected PNG cannot be used as a raw calibration image")
        width, height = header.size
        if not 0 < width * height <= MAX_PIXELS:
            raise ValueError("Image exceeds 32 megapixels")
    data = np.fromfile(source, dtype=np.uint8, count=MAX_IMAGE_BYTES + 1)
    if data.nbytes > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds 100 MiB")
    return _checked_image(cv2.imdecode(data, cv2.IMREAD_COLOR))


class _Images:
    def __init__(self, directory: Path):
        self.directory = directory
        self.bytes = workspace_bytes(directory.parent)
        if self.bytes > MAX_JOB_BYTES:
            raise ValueError("Calibration workspace exceeds 1 GiB")

    def write(self, filename: str, image, *, correction=None) -> Path:
        path = workspace_path(self.directory, filename)
        if correction is None:
            ok, encoded = cv2.imencode(".png", image)
            if not ok:
                raise ValueError("Cannot encode bounded calibration image")
            data = encoded.tobytes()
        else:
            from .exports import encode_corrected_png
            data = encode_corrected_png(image, *correction)
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("Cannot encode bounded calibration image")
        if self.bytes + len(data) > MAX_JOB_BYTES:
            raise ValueError("Calibration workspace exceeds 1 GiB")
        path.write_bytes(data)
        self.bytes += len(data)
        return path

    def preview(self, filename: str, image, observation=None) -> Path:
        scale = min(1.0, 960 / max(image.shape[:2]))
        preview = cv2.resize(image, (max(1, round(image.shape[1] * scale)),
                                     max(1, round(image.shape[0] * scale))),
                             interpolation=cv2.INTER_AREA)
        if observation is not None:
            for x, y in observation.image_points:
                cv2.circle(preview, (round(x * scale), round(y * scale)), 3, (0, 220, 255), 1)
        return self.write(filename, preview)


def _detect(payload: dict, directory: Path) -> dict:
    from vision.calibration import ObservationQuality, TargetSpec, detect_target

    target = TargetSpec(**payload["target"])
    items = payload.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("Detection requires 1 to 200 images")
    images, rows = _Images(directory), []
    for index, item in enumerate(items):
        uid = item.get("uid", f"item-{index}") if isinstance(item, dict) else f"item-{index}"
        name = item.get("name", "") if isinstance(item, dict) else ""
        row = {"uid": uid, "name": name, "path": "", "preview_path": "",
               "observation": None, "reason": "", "quality": asdict(ObservationQuality())}
        try:
            if not isinstance(uid, str) or not 0 < len(uid.encode("utf-8")) <= 512:
                raise ValueError("Invalid observation id")
            if not isinstance(name, str) or len(name.encode("utf-8")) > 512:
                raise ValueError("Invalid image name")
            stem = f"{index:03d}-" + hashlib.sha256(uid.encode("utf-8")).hexdigest()[:24]
            image = load_image(item["path"])
            row["path"] = str(images.write(stem + ".png", image))
            detected = detect_target(image, target, uid)
            row.update(observation=asdict(detected.observation) if detected.observation else None,
                       reason=detected.reason, quality=asdict(detected.quality))
            row["preview_path"] = str(images.preview(stem + "-preview.png", image, detected.observation))
        except Exception as exc:
            row.update(observation=None, reason=f"image_error: {exc}"[:2048])
            # Even malformed rows must remain serializable rejection records.
            if not isinstance(uid, str) or not uid or len(uid) > 512:
                row["uid"] = f"item-{index}"
            if not isinstance(name, str) or len(name) > 512:
                row["name"] = ""
        rows.append(row)
    return {"items": rows, "workspace": str(directory)}


def _solve(payload: dict, directory: Path, *, preliminary=False) -> dict:
    from vision.calibration import Observation, ObservationQuality, TargetSpec, solve_calibration
    from camera_calibration.domain import create_profile
    from camera_calibration.persistence import save_profile

    rows = payload.get("observations")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ITEMS:
        raise ValueError("Solve requires bounded observations")
    observations = []
    for row in rows:
        fields = dict(row)
        fields["quality"] = ObservationQuality(**fields.get("quality", {}))
        observations.append(Observation(**fields))
    if preliminary:
        if payload.get("validation_ids"):
            raise ValueError("Preliminary solve must not consume held-out observations")
        result = solve_calibration(observations, model=payload["model"], min_validation_views=0)
        return {"preliminary": asdict(result)}
    from vision.calibration.solver import solve_calibration_with_diagnostics
    result, diagnostics = solve_calibration_with_diagnostics(observations, model=payload["model"],
                               validation_ids=payload.get("validation_ids", ()))
    profile = create_profile(result, TargetSpec(**payload["target"]), payload["name"],
                             camera_label=payload.get("camera_label", ""))
    path = workspace_path(directory, "profile.json")
    save_profile(path, profile)
    diagnostics_path = workspace_path(directory, "diagnostics.json")
    diagnostics["profile_digest"] = profile.digest
    write_json(diagnostics_path, diagnostics)
    return {"profile_path": str(path), "diagnostics_path": str(diagnostics_path)}


def _undistort(payload: dict, directory: Path) -> dict:
    from camera_calibration.persistence import load_profile
    from .recipes import make_correction_recipe, execute_correction

    raw_image = load_image(payload["image_path"])
    profile = load_profile(payload["profile_path"])
    recipe = make_correction_recipe(profile)
    corrected, _, support, receipt = execute_correction(raw_image, recipe)
    images = _Images(directory)
    return {"image_path": str(images.write("corrected.png", corrected, correction=(recipe, receipt))),
            "preview_path": str(images.preview("preview.png", corrected)),
            "raw_preview_path": str(images.preview("raw-preview.png", raw_image)),
            "support_preview_path": str(images.preview("support-preview.png", support)),
            "receipt": receipt}


def run_request(request_path: str | Path) -> int:
    path = Path(request_path).resolve(strict=True)
    directory = path.parent
    try:
        kind, payload = read_request(path)
        # Fixed imports and dispatch also remain visible to packaging discovery.
        if kind == "detect":
            result = _detect(payload, directory)
        elif kind == "solve":
            result = _solve(payload, directory)
        elif kind == "preliminary_solve":
            result = _solve(payload, directory, preliminary=True)
        elif kind == "undistort":
            result = _undistort(payload, directory)
        elif kind == "save_dataset":
            from .datasets import save_dataset
            result = save_dataset(payload, directory)
        elif kind == "load_dataset":
            from .datasets import load_dataset
            result = load_dataset(payload, directory)
        elif kind == "export_image":
            from .exports import export_image
            result = export_image(payload, directory)
        elif kind == "generate_target":
            from vision.calibration.target_documents import save_target_document
            from vision.calibration import TargetSpec
            result = save_target_document(payload["path"], TargetSpec(**payload["target"]))
        elif kind == "import_target":
            from vision.calibration.target_documents import import_target_document
            result = import_target_document(payload["path"])
        elif kind == "import_sequence":
            from .sequence_import import import_sequence
            result = import_sequence(payload, directory)
        elif kind == "guided_import":
            from .guided_jobs import run_guided_import
            result = run_guided_import(payload, directory)
        elif kind == "analyze_repeatability":
            from .analysis_jobs import analyze_repeatability
            result = analyze_repeatability(payload, directory)
        elif kind == "compare_models":
            from .analysis_jobs import compare_models
            result = compare_models(payload, directory)
        elif kind == "validate_profile":
            from .analysis_jobs import validate_profile
            result = validate_profile(payload, directory)
        elif kind in {"research_search", "research_read"}:
            from camera_calibration.assistant.research_jobs import execute_public_research
            result = execute_public_research(kind, payload)
        elif kind == "equipment_photo":
            from camera_calibration.assistant.photo_jobs import execute_equipment_photo
            result = execute_equipment_photo(payload, directory)
        else:
            from .advanced_jobs import run_advanced
            result = run_advanced(kind, payload, directory)
        write_json(workspace_path(directory, "report.json"),
                   {"schema": REPORT_SCHEMA, "status": "ok", "result": result})
        return 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"[:4096]
        write_json(workspace_path(directory, "report.json"),
                   {"schema": REPORT_SCHEMA, "status": "error", "message": message})
        print(message, file=sys.stderr, flush=True)
        return 1


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("Expected one local calibration request file", file=sys.stderr)
        return 2
    return run_request(args[0])


if __name__ == "__main__":
    raise SystemExit(main())
