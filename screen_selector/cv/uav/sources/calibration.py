from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..domain.calibration import UavCameraCalibrationBundle
from .preflight import preflight_uav_inputs


def import_uav_camera_calibration_json(
    path: str | Path,
    *,
    calibration_id: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavCameraCalibrationBundle:
    calibration_path = _existing_json_file(path)
    try:
        payload = json.loads(calibration_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"UAV camera calibration JSON is invalid: {calibration_path}"
        ) from exc
    if not isinstance(payload, Mapping):
        raise ValueError(
            f"UAV camera calibration JSON payload must be an object: {calibration_path}"
        )
    merged_metadata = {
        **(
            dict(payload.get("metadata", {}) or {})
            if isinstance(payload.get("metadata"), Mapping)
            else {}
        ),
        **dict(metadata or {}),
        "source_path": str(calibration_path),
    }
    try:
        return UavCameraCalibrationBundle.from_dict(
            {
                **dict(payload),
                "calibration_id": calibration_id or payload.get("calibration_id"),
                "source_ref": str(calibration_path),
                "metadata": merged_metadata,
            }
        )
    except Exception as exc:
        raise ValueError(
            f"UAV camera calibration JSON is invalid: {calibration_path}: {exc}"
        ) from exc


def _existing_json_file(path: str | Path) -> Path:
    calibration_path = Path(path)
    if not calibration_path.exists():
        raise FileNotFoundError(
            f"UAV camera calibration file does not exist: {calibration_path}"
        )
    if not calibration_path.is_file():
        raise ValueError(
            f"UAV camera calibration path is not a file: {calibration_path}"
        )
    if calibration_path.suffix.lower() != ".json":
        raise ValueError(
            f"UAV camera calibration file must use .json extension: {calibration_path}"
        )
    return calibration_path


__all__ = [
    "UavCameraCalibrationBundle",
    "import_uav_camera_calibration_json",
    "preflight_uav_inputs",
]
