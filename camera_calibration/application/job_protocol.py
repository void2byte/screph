"""Bounded, file-only transport for the fixed calibration worker operations."""
from __future__ import annotations

import json
from pathlib import Path

REQUEST_SCHEMA = "screph.camera-calibration.request.v1"
REPORT_SCHEMA = "screph.camera-calibration.report.v1"
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_IMAGE_BYTES = 100 * 1024 * 1024
MAX_PIXELS = 32_000_000
MAX_ITEMS = 200
MAX_JOB_BYTES = 1024 * 1024 * 1024
KINDS = frozenset({"detect", "solve", "undistort", "save_dataset", "load_dataset", "export_image",
    "advanced_solve", "advanced_load", "advanced_export", "advanced_sensor_prepare", "advanced_sensor_import", "advanced_sensor_execute", "advanced_rectify", "generate_target", "import_target", "import_sequence", "guided_import", "preliminary_solve", "analyze_repeatability", "compare_models", "validate_profile", "research_search", "research_read", "equipment_photo"})


def read_json(path: Path) -> dict:
    with path.open("rb") as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("Calibration JSON exceeds 16 MiB")
    value = json.loads(data.decode("utf-8"), parse_constant=_invalid_constant)
    if not isinstance(value, dict):
        raise ValueError("Calibration JSON must be an object")
    return value


def _invalid_constant(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def write_json(path: Path, value: dict) -> None:
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("Calibration JSON exceeds 16 MiB")
    # A worker publishes a complete file, never a partially written report.
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def read_request(path: Path) -> tuple[str, dict]:
    request = read_json(path)
    if request.get("schema") != REQUEST_SCHEMA:
        raise ValueError("Unsupported calibration request schema")
    kind, payload = request.get("kind"), request.get("payload")
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(payload, dict):
        raise ValueError("Invalid calibration operation or payload")
    return kind, payload


def workspace_path(directory: Path, filename: str) -> Path:
    path = directory / filename
    if path.resolve().parent != directory.resolve() or path.is_symlink():
        raise ValueError("Calibration output escapes its workspace")
    return path


def workspace_bytes(root: Path) -> int:
    """Bound the retained session, including results of earlier jobs."""
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Calibration workspace contains a symbolic link")
        if path.is_file():
            total += path.stat().st_size
            if total > MAX_JOB_BYTES:
                raise ValueError("Calibration session exceeds 1 GiB; save and start a new dataset")
    return total
