"""Portable, content-verified calibration datasets; called only in a worker."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

import cv2
import numpy as np
from PIL import Image

from vision.calibration import TargetSpec
from vision.calibration.solver import _bounded_observations
from .session import MAX_SAMPLES, ROLES, observation_from_dict
from .job_protocol import workspace_bytes
from .autocapture import validate_provenance

SCHEMA = "screph.camera-calibration-dataset.v1"
MAX_TOTAL = 1024 * 1024 * 1024
MAX_FILE = 100 * 1024 * 1024
MAX_MANIFEST = 16 * 1024 * 1024


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _validate(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise ValueError("Unsupported calibration dataset")
    TargetSpec(**manifest["target"])
    if manifest.get("model") not in {"pinhole_brown5", "opencv_fisheye4"}:
        raise ValueError("Unsupported camera model")
    items = manifest["items"]
    if not isinstance(items, list) or not 0 < len(items) <= MAX_SAMPLES:
        raise ValueError("Invalid calibration sample count")
    ids = set()
    admitted = []
    if not isinstance(manifest.get("camera_label", ""), str) or len(manifest.get("camera_label", "")) > 512:
        raise ValueError("Invalid camera label")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid sample")
        for key, limit in (("name", 512), ("reason", 2048), ("path", 32768), ("preview_path", 32768)):
            value = item.get(key, "")
            if not isinstance(value, str) or len(value) > limit or "\x00" in value:
                raise ValueError("Invalid sample " + key)
        if "name" not in item:
            raise ValueError("Missing sample name")
        uid = item["uid"]
        if not isinstance(uid, str) or not uid or len(uid) > 100 or uid in ids:
            raise ValueError("Invalid sample identity")
        ids.add(uid)
        if item.get("role") not in ROLES:
            raise ValueError("Invalid sample role")
        if type(item.get("development", False)) is not bool or (item.get("development", False) and item["role"] == "validation"):
            raise ValueError("Model-selection samples cannot be independent validation")
        if item.get("observation"):
            if not item.get("path"):
                raise ValueError("Observation requires source pixels")
            observation = observation_from_dict(item["observation"])
            if observation.uid != uid:
                raise ValueError("Sample identity differs from observations")
            if item["role"] != "excluded":
                admitted.append(observation)
        elif item["role"] != "excluded":
            raise ValueError("A missing target cannot be used for calibration")
        validate_provenance(item.get("provenance", {}), observation_from_dict(item["observation"]) if item.get("observation") else None)
    if admitted:
        _bounded_observations(admitted)


def save_dataset(payload: dict, job_directory: Path) -> dict:
    manifest = deepcopy(payload["manifest"])
    manifest["schema"] = SCHEMA
    manifest.pop("source_key", None)  # A saved dataset never reacquires a live device.
    _validate(manifest)
    destination = Path(payload["path"]).absolute()
    total = 0
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".calibration-", suffix=".tmp", delete=False) as handle:
            staged = Path(handle.name)
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_STORED) as archive:
            for index, item in enumerate(manifest["items"]):
                for field in ("path", "preview_path"):
                    source = Path(item[field]) if item.get(field) else None
                    if source is None:
                        item[field] = ""
                        continue
                    with source.open("rb") as handle:
                        raw = handle.read(MAX_FILE + 1)
                    total += len(raw)
                    if len(raw) > MAX_FILE or total > MAX_TOTAL:
                        raise ValueError("Dataset exceeds the storage limit")
                    name = f"images/{index:04d}-{'preview' if field == 'preview_path' else 'source'}.png"
                    archive.writestr(name, raw)
                    item[field] = name
                    item[field + "_sha256"] = hashlib.sha256(raw).hexdigest()
            data = _json(manifest)
            if len(data) > MAX_MANIFEST:
                raise ValueError("Dataset manifest is too large")
            archive.writestr("manifest.json", data)
        # A successful publication includes the same validation used by imports.
        _read_dataset(staged, job_directory / "readback", extract=False)
        with staged.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(staged, destination)
        staged = None
        return {"path": str(destination)}
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def load_dataset(payload: dict, job_directory: Path) -> dict:
    return {"manifest": _read_dataset(Path(payload["path"]), job_directory / "dataset", extract=True)}


def _read_dataset(source: Path, destination: Path, *, extract: bool) -> dict:
    if source.stat().st_size > MAX_TOTAL + MAX_MANIFEST:
        raise ValueError("Dataset archive is too large")
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)) or len(names) > 2 * MAX_SAMPLES + 1:
            raise ValueError("Duplicate or excessive archive members")
        if sum(info.file_size for info in infos) > MAX_TOTAL + MAX_MANIFEST:
            raise ValueError("Dataset expands beyond its limit")
        if extract and workspace_bytes(destination.parent.parent) + sum(info.file_size for info in infos) > MAX_TOTAL:
            raise ValueError("Calibration session exceeds 1 GiB; save and start a new dataset")
        if archive.getinfo("manifest.json").file_size > MAX_MANIFEST:
            raise ValueError("Dataset manifest is too large")
        manifest = json.loads(archive.read("manifest.json"))
        _validate(manifest)
        expected = {"manifest.json"}
        if extract:
            destination.mkdir(parents=True)
        for index, item in enumerate(manifest["items"]):
            for field in ("path", "preview_path"):
                name = item.get(field, "")
                if not name:
                    continue
                suffix = "preview" if field == "preview_path" else "source"
                if name != f"images/{index:04d}-{suffix}.png":
                    raise ValueError("Invalid dataset member path")
                expected.add(name)
                info = archive.getinfo(name)
                if info.file_size > MAX_FILE:
                    raise ValueError("Dataset image is too large")
                raw = archive.read(name)
                if hashlib.sha256(raw).hexdigest() != item[field + "_sha256"]:
                    raise ValueError("Dataset image digest mismatch")
                _verify_image(raw, item, preview=field == "preview_path")
                if extract:
                    target = destination / f"{index:04d}-{suffix}.png"
                    target.write_bytes(raw)
                    item[field] = str(target)
        if set(names) != expected:
            raise ValueError("Unexpected dataset archive members")
        return manifest


def _verify_image(raw: bytes, item: dict, *, preview: bool):
    with Image.open(io.BytesIO(raw)) as header:
        if header.format != "PNG" or not 0 < header.width * header.height <= 32_000_000:
            raise ValueError("Invalid dataset image dimensions or format")
        if preview and max(header.size) > 960:
            raise ValueError("Dataset preview is too large")
        if "screph.calibration.recipe" in header.info:
            raise ValueError("Corrected images cannot be calibration observations")
        size = header.size
    image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None or (image.shape[1], image.shape[0]) != size:
        raise ValueError("Dataset image cannot be decoded")
    if not preview and item.get("observation"):
        observation = observation_from_dict(item["observation"])
        digest = hashlib.sha256(str(image.shape).encode("ascii") + image.tobytes()).hexdigest()
        if observation.image_size != size or observation.image_digest != digest:
            raise ValueError("Dataset source pixels differ from the saved observation")
