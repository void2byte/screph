from __future__ import annotations

import importlib
import json
from pathlib import Path


def _load_module(module_name: str):
    return importlib.import_module(module_name)


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _call_import_calibration(module, path: Path):
    fn = getattr(module, "import_uav_camera_calibration_json")
    try:
        return fn(path)
    except TypeError:
        return fn(str(path))


def _call_preflight(module, *, inputs=None, source_bundle=None, calibration=None, require_calibration: bool = False):
    fn = getattr(module, "preflight_uav_inputs")
    try:
        return fn(
            inputs=inputs,
            source_bundle=source_bundle,
            calibration=calibration,
            require_calibration=require_calibration,
        )
    except TypeError as exc:
        raise AssertionError(
            "preflight_uav_inputs must accept calibration=... and require_calibration=... "
            "in the new calibration-aware signature."
        ) from exc


def _bundle_to_dict(bundle):
    to_dict = getattr(bundle, "to_dict", None)
    assert callable(to_dict)
    return to_dict()


def _diagnostic_code(item) -> str:
    if isinstance(item, dict):
        return str(item.get("code") or "")
    return str(getattr(item, "code", "") or "")


def test_import_uav_camera_calibration_json_reads_full_contract(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.calibration")
    calibration_path = tmp_path / "camera_calibration.json"
    _write_json(
        calibration_path,
        {
            "calibration_id": "drone_cam_v1",
            "camera_model": "opencv_pinhole",
            "image_size": {"width": 4000, "height": 3000},
            "intrinsics": {
                "fx": 1200.5,
                "fy": 1199.25,
                "cx": 1999.5,
                "cy": 1500.25,
            },
            "distortion": {
                "model": "radtan",
                "coeffs": [0.1, -0.01, 0.001, -0.0001, 0.0],
            },
            "valid_for_source_kinds": ["frame_sequence", "single_frame"],
        },
    )

    bundle = _call_import_calibration(module, calibration_path)

    assert getattr(bundle, "calibration_id", None) == "drone_cam_v1"
    assert getattr(bundle, "camera_model", None) == "opencv_pinhole"

    image_size = getattr(bundle, "image_size", None)
    assert getattr(image_size, "width", None) == 4000
    assert getattr(image_size, "height", None) == 3000

    intrinsics = getattr(bundle, "intrinsics", None)
    assert getattr(intrinsics, "fx", None) == 1200.5
    assert getattr(intrinsics, "fy", None) == 1199.25
    assert getattr(intrinsics, "cx", None) == 1999.5
    assert getattr(intrinsics, "cy", None) == 1500.25

    distortion = getattr(bundle, "distortion", None)
    assert getattr(distortion, "model", None) == "radtan"
    assert getattr(distortion, "coeffs", None) == [0.1, -0.01, 0.001, -0.0001, 0.0]
    valid_for_source_kinds = getattr(bundle, "valid_for_source_kinds", None)
    assert tuple(valid_for_source_kinds) == ("frame_sequence", "single_frame")

    payload = _bundle_to_dict(bundle)
    assert payload["calibration_id"] == "drone_cam_v1"
    assert payload["camera_model"] == "opencv_pinhole"
    assert payload["image_size"] == {"width": 4000, "height": 3000}
    assert payload["intrinsics"] == {"fx": 1200.5, "fy": 1199.25, "cx": 1999.5, "cy": 1500.25}
    assert payload["distortion"] == {"model": "radtan", "coeffs": [0.1, -0.01, 0.001, -0.0001, 0.0]}
    assert payload["valid_for_source_kinds"] == ["frame_sequence", "single_frame"]


def test_import_uav_camera_calibration_json_fails_fast_on_missing_intrinsics_key(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.calibration")
    calibration_path = tmp_path / "camera_calibration.json"
    _write_json(
        calibration_path,
        {
            "calibration_id": "drone_cam_v1",
            "camera_model": "opencv_pinhole",
            "image_size": {"width": 4000, "height": 3000},
            "distortion": {"model": "radtan", "coeffs": [0.1, -0.01, 0.001, -0.0001, 0.0]},
            "valid_for_source_kinds": ["frame_sequence"],
        },
    )

    fn = getattr(module, "import_uav_camera_calibration_json")
    try:
        fn(calibration_path)
    except TypeError:
        fn(str(calibration_path))
        raise AssertionError("import_uav_camera_calibration_json must raise ValueError for missing intrinsics.")
    except ValueError as exc:
        assert "intrinsics" in str(exc)
    else:
        raise AssertionError("import_uav_camera_calibration_json must raise ValueError for missing intrinsics.")


def test_preflight_uav_inputs_requires_explicit_calibration_contract(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.calibration")
    calibration_path = tmp_path / "camera_calibration.json"
    _write_json(
        calibration_path,
        {
            "calibration_id": "drone_cam_v1",
            "camera_model": "opencv_pinhole",
            "image_size": {"width": 4000, "height": 3000},
            "intrinsics": {
                "fx": 1200.5,
                "fy": 1199.25,
                "cx": 1999.5,
                "cy": 1500.25,
            },
            "distortion": {"model": "radtan", "coeffs": [0.1, -0.01, 0.001, -0.0001, 0.0]},
            "valid_for_source_kinds": ["frame_sequence"],
        },
    )

    calibration_bundle = _call_import_calibration(module, calibration_path)

    result = _call_preflight(module, calibration=calibration_bundle, require_calibration=True)
    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {_diagnostic_code(item) for item in diagnostics}
    assert "camera_calibration_missing" not in codes

    missing_result = _call_preflight(module, require_calibration=True)
    missing_diagnostics = list(getattr(missing_result, "diagnostics", missing_result))
    missing_codes = {_diagnostic_code(item) for item in missing_diagnostics}
    assert "camera_calibration_missing" in missing_codes
