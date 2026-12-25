from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..domain.telemetry import UavTelemetryBundle, UavTelemetrySample
from .preflight import preflight_uav_inputs


def import_uav_telemetry_jsonl(
    path: str | Path,
    *,
    telemetry_id: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavTelemetryBundle:
    telemetry_path = _existing_file(path, expected_suffix=".jsonl")
    samples: list[UavTelemetrySample] = []
    with telemetry_path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"UAV telemetry JSONL has invalid JSON at line {line_no}: {telemetry_path}"
                ) from exc
            if not isinstance(payload, Mapping):
                raise ValueError(
                    f"UAV telemetry JSONL row must be an object at line {line_no}: {telemetry_path}"
                )
            samples.append(_sample_from_payload(payload, telemetry_path, line_no))
    if not samples:
        raise ValueError(f"UAV telemetry JSONL contains no samples: {telemetry_path}")
    return UavTelemetryBundle(
        telemetry_id=telemetry_id or telemetry_path.stem,
        source_ref=str(telemetry_path),
        samples=tuple(samples),
        metadata={
            "source_format": "jsonl",
            "source_path": str(telemetry_path),
            **dict(metadata or {}),
        },
    )


def import_uav_telemetry_csv(
    path: str | Path,
    *,
    telemetry_id: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavTelemetryBundle:
    telemetry_path = _existing_file(path, expected_suffix=".csv")
    samples: list[UavTelemetrySample] = []
    with telemetry_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"UAV telemetry CSV has no header: {telemetry_path}")
        for line_no, row in enumerate(reader, start=2):
            samples.append(_sample_from_payload(row, telemetry_path, line_no))
    if not samples:
        raise ValueError(f"UAV telemetry CSV contains no samples: {telemetry_path}")
    return UavTelemetryBundle(
        telemetry_id=telemetry_id or telemetry_path.stem,
        source_ref=str(telemetry_path),
        samples=tuple(samples),
        metadata={
            "source_format": "csv",
            "source_path": str(telemetry_path),
            **dict(metadata or {}),
        },
    )


def _sample_from_payload(
    payload: Mapping[str, Any],
    telemetry_path: Path,
    line_no: int,
) -> UavTelemetrySample:
    try:
        return UavTelemetrySample.from_dict(
            {
                **dict(payload),
                "source": str(telemetry_path),
                "metadata": {
                    **(
                        dict(payload.get("metadata", {}) or {})
                        if isinstance(payload.get("metadata"), Mapping)
                        else {}
                    ),
                    "line_no": line_no,
                },
            }
        )
    except Exception as exc:
        raise ValueError(
            f"UAV telemetry sample is invalid at line {line_no}: {telemetry_path}: {exc}"
        ) from exc


def _existing_file(path: str | Path, *, expected_suffix: str) -> Path:
    telemetry_path = Path(path)
    if not telemetry_path.exists():
        raise FileNotFoundError(f"UAV telemetry file does not exist: {telemetry_path}")
    if not telemetry_path.is_file():
        raise ValueError(f"UAV telemetry path is not a file: {telemetry_path}")
    if telemetry_path.suffix.lower() != expected_suffix:
        raise ValueError(
            f"UAV telemetry file must use {expected_suffix} extension: {telemetry_path}"
        )
    return telemetry_path


__all__ = [
    "UavTelemetryBundle",
    "UavTelemetrySample",
    "import_uav_telemetry_csv",
    "import_uav_telemetry_jsonl",
    "preflight_uav_inputs",
]
