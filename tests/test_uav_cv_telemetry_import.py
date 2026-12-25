from __future__ import annotations

import csv
import importlib
import json
from pathlib import Path

import numpy as np

from screen_selector.cv.uav.domain.sources import UavInputBundle


def _load_module(module_name: str):
    return importlib.import_module(module_name)


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    fieldnames = ["timestamp_ms", "lat", "lon", "altitude_m", "yaw", "pitch", "roll"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _call_import_telemetry_jsonl(module, path: Path):
    fn = getattr(module, "import_uav_telemetry_jsonl")
    try:
        return fn(path)
    except TypeError:
        return fn(str(path))


def _call_import_telemetry_csv(module, path: Path):
    fn = getattr(module, "import_uav_telemetry_csv")
    try:
        return fn(path)
    except TypeError:
        return fn(str(path))


def _call_preflight(module, *, telemetry=None, require_telemetry: bool = False, **kwargs):
    fn = getattr(module, "preflight_uav_inputs")
    try:
        return fn(telemetry=telemetry, require_telemetry=require_telemetry, **kwargs)
    except TypeError as exc:
        raise AssertionError(
            "preflight_uav_inputs must accept telemetry=... and require_telemetry=... "
            "in the new telemetry-aware signature."
        ) from exc


def _sample_row(timestamp_ms: int) -> dict[str, object]:
    return {
        "timestamp_ms": timestamp_ms,
        "lat": 50.123456,
        "lon": 8.654321,
        "altitude_m": 123.4,
        "yaw": 12.5,
        "pitch": -3.25,
        "roll": 0.75,
    }


def _bundle_samples(bundle):
    samples = getattr(bundle, "samples", None)
    assert isinstance(samples, tuple)
    return samples


def _bundle_time_range(bundle):
    return getattr(bundle, "time_range_ms", None)


def _bundle_to_dict(bundle):
    to_dict = getattr(bundle, "to_dict", None)
    assert callable(to_dict)
    return to_dict()


def _diagnostic_code(item) -> str:
    if isinstance(item, dict):
        return str(item.get("code") or "")
    return str(getattr(item, "code", "") or "")


def _diagnostic_details(item) -> dict[str, object]:
    if isinstance(item, dict):
        return dict(item.get("details") or {})
    return dict(getattr(item, "details", {}) or {})


def _single_frame_bundle(*, timestamp_ms: float | None):
    kwargs = {}
    if timestamp_ms is not None:
        kwargs["timestamps_ms"] = {"frame_0001": timestamp_ms}
    return UavInputBundle.from_frames(
        {"frame_0001": np.zeros((8, 8, 3), dtype=np.uint8)},
        **kwargs,
    )


def test_import_uav_telemetry_jsonl_reads_samples_and_time_range(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.telemetry")
    telemetry_path = tmp_path / "telemetry.jsonl"
    rows = [_sample_row(1000), _sample_row(2500)]
    _write_jsonl(telemetry_path, rows)

    bundle = _call_import_telemetry_jsonl(module, telemetry_path)

    samples = _bundle_samples(bundle)
    assert len(samples) == 2
    assert getattr(samples[0], "timestamp_ms", None) == 1000
    assert getattr(samples[0], "lat", None) == 50.123456
    assert getattr(samples[0], "lon", None) == 8.654321
    assert getattr(samples[0], "altitude_m", None) == 123.4
    assert getattr(samples[0], "yaw", None) == 12.5
    assert getattr(samples[0], "pitch", None) == -3.25
    assert getattr(samples[0], "roll", None) == 0.75

    assert _bundle_time_range(bundle) == (1000, 2500)
    payload = _bundle_to_dict(bundle)
    assert payload["time_range_ms"] == [1000, 2500]
    assert len(payload["samples"]) == 2
    assert payload["samples"][1]["timestamp_ms"] == 2500


def test_import_uav_telemetry_csv_reads_samples_and_time_range(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.telemetry")
    telemetry_path = tmp_path / "telemetry.csv"
    rows = [_sample_row(10), _sample_row(20), _sample_row(30)]
    _write_csv(telemetry_path, rows)

    bundle = _call_import_telemetry_csv(module, telemetry_path)

    samples = _bundle_samples(bundle)
    assert len(samples) == 3
    assert getattr(samples[2], "timestamp_ms", None) == 30
    assert getattr(samples[2], "lat", None) == 50.123456
    assert getattr(samples[2], "lon", None) == 8.654321
    assert getattr(samples[2], "altitude_m", None) == 123.4
    assert getattr(samples[2], "yaw", None) == 12.5
    assert getattr(samples[2], "pitch", None) == -3.25
    assert getattr(samples[2], "roll", None) == 0.75

    assert _bundle_time_range(bundle) == (10, 30)
    payload = _bundle_to_dict(bundle)
    assert payload["time_range_ms"] == [10, 30]
    assert [item["timestamp_ms"] for item in payload["samples"]] == [10, 20, 30]


def test_preflight_uav_inputs_requires_telemetry_contract_when_telemetry_is_missing(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.telemetry")
    telemetry_path = tmp_path / "telemetry.jsonl"
    _write_jsonl(telemetry_path, [_sample_row(1000)])

    telemetry_bundle = _call_import_telemetry_jsonl(module, telemetry_path)

    result = _call_preflight(module, telemetry=telemetry_bundle, require_telemetry=True)
    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {str(getattr(item, "code", "") or item.get("code", "")) for item in diagnostics}
    assert "telemetry_missing" not in codes

    missing_result = _call_preflight(module, require_telemetry=True)
    missing_diagnostics = list(getattr(missing_result, "diagnostics", missing_result))
    missing_codes = {
        str(getattr(item, "code", "") or item.get("code", ""))
        for item in missing_diagnostics
    }
    assert "telemetry_missing" in missing_codes


def test_preflight_uav_inputs_reports_telemetry_timestamp_range_mismatch(tmp_path):
    telemetry_module = _load_module("screen_selector.cv.uav.sources.telemetry")
    preflight_module = _load_module("screen_selector.cv.uav.sources.preflight")
    telemetry_path = tmp_path / "telemetry.jsonl"
    _write_jsonl(telemetry_path, [_sample_row(1000), _sample_row(2500)])
    telemetry_bundle = _call_import_telemetry_jsonl(telemetry_module, telemetry_path)
    inputs = _single_frame_bundle(timestamp_ms=5000.0)

    result = _call_preflight(
        preflight_module,
        inputs=inputs,
        telemetry=telemetry_bundle,
        require_telemetry=True,
    )

    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {_diagnostic_code(item) for item in diagnostics}
    assert "telemetry_sync_invalid" in codes
    diagnostic = next(
        item for item in diagnostics if _diagnostic_code(item) == "telemetry_sync_invalid"
    )
    details = _diagnostic_details(diagnostic)
    assert details["time_range_ms"] == [1000.0, 2500.0]
    assert details["missing_timestamp_refs"] == []
    assert details["out_of_range_frames"] == [
        {
            "source_ref": "frame_0001",
            "timestamp_ms": 5000.0,
            "nearest_delta_ms": 2500.0,
        }
    ]


def test_preflight_uav_inputs_accepts_telemetry_timestamp_inside_range(tmp_path):
    telemetry_module = _load_module("screen_selector.cv.uav.sources.telemetry")
    preflight_module = _load_module("screen_selector.cv.uav.sources.preflight")
    telemetry_path = tmp_path / "telemetry.jsonl"
    _write_jsonl(telemetry_path, [_sample_row(1000), _sample_row(2500)])
    telemetry_bundle = _call_import_telemetry_jsonl(telemetry_module, telemetry_path)
    inputs = _single_frame_bundle(timestamp_ms=1200.0)

    result = _call_preflight(
        preflight_module,
        inputs=inputs,
        telemetry=telemetry_bundle,
        require_telemetry=True,
    )

    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {_diagnostic_code(item) for item in diagnostics}
    assert "telemetry_missing" not in codes
    assert "telemetry_sync_invalid" not in codes
